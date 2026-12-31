package main

import (
	"context"
	"errors"
	"log"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/purpshell/meowcaller"
	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/types"
)

const (
	ringing = 45 * time.Second // how long it rings on his phone
	opening = 4 * time.Second  // from "answered" to the first sound of his: a silent phone may send none, then Jarvis speaks first
	dead    = 25 * time.Second // and when there is still none after this, the line is not working
)

// Phone calls the owner, and nobody else, and answers only him.
type Phone struct {
	wa    *whatsmeow.Client
	calls *meowcaller.Client
	mind  Mind
	owner types.JID // his number
	mu    sync.Mutex
	lid   types.JID // the name WhatsApp gives his number inside
	busy  bool
	read  int64  // when he last had the chat with Jarvis in front of him, in seconds since 1970; 0: never seen
	note  string // the file that remembers it

	// Tell lets Jarvis know what happens on the phone, so that he knows it everywhere. It comes back with the first sentence for a call
	// that he takes: he may have tried to reach him before. nil: nobody is told.
	Tell func(event map[string]any) string
}

func (p *Phone) told(event, by string, since time.Time) string {
	if p.Tell == nil {
		return ""
	}
	return p.Tell(map[string]any{"event": event, "by": by, "seconds": int(time.Since(since).Seconds())})
}

// Looked: he has read or written something in the chat. That tells whether he can have seen a message of Jarvis's; which message
// it was, or what is in it, is not kept.
func (p *Phone) Looked(when time.Time) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if t := when.Unix(); t > p.read {
		p.read = t
		if p.note != "" {
			_ = os.WriteFile(p.note, []byte(strconv.FormatInt(t, 10)), 0o600)
		}
	}
}

func (p *Phone) Remember(file string) {
	raw, _ := os.ReadFile(file)
	t, _ := strconv.ParseInt(strings.TrimSpace(string(raw)), 10, 64)
	p.mu.Lock()
	p.note, p.read = file, t
	p.mu.Unlock()
}

func (p *Phone) LastLook() int64 { p.mu.Lock(); defer p.mu.Unlock(); return p.read }

type liveLine struct{ call *meowcaller.Call }

func (l liveLine) Speak(v *Voice) { l.call.Play(v) }
func (l liveLine) Hangup() {
	if err := l.call.Hangup(); err != nil {
		log.Println("hanging up:", err)
	}
}

func NewPhone(wa *whatsmeow.Client, mind Mind, number string, opts ...meowcaller.Option) *Phone {
	p := &Phone{wa: wa, mind: mind, owner: types.NewJID(number, types.DefaultUserServer)}
	// for anybody else this device stays silent: it does not ring, answer or tell that it is there
	gate := meowcaller.WithOfferGate(func(o meowcaller.IncomingOffer) bool { return !o.Group && !o.Video && p.his(o.Creator) })
	p.calls = meowcaller.NewClient(wa, append(opts, gate)...)
	p.calls.OnIncomingCall(func(c *meowcaller.Call) { go p.pickUp(c) })
	return p
}

// Learn how WhatsApp names his number inside, so that his own calls are known at once.
func (p *Phone) Learn(ctx context.Context) {
	info, err := p.wa.GetUserInfo(ctx, []types.JID{p.owner})
	if err != nil {
		log.Println("his number could not be looked up:", err)
		return
	}
	for _, u := range info {
		if !u.LID.IsEmpty() {
			p.mu.Lock()
			p.lid = u.LID.ToNonAD()
			p.mu.Unlock()
		}
	}
}

func (p *Phone) his(who types.JID) bool {
	who = who.ToNonAD()
	p.mu.Lock()
	lid := p.lid
	p.mu.Unlock()
	return who == p.owner || !lid.IsEmpty() && who == lid
}

func (p *Phone) take() bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.busy {
		return false
	}
	p.busy = true
	return true
}

func (p *Phone) free() { p.mu.Lock(); p.busy = false; p.mu.Unlock() }

func (p *Phone) Busy() bool { p.mu.Lock(); defer p.mu.Unlock(); return p.busy }

// Silent is why his phone has not even rung: something here or at WhatsApp, not he.
type Silent struct{ error }

// Ring calls him and says the sentence when he answers. It comes back when he has answered or will not.
func (p *Phone) Ring(say string) error {
	if !p.take() {
		return Silent{errors.New("there is a call already")}
	}
	ctx, end := context.WithCancelCause(context.Background())
	soonest, stop := context.WithTimeout(ctx, 40*time.Second)
	defer stop()
	talk := NewTalk(nil, p.mind)
	if err := talk.Prepare(soonest, say); err != nil { // without a voice it would ring for nothing
		p.free()
		end(nil)
		return Silent{err}
	}
	call, err := p.calls.Call(soonest, "+"+p.owner.User)
	if err != nil {
		p.free()
		end(nil)
		return Silent{err}
	}
	log.Println("ringing")
	accepted, ready := make(chan struct{}), make(chan struct{})
	call.OnEnd(func(why string) { log.Println("the call is over:", why); end(errors.New(why)) })
	call.OnPeerAccept(sync.OnceFunc(func() { close(accepted) }))
	call.OnReady(sync.OnceFunc(func() { close(ready) }))
	talk.line = liveLine{call}
	call.Receive(meowcaller.SinkFunc(talk.Frame))
	give := func(why string) error {
		_ = call.Hangup()
		end(errors.New(why))
		p.free()
		return errors.New(why)
	}
	select {
	case <-accepted:
	case <-ctx.Done():
		p.free()
		return context.Cause(ctx)
	case <-time.After(ringing):
		return give("he did not answer")
	}
	log.Println("he answered")
	go func() {
		begun := time.Now()
		converse(ctx, talk, ready, say)
		end(nil)
		p.free()
		p.told("over", "jarvis", begun)
	}()
	return nil
}

// converse begins when the line is open. ready: the first sound of his has come.
func converse(ctx context.Context, talk *Talk, ready <-chan struct{}, say string) {
	select {
	case <-ready:
	case <-ctx.Done():
		return
	case <-time.After(opening):
		log.Println("no sound from him yet, Jarvis begins")
	}
	silent := time.AfterFunc(dead-opening, func() {
		select {
		case <-ready:
		case <-ctx.Done():
		default:
			log.Println("no sound has come over this line at all")
			talk.line.Hangup()
		}
	})
	defer silent.Stop()
	talk.Run(ctx, say)
}

// pickUp answers his own call.
func (p *Phone) pickUp(call *meowcaller.Call) {
	if !p.take() {
		_ = call.Reject()
		return
	}
	defer p.free()
	ctx, end := context.WithCancel(context.Background())
	defer end()
	log.Println("he calls")
	ready := make(chan struct{})
	call.OnEnd(func(why string) { log.Println("the call is over:", why); end() })
	call.OnReady(sync.OnceFunc(func() { close(ready) }))
	talk := NewTalk(liveLine{call}, p.mind)
	call.Receive(meowcaller.SinkFunc(talk.Frame))
	hello, begun := p.told("begun", "him", time.Now()), time.Now()
	if hello == "" {
		hello = "Yes, sir?"
	}
	_ = talk.Prepare(ctx, hello)
	defer p.told("over", "him", begun)
	if err := call.Answer(); err != nil {
		log.Println("it could not be answered:", err)
		return
	}
	converse(ctx, talk, ready, hello)
}
