// Jarvis on the phone: a WhatsApp voice call to the owner, and back.
//
// It is a second linked device of the WhatsApp number that Jarvis writes from. The bridge that carries the messages and the
// trade alerts (bridge/wa_bridge.mjs) is another program with a login of its own: nothing that happens here can stop it.
//
//	jarvis-call link    link this program once: prints a code that is typed on the phone with Jarvis's number
//	jarvis-call serve   the service: POST 127.0.0.1:8771/call {"say": "..."} rings, GET /state tells whether it can
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"

	_ "github.com/ncruces/go-sqlite3/driver"
	_ "github.com/ncruces/go-sqlite3/embed"
	"github.com/purpshell/meowcaller"
	"github.com/rs/zerolog"
	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/store"
	"go.mau.fi/whatsmeow/store/sqlstore"
	"go.mau.fi/whatsmeow/types/events"
	waLog "go.mau.fi/whatsmeow/util/log"
	"google.golang.org/protobuf/proto"
)

const unlinked = 3 // the exit code for "not linked": the service does not start again by itself then

func env(name, or string) string {
	if v := os.Getenv(name); v != "" {
		return v
	}
	return or
}

var digits = regexp.MustCompile(`^\d{8,15}$`)

// numbers reads the two phone numbers of the bridge's config.env, nothing else.
func numbers(path string) (owner, bot string, err error) {
	f, err := os.Open(path)
	if err != nil {
		return "", "", err
	}
	defer f.Close()
	for lines := bufio.NewScanner(f); lines.Scan(); {
		name, v, _ := strings.Cut(strings.TrimSpace(lines.Text()), "=")
		v = strings.TrimPrefix(strings.Trim(strings.TrimSpace(v), `"'`), "+")
		switch strings.TrimSpace(name) {
		case "OWNER_NUMBER":
			owner = v
		case "BOT_NUMBER":
			bot = v
		}
	}
	if !digits.MatchString(owner) || !digits.MatchString(bot) {
		return "", "", errors.New("OWNER_NUMBER or BOT_NUMBER is missing in " + path)
	}
	return owner, bot, nil
}

func open(ctx context.Context) (*whatsmeow.Client, error) {
	dir := env("JARVIS_CALL_DIR", "/home/jarvis/wa-call")
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	syscall.Umask(0o077) // the login lies in there
	store.DeviceProps.Os = proto.String("Jarvis call")
	db, err := sqlstore.New(ctx, "sqlite3", "file:"+filepath.Join(dir, "session.db")+
		"?_pragma=foreign_keys(1)&_pragma=busy_timeout(10000)&_pragma=journal_mode(wal)", waLog.Stdout("store", "WARN", false))
	if err != nil {
		return nil, err
	}
	device, err := db.GetFirstDevice(ctx)
	if err != nil {
		return nil, err
	}
	wa := whatsmeow.NewClient(device, waLog.Stdout("whatsapp", "WARN", false))
	wa.ManualHistorySyncDownload = true // old chats are none of its business
	return wa, nil
}

// today says the version of WhatsApp that is out today: it turns away a program that has grown old.
func today(ctx context.Context) {
	short, stop := context.WithTimeout(ctx, 15*time.Second)
	defer stop()
	if v, err := whatsmeow.GetLatestVersion(short, http.DefaultClient); err == nil {
		store.SetWAVersion(*v)
	} else {
		log.Println("today's WhatsApp version is not known, going on with", store.GetWAVersion(), err)
	}
}

func link(ctx context.Context, bot string) error {
	wa, err := open(ctx)
	if err != nil {
		return err
	}
	if wa.Store.ID != nil {
		fmt.Println("already linked")
		return nil
	}
	today(ctx)
	online := make(chan struct{}, 8)
	wa.AddEventHandler(func(e any) {
		if _, ok := e.(*events.Connected); ok {
			online <- struct{}{}
		}
	})
	for range 3 {
		codes, err := wa.GetQRChannel(ctx)
		if err != nil {
			return err
		}
		if err = wa.Connect(); err != nil {
			return err
		}
		shown := false
		for item := range codes {
			switch {
			case item.Event == whatsmeow.QRChannelEventCode && !shown:
				shown = true
				code, err := wa.PairPhone(ctx, bot, true, whatsmeow.PairClientChrome, "Chrome (Linux)")
				if err != nil {
					wa.Disconnect()
					return fmt.Errorf("WhatsApp gave no code: %w", err)
				}
				fmt.Printf("\n    CODE:  %s\n\n    On the phone with Jarvis's number: WhatsApp > Linked devices > Link a device > Link with phone number instead.\n"+
					"    It is good for two minutes; then a new one comes.\n\n", code)
			case item.Event == "success":
				fmt.Println("linked, one moment")
				select {
				case <-online: // it logs in again by itself after the linking
				case <-time.After(60 * time.Second):
					return errors.New("linked, but WhatsApp did not let it in")
				}
				time.Sleep(8 * time.Second) // the keys go up to WhatsApp now
				wa.Disconnect()
				fmt.Println("ready")
				return nil
			case item.Event == "error":
				return item.Error
			}
		}
		wa.Disconnect()
	}
	return errors.New("no code was typed")
}

type server struct {
	phone *Phone
	up    func() bool
}

func (s server) handler() http.Handler {
	reply := func(w http.ResponseWriter, code int, v any) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(code)
		_ = json.NewEncoder(w).Encode(v)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /state", func(w http.ResponseWriter, _ *http.Request) {
		reply(w, 200, map[string]bool{"connected": s.up(), "calling": s.phone.Busy()})
	})
	mux.HandleFunc("POST /call", func(w http.ResponseWriter, r *http.Request) {
		var in struct{ Say string }
		if json.NewDecoder(http.MaxBytesReader(w, r.Body, 64<<10)).Decode(&in) != nil || strings.TrimSpace(in.Say) == "" {
			reply(w, 400, map[string]any{"answered": false, "why": "nothing to say"})
			return
		}
		if !s.up() {
			reply(w, 200, map[string]any{"answered": false, "why": "not connected to WhatsApp"})
			return
		}
		if err := s.phone.Ring(in.Say); err != nil {
			log.Println("no call:", err)
			reply(w, 200, map[string]any{"answered": false, "why": err.Error()})
			return
		}
		reply(w, 200, map[string]any{"answered": true})
	})
	return mux
}

func serve(ctx context.Context, owner string) (int, error) {
	wa, err := open(ctx)
	if err != nil {
		return 1, err
	}
	if wa.Store.ID == nil {
		return unlinked, errors.New("not linked yet: bash deploy.sh call")
	}
	today(ctx)
	over := make(chan int, 4)
	console := zerolog.New(zerolog.ConsoleWriter{Out: os.Stdout, NoColor: true, PartsExclude: []string{"time"}}).Level(zerolog.InfoLevel)
	brain := Brain{URL: env("JARVIS_URL", "http://127.0.0.1:8765"), HTTP: &http.Client{}}
	phone := NewPhone(wa, brain, owner, meowcaller.WithLogger(console))
	wa.AddEventHandler(func(e any) {
		switch e := e.(type) {
		case *events.Connected:
			log.Println("connected to WhatsApp")
			go phone.Learn(ctx)
		case *events.LoggedOut:
			log.Println("WhatsApp has unlinked it:", e.Reason, "- link it again with: bash deploy.sh call")
			over <- unlinked
		case *events.TemporaryBan:
			log.Println("WhatsApp has stopped it for a while:", e.String())
			over <- unlinked
		case *events.ClientOutdated:
			log.Println("WhatsApp wants a newer version of this program")
			over <- 1
		}
	})
	if err = wa.Connect(); err != nil {
		return 1, err
	}
	defer wa.Disconnect()
	api := &http.Server{Addr: env("JARVIS_CALL_ADDR", "127.0.0.1:8771"), ReadHeaderTimeout: 10 * time.Second,
		Handler: server{phone, func() bool { return wa.IsConnected() && wa.IsLoggedIn() }}.handler()}
	go func() {
		if err := api.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
			log.Println(err)
			over <- 1
		}
	}()
	defer api.Close()
	select {
	case <-ctx.Done():
		return 0, nil
	case code := <-over:
		return code, nil
	}
}

func main() {
	log.SetFlags(0) // the journal writes the time itself
	log.SetOutput(os.Stdout)
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	owner, bot, err := numbers(env("JARVIS_WA_CONFIG", "/home/jarvis/wa/config.env"))
	what, code := "", 1
	if len(os.Args) > 1 {
		what = os.Args[1]
	}
	switch {
	case err != nil:
	case what == "link":
		if err = link(ctx, bot); err == nil {
			code = 0
		}
	case what == "serve":
		code, err = serve(ctx, owner)
	default:
		err = errors.New("usage: jarvis-call link|serve")
	}
	stop()
	if err != nil {
		log.Println(err)
	}
	os.Exit(code)
}
