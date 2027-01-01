package main

import (
	"context"
	"log"
	"regexp"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// Line is the call as the talk sees it (phone.go: WhatsApp; the tests: a man made of sound files).
type Line interface {
	Speak(v *Voice)
	Hangup()
}

// Mind is what the talk needs from Jarvis (brain.go).
type Mind interface {
	Ask(ctx context.Context, text string) (string, error)
	Hear(ctx context.Context, sound []float32) (string, error)
	Say(ctx context.Context, text string) ([]float32, error)
}

var (
	patience = 25 * time.Second // he says nothing for so long: "Are you still there?", and after as much again he hangs up
	soon     = 3 * time.Second  // an answer that takes longer is announced (at 1.8 s the announcement itself was what he waited for)
	again    = 15 * time.Second
	atMost   = 40 * time.Minute        // a call that nobody ended
	hollow   = 5 * time.Second         // so long after Jarvis has spoken a line over which nothing at all has come is given up
	tail     = 1300 * time.Millisecond // (700 ms cut off his last word)
	echoes   = 400 * time.Millisecond  // his own last word can still come back
)

// Talk is one conversation on the phone.
type Talk struct {
	line   Line
	mind   Mind
	frames chan []float32
	heard  chan Heard
	voice  atomic.Pointer[Voice]
	myself atomic.Int32 // how often he has heard himself on his phone's loudspeaker
	turn   int          // which of the waits comes next
	next   string       // what he said while Jarvis was still speaking, already written down
	deaf   func() bool  // has nothing at all come from him over this line yet? nil: nobody can tell
	second bool         // this call was made because the last one was deaf
	mu     sync.Mutex
	stock  map[string][]float32 // sentences whose sound lies ready
}

func NewTalk(line Line, mind Mind) *Talk {
	return &Talk{line: line, mind: mind, frames: make(chan []float32, 64), heard: make(chan Heard, 16), stock: map[string][]float32{}}
}

// Frame takes 60 ms of his side of the line. It never blocks the call.
func (t *Talk) Frame(f []float32) {
	select {
	case t.frames <- append([]float32(nil), f...):
	default:
	}
}

func (t *Talk) listen(ctx context.Context) {
	ears, tick, spoke := Ears{}, time.NewTimer(time.Second), time.Time{}
	var early <-chan Written // what he has said so far is being written down
	drop := func() {}
	defer func() { drop() }()
	defer tick.Stop()
	defer func() { log.Printf("levels: room %.4f, echo %.4f, his voice %.4f", ears.room, ears.echo, ears.voice) }()
	for {
		tick.Reset(2 * frameMS * time.Millisecond)
		var f []float32
		select {
		case <-ctx.Done():
			return
		case f = <-t.frames:
		case <-tick.C:
		}
		if v := t.voice.Load(); v != nil && v.Sounding() {
			spoke = time.Now()
		}
		ears.strict = int(t.myself.Load())
		if h, new := ears.Hear(f, time.Since(spoke) < echoes); new {
			if h.Early {
				drop()
				early, drop = t.begin(ctx, h.Sound)
				continue
			}
			if h.Same && h.Sound != nil && early != nil {
				h.Written, drop = early, func() {}
			}
			select {
			case t.heard <- h:
			case <-ctx.Done():
				return
			}
			early = nil
		} else if early != nil && !ears.same { // he goes on: that was not all of it
			drop()
			early = nil
		}
	}
}

// Written is what a sentence was written down as.
type Written struct {
	Text string
	Err  error
	Took time.Duration
}

// begin has it written down in the background; the function gives it up.
func (t *Talk) begin(ctx context.Context, sound []float32) (<-chan Written, func()) {
	ctx, stop := context.WithCancel(ctx)
	out, begun := make(chan Written, 1), time.Now()
	go func() {
		defer stop()
		text, err := t.mind.Hear(ctx, sound)
		out <- Written{text, err, time.Since(begun)}
	}()
	return out, stop
}

const (
	there   = "Are you still there, sir?"
	leaving = "I will let you go then, sir. Goodbye."
	broken  = "Something went wrong on my side, sir."
	unheard = "I could not hear that, sir. Once more, please."
)

var ( // a line that carries only one way; English, Turkish
	oneWay = [2]string{"I cannot hear you, sir. I am ringing you again.", "Sizi duyamıyorum efendim. Tekrar arıyorum."}
	again2 = [2]string{"I still cannot hear you, sir. Please write to me.", "Sizi hâlâ duyamıyorum efendim. Bana yazın lütfen."}
)

var ( // English, Turkish; the first ones take turns
	waits = [][2]string{{"One moment, sir.", "Bir saniye efendim."}, {"Let me check, sir.", "Bakıyorum efendim."}}
	still = [2]string{"Still on it, sir.", "Hâlâ bakıyorum efendim."}
)

// Prepare makes the sound of a sentence before it is needed.
func (t *Talk) Prepare(ctx context.Context, text string) error {
	pcm, err := t.mind.Say(ctx, text)
	if err == nil {
		t.mu.Lock()
		t.stock[text] = pcm
		t.mu.Unlock()
	}
	return err
}

func (t *Talk) ready(text string) []float32 {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.stock[text]
}

// Run speaks first and then answers until one of them hangs up. ctx ends with the call. false: the line carried nothing of his.
func (t *Talk) Run(ctx context.Context, first string) bool {
	ctx, stop := context.WithTimeout(ctx, atMost)
	defer stop()
	go t.listen(ctx)
	go func() { // made while he hears the first sentence, so that they are there at once
		for _, s := range append(slices.Concat(waits[0][:], waits[1][:], still[:]), there, bye[0], bye[1]) {
			_ = t.Prepare(ctx, s)
		}
	}()
	t.say(ctx, first)
	asked, works, over := false, true, false // over: both have said goodbye
	for ctx.Err() == nil {
		text := t.next
		if t.next = ""; text == "" {
			long, silent := patience, t.deaf != nil && t.deaf()
			if silent {
				long = hollow
			}
			h, came := t.wait(ctx, long)
			if ctx.Err() != nil {
				break
			}
			if !came && silent {
				if !t.deaf() {
					continue // it has only just opened
				}
				words := oneWay
				if t.second {
					words = again2
				}
				log.Println("not a sound of his has come over this line")
				t.say(ctx, words[index(turkish(first))])
				works = false
				break
			}
			if !came {
				if asked {
					t.say(ctx, leaving)
					break
				}
				asked = true
				t.say(ctx, there)
				continue
			}
			var ok bool
			if text, ok = t.write(ctx, h); !ok {
				t.say(ctx, unheard)
				continue
			}
		}
		if text == "" {
			continue
		}
		asked = false
		if end := goodbye(text); end != "" {
			t.say(ctx, end)
			if t.next == "" { // his last word is still on its way; does he have one more thing?
				h, came := t.wait(ctx, tail)
				if came {
					t.next, _ = t.write(ctx, h)
				}
				if t.next == "" || goodbye(t.next) != "" {
					over = true
					break
				}
			}
			continue
		}
		t.answer(ctx, text)
	}
	if ctx.Err() == nil {
		if !over {
			time.Sleep(tail)
		}
		t.line.Hangup()
	}
	return works
}

// wait for the end of what he says; false: he has said nothing for so long.
func (t *Talk) wait(ctx context.Context, patience time.Duration) (Heard, bool) {
	timer := time.NewTimer(patience)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return Heard{}, false
		case <-timer.C:
			return Heard{}, false
		case h := <-t.heard:
			if h.Begun {
				timer.Reset(2 * time.Minute) // he is speaking: the ears end it
				continue
			}
			if h.Sound != nil {
				return h, true
			}
			timer.Reset(patience)
		}
	}
}

// end of the sentence that has just begun; false: it was no speech.
func (t *Talk) end(ctx context.Context) (Heard, bool) {
	for {
		select {
		case <-ctx.Done():
			return Heard{}, false
		case h := <-t.heard:
			if !h.Begun {
				return h, h.Sound != nil
			}
		}
	}
}

func (t *Talk) write(ctx context.Context, h Heard) (string, bool) {
	if h.Sound == nil {
		return "", true
	}
	over, w := time.Now(), h.Written
	if w == nil {
		w, _ = t.begin(ctx, h.Sound)
	}
	var got Written
	select {
	case <-ctx.Done():
		return "", false
	case got = <-w:
	}
	if got.Err != nil && ctx.Err() == nil {
		log.Println("he could not be written down:", got.Err)
		return "", false
	}
	text := strings.TrimSpace(got.Text)
	log.Printf("he said (%.1f s, written in %.1f s, waited %.1f s for it): %.80q", float64(len(h.Sound))/Rate, got.Took.Seconds(),
		time.Since(over).Seconds(), text)
	return text, true
}

// answer asks Jarvis and says what he answers. What he says in the meantime wins: he has thought of something else.
func (t *Talk) answer(ctx context.Context, text string) {
	type result struct {
		reply string
		err   error
	}
	got, begun := make(chan result, 1), time.Now()
	go func() {
		reply, err := t.mind.Ask(ctx, text)
		got <- result{reply, err}
	}()
	timer, said, never := time.NewTimer(soon), 0, false // never: he said "never mind" into the announcement
	defer timer.Stop()
	var r result
	for waiting := true; waiting; {
		select {
		case <-ctx.Done():
			return
		case r = <-got:
			waiting = false
		case <-timer.C:
			words := still
			if said == 0 {
				words = waits[t.turn%len(waits)]
				t.turn++
			}
			said++
			if w := t.play(ctx, words[index(turkish(text))]); hush.MatchString(w) && !fine.MatchString(w) {
				never = true
			}
			timer.Reset(again)
		}
	}
	if r.err != nil {
		log.Println("no answer:", r.err)
		r.reply = broken
	}
	log.Printf("answered after %.1f s: %.80q", time.Since(begun).Seconds(), r.reply)
	later := t.next // he said it into "One moment, sir."
	if t.next = ""; later == "" {
		later = t.meanwhile(ctx)
	}
	switch {
	case never && later == "":
	case hush.MatchString(later) && !fine.MatchString(later): // "never mind"
	case later == "" || fine.MatchString(later) || nod.MatchString(later): // "okay" to "One moment, sir." is no new question
		t.say(ctx, r.reply)
	default:
		t.next = later
	}
}

func index(b bool) int {
	if b {
		return 1
	}
	return 0
}

// meanwhile: did he say something while Jarvis was thinking? A sentence that has begun is heard to its end.
func (t *Talk) meanwhile(ctx context.Context) string {
	var all Heard
	for open := false; ; {
		if !open && len(t.heard) == 0 {
			break
		}
		select {
		case <-ctx.Done():
			return ""
		case h := <-t.heard:
			open = h.Begun
			if h.Sound != nil {
				if all.Written = h.Written; all.Sound != nil {
					all.Written = nil // two sentences: written down together
				}
				all.Sound = append(all.Sound, h.Sound...)
			}
		}
	}
	text, _ := t.write(ctx, all)
	return text
}

// play says one of the short sentences that lie ready, or nothing. It comes back with what he said into it to stop it.
func (t *Talk) play(ctx context.Context, text string) string {
	if pcm := t.ready(text); pcm != nil {
		v := NewVoice()
		v.Add(pcm)
		v.Last()
		return t.sound(ctx, v, text)
	}
	return ""
}

// say speaks a text and comes back when he has heard it or has interrupted it.
func (t *Talk) say(ctx context.Context, text string) {
	v := NewVoice()
	if pcm := t.ready(text); pcm != nil {
		v.Add(pcm)
		v.Last()
	} else {
		begun := time.Now()
		go func() {
			defer v.Last()
			for i, part := range halves(text) {
				pcm, err := t.mind.Say(ctx, part)
				if err != nil {
					if ctx.Err() == nil {
						log.Println("no voice for it:", err)
					}
					return
				}
				v.Add(pcm)
				if i == 0 {
					log.Printf("the first sentence has a voice after %.1f s", time.Since(begun).Seconds())
				}
			}
		}()
	}
	t.sound(ctx, v, text)
}

var word = regexp.MustCompile(`[\p{L}\p{N}]+`)

// echoOf: are these words his own, come back from a loudspeaker?
func echoOf(heard, own string) bool {
	words, there := word.FindAllString(strings.ToLower(heard), -1), 0
	mine := map[string]bool{}
	for _, w := range word.FindAllString(strings.ToLower(own), -1) {
		mine[w] = true
	}
	for _, w := range words {
		if mine[w] {
			there++
		}
	}
	return len(words) >= 4 && there*10 >= len(words)*8
}

// sound plays what he says. words: the text of it. It comes back with what he was stopped with.
func (t *Talk) sound(ctx context.Context, v *Voice, words string) string {
	question := strings.HasSuffix(strings.TrimSpace(words), "?") // then a "yes" in the middle of it is an answer, no nod
	t.voice.Store(v)
	defer t.voice.Store(nil)
	t.line.Speak(v)
	for {
		select {
		case <-ctx.Done():
			_ = v.Close()
			return ""
		case <-v.Done():
			return ""
		case h := <-t.heard:
			if !h.Begun {
				continue
			}
			v.Hold(true) // he is speaking: silence at once
			text := ""
			if over, came := t.end(ctx); came {
				text, _ = t.write(ctx, over)
			}
			if echoOf(text, words) {
				log.Println("that was my own voice")
				t.myself.Add(1)
				text = ""
			}
			if text == "" || !question && nod.MatchString(text) {
				v.Hold(false) // a cough, a door, a "yeah": go on where he was
				continue
			}
			if question || !hush.MatchString(text) { // "stop", "okay": he is silent and listens
				t.next = text
			}
			_ = v.Close()
			return text
		}
	}
}

var sentence = regexp.MustCompile(`[.!?…]["”')]*\s+`)

// halves: the first sentence, and all the rest. The first is on the line while the rest is being made.
func halves(text string) []string {
	text = strings.TrimSpace(text)
	for _, at := range sentence.FindAllStringIndex(text, -1) {
		if at[1] >= 25 && len(text)-at[1] >= 25 {
			return []string{strings.TrimSpace(text[:at[1]]), strings.TrimSpace(text[at[1]:])}
		}
	}
	return []string{text}
}

var (
	farewell = regexp.MustCompile(`(?i)^\W*(?:(?:ok(?:ay)?|alright|all right|thanks?(?: you)?|thank you|that'?s (?:all|it)|tamam\w*|sağ ?ol|teşekkür\w*|hadi|jarvis|sir|kanka|for now|then|o zaman)\W+)*` +
		`(?:good ?bye|good ?b[ou]y|bye(?: ?bye)?|see you(?: later| soon| tomorrow)?|(?:talk|speak) to you (?:later|soon|tomorrow)|good ?night|hang up|you can hang up|end the call` +
		`|that'?s (?:all|it)|görüşürüz|görüşmek üzere|güle güle|hoşça ?kal|kendine iyi bak|iyi geceler|kapat(?:abilirsin|ıyorum)?|telefonu kapat\w*|bay ?bay)` +
		`(?:\W+(?:jarvis|sir|kanka|then|now|for now|thanks?|thank you|sağ ?ol|teşekkür\w*|o zaman|bye|görüşürüz))*\W*$`)
	theirs = regexp.MustCompile(`(?i)[çğıİşöü]|\b(?:bir|ne|nas[iı]l|var|yok|bana|benim|mi|mu|bu|su|ile|icin|bak|tamam|kanka|saat|yarin|bugun|hava)\b`)
	nod    = regexp.MustCompile(`(?i)^\W*(?:(?:yes|yeah|yep|right|exactly|true|h+m+|m+h+m+|uh ?huh|aha|evet|aynen|doğru|hı ?hı)\W*)+$`)
	fine   = regexp.MustCompile(`(?i)^\W*(?:(?:ok|okay|sure|alright|all right|fine|no problem|take your time|tamam\w*|olur|peki|bekliyorum|sir|jarvis|kanka)\W*)+$`)
	hush   = regexp.MustCompile(`(?i)^\W*(?:(?:stop|wait|enough|quiet|shut up|never ?mind|forget it|cancel|ok|okay|alright|dur|bekle|sus|yeter|boş ?ver|vazgeç\w*|tamam\w*|jarvis|sir|kanka)\W*)+$`)
	night  = regexp.MustCompile(`(?i)good ?night|iyi geceler`)
)

var bye = [2]string{"Goodbye, sir.", "Görüşürüz efendim."}

func turkish(text string) bool { return theirs.MatchString(text) }

// goodbye: what Jarvis says when he ends the call with these words, or "" when it is something else.
func goodbye(text string) string {
	low := strings.NewReplacer("İ", "i", "I", "ı").Replace(text)
	if !farewell.MatchString(text) && !farewell.MatchString(low) {
		return ""
	}
	switch tr, n := turkish(text), night.MatchString(text) || night.MatchString(low); {
	case tr && n:
		return "İyi geceler efendim."
	case tr:
		return bye[1]
	case n:
		return "Good night, sir."
	}
	return bye[0]
}
