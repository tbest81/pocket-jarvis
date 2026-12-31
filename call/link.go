package main

import (
	"context"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"time"

	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/proto/waCompanionReg"
	"go.mau.fi/whatsmeow/store"
	"go.mau.fi/whatsmeow/types/events"
	waLog "go.mau.fi/whatsmeow/util/log"
	"google.golang.org/protobuf/proto"
)

const looksLike = "Chrome (Ubuntu)"

// introduce: WhatsApp links only what names a browser. These are the words of the bridge, which this number has taken before.
func introduce() {
	store.DeviceProps.Os = proto.String("Ubuntu")
	store.DeviceProps.Version = &waCompanionReg.DeviceProps_AppVersion{Primary: proto.Uint32(10), Secondary: proto.Uint32(15), Tertiary: proto.Uint32(7)}
	store.DeviceProps.PlatformType = waCompanionReg.DeviceProps_CHROME.Enum()
}

// watch reads along while the program is linked and tells the steps in plain words. The messages themselves hold keys: they are
// never printed.
type watch struct {
	waLog.Logger
	tell func(string)
}

func (w watch) Sub(string) waLog.Logger { return w }
func (w watch) Infof(string, ...any)    {}
func (w watch) Warnf(msg string, args ...any) {
	w.tell("WhatsApp library: " + firstWords(fmt.Sprintf(msg, args...)))
}
func (w watch) Errorf(msg string, args ...any) { w.Warnf(msg, args...) }
func (w watch) Debugf(msg string, args ...any) {
	if step := stepOf(fmt.Sprintf(msg, args...)); step != "" {
		w.tell(step)
	}
}

var (
	tagged  = regexp.MustCompile(`<[^>]*>?.*`)
	errCode = regexp.MustCompile(`<stream:error[^>]*\bcode="(\d+)"`)
	refused = regexp.MustCompile(`<error[^>]*\bcode="(\d+)"[^>]*`)
)

func firstWords(s string) string {
	s = strings.TrimSpace(tagged.ReplaceAllString(strings.ReplaceAll(s, "\n", " "), ""))
	return s[:min(len(s), 160)]
}

func stepOf(node string) string {
	has := func(s string) bool { return strings.Contains(node, s) }
	switch {
	case has("<stream:error"):
		if m := errCode.FindStringSubmatch(node); m != nil && m[1] != "515" { // 515 is the restart that belongs to it
			return "WhatsApp ends it with error " + m[1]
		}
	case has("<pair-success"):
		if has("<encryption-metadata") {
			return "WhatsApp agrees, with the new block of business numbers"
		}
		return "WhatsApp agrees"
	case has(`stage="primary_hello"`):
		return "the code has arrived from the phone"
	case has(`stage="refresh_code"`):
		return "the phone wants a new code"
	case has(`stage="companion_finish"`):
		return "answered, waiting for WhatsApp"
	case has("passkey_prologue_request"):
		return "WhatsApp wants a passkey (fingerprint) for this"
	case has("<error") && has("<iq"):
		if m := refused.FindStringSubmatch(node); m != nil {
			return "WhatsApp refuses a step with error " + m[1]
		}
	}
	return ""
}

func show(code string, again bool) {
	if again {
		fmt.Println("\n    The code before is no longer good. Type this one:")
	}
	fmt.Printf("\n    CODE:  %s\n\n    On the phone with Jarvis's number, in the WhatsApp (or WhatsApp Business) that has it:\n"+
		"    Linked devices > Link a device > Link with phone number instead. It is good for two minutes; then a new one comes.\n\n", code)
}

// link links this program once. Every failure says what it was: a number that is tried too often is not linked at all for a while.
func link(ctx context.Context, bot string) error {
	tell := func(s string) { fmt.Println("   ", time.Now().Format("15:04:05"), s) }
	wa, err := open(ctx, watch{waLog.Noop, tell})
	if err != nil {
		return err
	}
	if wa.Store.ID != nil {
		fmt.Println("already linked")
		return nil
	}
	today(ctx)
	online, failed, refresh := make(chan struct{}, 8), make(chan error, 8), make(chan struct{}, 8)
	wa.AddEventHandler(func(e any) {
		switch e := e.(type) {
		case *events.Connected:
			online <- struct{}{}
		case *events.PairCodeRefresh:
			refresh <- struct{}{}
		case *events.StreamError:
			failed <- errors.New("WhatsApp ended the linking with error " + e.Code)
		case *events.LoggedOut:
			failed <- fmt.Errorf("WhatsApp took it back at once (%v)", e.Reason)
		}
	})
	ask := func(first bool) error {
		code, err := wa.PairPhone(ctx, bot, first, whatsmeow.PairClientChrome, looksLike)
		if err != nil {
			return fmt.Errorf("WhatsApp gave no code: %w", err)
		}
		show(code, !first)
		return nil
	}
	defer wa.Disconnect()
	for range 3 {
		codes, err := wa.GetQRChannel(ctx)
		if err != nil {
			return err
		}
		if err = wa.Connect(); err != nil {
			return err
		}
		shown, more := false, true
		for more {
			var item whatsmeow.QRChannelItem
			select {
			case <-refresh:
				if err := ask(false); err != nil {
					return err
				}
				continue
			case err := <-failed:
				return err
			case item, more = <-codes:
			}
			switch {
			case !more:
			case item.Event == whatsmeow.QRChannelEventCode && !shown:
				shown = true
				if err := ask(true); err != nil {
					return err
				}
			case item.Event == whatsmeow.QRChannelEventPasskeyRequest:
				return errors.New("WhatsApp wants a passkey for this number, and a program has none")
			case item.Event == "error":
				return item.Error
			case item.Event == "success":
				fmt.Println("linked, one moment")
				select {
				case <-online: // it logs in again by itself after the linking
				case err := <-failed:
					return err
				case <-time.After(60 * time.Second):
					return errors.New("linked, but WhatsApp did not let it in")
				}
				time.Sleep(20 * time.Second) // the keys go up to WhatsApp now, and the phone finishes; leaving too early undoes it
				fmt.Println("ready")
				return nil
			}
		}
		wa.Disconnect()
	}
	return errors.New("no code was typed")
}
