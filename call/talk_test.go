package main

import (
	"context"
	"errors"
	"math"
	"math/rand"
	"strings"
	"sync"
	"testing"
	"testing/synctest"
	"time"
)

// man is him on the other side of the line, and Jarvis behind it: sound goes both ways, a frame every 60 ms, in a time that
// the test runs through at once.
type man struct {
	mu      sync.Mutex
	voice   *Voice
	mine    [][]float32 // what he is about to say
	words   []string    // and what is written down of it, one after another
	noise   float64     // how loud it is around him
	echo    float64     // how much of Jarvis comes back
	silent  bool        // the line sends nothing at all while he is silent
	hung    bool
	hears   float64            // ms of Jarvis's voice he has heard
	said    []string           // what Jarvis was asked to make a sound of
	asked   []string           // what reached Jarvis
	replies map[string]string  // what Jarvis answers
	slow    map[string]float64 // and how many seconds it takes him
	broken  string             // "ask", "hear" or "say": that does not work
	end     context.CancelFunc
	wrote   int           // how many times something was sent to be written down
	until   time.Time     // when he last made a sound
	gap     time.Duration // from there until Jarvis was asked
}

func (m *man) Speak(v *Voice) {
	m.mu.Lock()
	old := m.voice
	m.voice = v
	m.mu.Unlock()
	if old != nil {
		_ = old.Close()
	}
}

func (m *man) Hangup() { m.mu.Lock(); m.hung = true; m.mu.Unlock(); m.end() }

func (m *man) Ask(ctx context.Context, text string) (string, error) {
	m.mu.Lock()
	m.asked, m.gap = append(m.asked, text), time.Since(m.until)
	reply, slow := m.replies[text], m.slow[text]
	m.mu.Unlock()
	if !wait(ctx, slow) {
		return "", ctx.Err()
	}
	if m.broken == "ask" {
		return "", errors.New("no answer")
	}
	return reply, nil
}

func (m *man) Hear(ctx context.Context, sound []float32) (string, error) {
	m.mu.Lock()
	m.wrote++
	m.mu.Unlock()
	if !wait(ctx, .6) {
		return "", ctx.Err()
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.broken == "hear" {
		m.broken = ""
		return "", errors.New("not written down")
	}
	if len(m.words) == 0 {
		return "", nil
	}
	w := m.words[0]
	m.words = m.words[1:]
	return w, nil
}

func (m *man) Say(ctx context.Context, text string) ([]float32, error) {
	if !wait(ctx, .5) {
		return nil, ctx.Err()
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.broken == "say" {
		return nil, errors.New("no voice")
	}
	m.said = append(m.said, text)
	return noise(0.2, 60*len(text)), nil // 60 ms a letter
}

func wait(ctx context.Context, d float64) bool {
	select {
	case <-ctx.Done():
		return false
	case <-time.After(time.Duration(d * float64(time.Second))):
		return true
	}
}

func noise(loud float64, ms int) []float32 {
	out := make([]float32, Rate*ms/1000)
	for i := range out {
		out[i] = float32((rand.Float64()*2 - 1) * loud * math.Sqrt(3))
	}
	return out
}

// says: he speaks for so long, and this is what is understood.
func (m *man) says(text string, ms int) {
	m.mu.Lock()
	defer m.mu.Unlock()
	pcm := noise(0.1, ms)
	for len(pcm) > 0 {
		n := min(Frame, len(pcm))
		m.mine, pcm = append(m.mine, append(make([]float32, 0, Frame), pcm[:n]...)), pcm[n:]
	}
	m.words = append(m.words, text)
}

// hear: only this will be written down from now on.
func (m *man) hear(words ...string) { m.mu.Lock(); m.words = words; m.mu.Unlock() }

func (m *man) line(ctx context.Context, t *Talk) {
	for beat := time.NewTicker(frameMS * time.Millisecond); ; {
		select {
		case <-ctx.Done():
			beat.Stop()
			return
		case <-beat.C:
		}
		m.mu.Lock()
		v := m.voice
		var f []float32
		if len(m.mine) > 0 {
			if f, m.mine = m.mine[0], m.mine[1:]; f != nil {
				m.until = time.Now()
			}
		}
		m.mu.Unlock()
		var his []float32
		if v != nil {
			his, _ = v.ReadFrame()
		}
		if level(his) > 0.01 {
			m.mu.Lock()
			m.hears += frameMS
			m.mu.Unlock()
		}
		if f == nil && m.silent {
			continue
		}
		out := noise(m.noise, frameMS)
		for i := range out {
			if i < len(f) {
				out[i] += f[i]
			}
			if i < len(his) {
				out[i] += float32(m.echo) * his[i]
			}
		}
		t.Frame(out)
	}
}

func (m *man) heardMS() float64 { m.mu.Lock(); defer m.mu.Unlock(); return m.hears }

func (m *man) got(t *testing.T, want ...string) {
	t.Helper()
	m.mu.Lock()
	defer m.mu.Unlock()
	if strings.Join(m.asked, "|") != strings.Join(want, "|") {
		t.Errorf("Jarvis was asked %q, want %q", m.asked, want)
	}
}

func (m *man) spoke(text string) bool {
	m.mu.Lock()
	defer m.mu.Unlock()
	return strings.Contains(strings.Join(m.said, " ")+" ", text)
}

const hello = "Good evening, sir."

// call runs a whole call; the story is told by the function, and over is closed when the call is.
func call(t *testing.T, m *man, story func(over <-chan struct{})) {
	t.Helper()
	synctest.Test(t, func(t *testing.T) {
		ctx, end := context.WithCancel(context.Background())
		m.end = end
		talk, over := NewTalk(m, m), make(chan struct{})
		go m.line(ctx, talk)
		go func() { talk.Run(ctx, hello); close(over) }()
		time.Sleep(3 * time.Second) // the greeting: 18 letters
		story(over)
		select {
		case <-over:
		default:
			end() // he hangs up
			<-over
		}
		end()
	})
}

func (m *man) gone(over <-chan struct{}) bool {
	select {
	case <-over:
		return true
	default:
		return false
	}
}

func after(d float64) { time.Sleep(time.Duration(d * float64(time.Second))) }

func TestAConversation(t *testing.T) {
	for _, silent := range []bool{false, true} {
		m := &man{silent: silent, noise: 0.002, replies: map[string]string{"what's the weather": "It is clear, two degrees.", "and tomorrow": "Rain, sir."}}
		call(t, m, func(over <-chan struct{}) {
			m.says("what's the weather", 1500)
			after(8)
			m.says("and tomorrow", 900)
			after(6)
			m.got(t, "what's the weather", "and tomorrow")
			if !m.spoke("It is clear, two degrees.") || !m.spoke("Rain, sir.") || m.hung {
				t.Error("he did not hear the answers:", m.said)
			}
			m.says("okay, see you later", 1200)
			after(6)
			<-over
			if !m.hung || !m.spoke("Goodbye, sir.") {
				t.Error("goodbye did not end the call")
			}
			m.got(t, "what's the weather", "and tomorrow")
		})
	}
}

func TestALongThoughtIsAnnounced(t *testing.T) {
	m := &man{replies: map[string]string{"piyasa nasıl": "Bitcoin yükseliyor efendim."}, slow: map[string]float64{"piyasa nasıl": 25}}
	call(t, m, func(<-chan struct{}) {
		m.says("piyasa nasıl", 1500)
		after(1.5 + .9 + .6)
		before := m.heardMS()
		after(3.5)
		if one := m.heardMS() - before; one < 900 || one > 1500 { // 19 letters
			t.Errorf("he heard %v ms while he waited", one)
		}
		after(40)
		if !m.spoke("Bitcoin yükseliyor efendim.") {
			t.Error("the answer was lost")
		}
	})
}

const long = "The first thing is your chemistry exam on the fourteenth of January. The second is the mail about your scholarship, which came this morning and wants an answer. And that is all."

func TestASentenceHasPausesAndAClickIsNone(t *testing.T) {
	m := &man{replies: map[string]string{"what is, well, tomorrow": "Rain, sir."}, slow: map[string]float64{"what is, well, tomorrow": 45}}
	call(t, m, func(<-chan struct{}) {
		m.says("what is, well, tomorrow", 900)
		m.mu.Lock()
		m.mine = append(append(m.mine, make([][]float32, 10)...), m.mine...) // 600 ms of silence in the middle
		m.mu.Unlock()
		after(4)
		m.got(t, "what is, well, tomorrow")
		before := m.heardMS()
		after(38)
		if waits := m.heardMS() - before; waits < 2500 || waits > 4500 { // one moment, still on it, still on it
			t.Errorf("he heard %v ms while he waited", waits)
		}
		after(12)
		m.says("a key falls down", 180)
		after(5)
		m.got(t, "what is, well, tomorrow")
	})
}

func TestHeWaitsNoLongerThanHeMust(t *testing.T) {
	m := &man{replies: map[string]string{"my day": "Nothing, sir."}, slow: map[string]float64{"my day": 2.8}}
	call(t, m, func(<-chan struct{}) {
		before := m.heardMS()
		m.says("my day", 1500)
		after(1.5 + 5)
		m.got(t, "my day")
		if m.gap > 1150*time.Millisecond || m.wrote != 1 { // 420 ms of silence, 600 ms to write it down
			t.Error("asked after", m.gap, "and written down", m.wrote, "times")
		}
		if heard := m.heardMS() - before; heard > 60*15 { // only the answer, without an announcement for less than three seconds
			t.Error("he heard", heard, "ms")
		}
	})
	m = &man{slow: map[string]float64{"a": 4, "b": 4, "c": 4}}
	call(t, m, func(<-chan struct{}) { // the announcements take turns
		for _, w := range []string{"a", "b", "c"} {
			m.says(w, 600)
			after(9)
		}
		m.got(t, "a", "b", "c")
	})
}

func TestEarsOnALongSentence(t *testing.T) {
	run := func(speech, pause int) (early, over, begun int) {
		e := Ears{}
		for i := 0; i < speech+pause+speech+30; i++ {
			f := noise(0.0005, frameMS)
			if i < speech || i >= speech+pause && i < speech+pause+speech {
				f = noise([]float64{0.1, 0.12, 0.002, 0.08}[i%4], frameMS) // syllables
			}
			if h, new := e.Hear(f, false); new {
				switch {
				case h.Begun:
					begun++
				case h.Early:
					early++
				case !h.Same || h.Sound == nil:
					t.Error("over, but not known what was written down before")
				default:
					over++
				}
			}
		}
		return
	}
	for _, c := range []struct{ speech, pause, early, over int }{
		{20, 5, 1, 1}, {20, 9, 2, 1}, {20, 13, 2, 2}, // 540 ms are a pause for breath, 780 ms the end
		{70, 13, 2, 1}, {70, 17, 2, 2}, // in a long sentence it takes 1020 ms
	} {
		if early, over, begun := run(c.speech, c.pause); early != c.early || over != c.over || begun != c.over {
			t.Errorf("%+v: %d early, %d over, %d begun", c, early, over, begun)
		}
	}
}

func TestOneMoreThing(t *testing.T) {
	for _, later := range []float64{1.9, 2.3, 2.8, 3.3} { // into the goodbye, and into the moment after it
		m := &man{replies: map[string]string{"no wait, the weather": "It is clear, two degrees."}}
		call(t, m, func(over <-chan struct{}) {
			m.says("goodbye", 600)
			after(later)
			m.says("no wait, the weather", 900)
			after(8)
			if m.got(t, "no wait, the weather"); m.gone(over) || !m.spoke("It is clear") {
				t.Error("he hung up in the middle of it", later)
			}
		})
	}
	m := &man{}
	call(t, m, func(over <-chan struct{}) {
		m.says("goodbye", 600)
		after(3)
		m.says("bye bye", 500) // he says it twice, and is not answered twice
		after(3)
		if !m.gone(over) || !m.hung || m.heardMS() > 60*float64(len(hello)+2*len(bye[0])) {
			t.Error("goodbye and goodbye", m.heardMS())
		}
	})
}

func TestHeIsInterrupted(t *testing.T) {
	m := &man{noise: 0.002, echo: 0.1, replies: map[string]string{"my day": long, "which mail": "The scholarship office, sir."}}
	call(t, m, func(<-chan struct{}) {
		m.says("my day", 900)
		after(6)
		before := m.heardMS()
		m.says("which mail", 1500)
		after(1.4)
		if m.heardMS()-before > 700 {
			t.Error("he went on speaking over him for", m.heardMS()-before, "ms")
		}
		after(8)
		m.got(t, "my day", "which mail")
		if !m.spoke("The scholarship office, sir.") {
			t.Error(m.said)
		}
		if total := m.heardMS(); total > float64(60*(len(hello)+len(long))) {
			t.Error("the interrupted answer went on afterwards:", total)
		}
	})
}

func TestACoughAndANodDoNotEndHisAnswer(t *testing.T) {
	for _, w := range []string{"", "yeah", "hı hı", "mhm, right"} {
		m := &man{replies: map[string]string{"my day": long}}
		call(t, m, func(<-chan struct{}) {
			m.says("my day", 900)
			after(6)
			m.says(w, 480)
			after(20)
			m.got(t, "my day")
			if want := float64(60 * (len(hello) + len(long) - 1)); math.Abs(m.heardMS()-want) > 400 {
				t.Errorf("%q: he heard %v ms of %v", w, m.heardMS(), want)
			}
		})
	}
}

func TestStopIsStop(t *testing.T) {
	for _, w := range []string{"stop", "okay okay", "tamam", "dur dur", "yeter Jarvis"} {
		m := &man{replies: map[string]string{"my day": long}}
		call(t, m, func(<-chan struct{}) {
			m.says("my day", 900)
			after(6)
			m.says(w, 600)
			after(1)
			before := m.heardMS()
			after(12)
			m.got(t, "my day")
			if m.heardMS() != before {
				t.Errorf("%q: he did not stop", w)
			}
		})
	}
}

func TestAYesIntoAQuestionIsAnAnswer(t *testing.T) {
	const q = "Just to be sure, sir: you want me to close the whole ALFA trade at the market price now. Yes or no?"
	m := &man{replies: map[string]string{"close alfa": q, "yes": "Closed, sir."}}
	call(t, m, func(<-chan struct{}) {
		m.says("close alfa", 900)
		after(6.5)
		m.says("yes", 480)
		after(6)
		m.got(t, "close alfa", "yes")
	})
}

func TestWhatHeSaysWhileJarvisThinks(t *testing.T) {
	for w, wins := range map[string]bool{"no, I mean tomorrow": true, "okay": false, "": false, "tamam bekliyorum": false} {
		m := &man{replies: map[string]string{"the weather": "It is raining in the whole country.", w: "Tomorrow it is dry."},
			slow: map[string]float64{"the weather": 6}}
		call(t, m, func(<-chan struct{}) {
			m.says("the weather", 900)
			after(5.5) // after "One moment, sir."
			m.says(w, 900)
			after(12)
			if m.spoke("Tomorrow it is dry.") != wins || m.spoke("It is raining in the whole country.") == wins {
				t.Errorf("%q: %q", w, m.said)
			}
		})
	}
	m := &man{replies: map[string]string{"the weather": "It is raining in the whole country."}, slow: map[string]float64{"the weather": 6}}
	call(t, m, func(<-chan struct{}) {
		m.says("the weather", 900)
		after(5.5)
		m.says("never mind", 900)
		after(12)
		if m.spoke("It is raining") {
			t.Error("he answers though he need not")
		}
		m.got(t, "the weather")
	})
}

func TestNobodyThere(t *testing.T) {
	m := &man{noise: 0.002}
	call(t, m, func(over <-chan struct{}) {
		after(24)
		if m.heardMS() > 1500 {
			t.Error("he asks too early")
		}
		after(8)
		if m.heardMS() < 2000 {
			t.Error("he did not ask whether he is there")
		}
		after(35)
		<-over
		if !m.hung || !m.spoke(leaving) {
			t.Error("the call never ends")
		}
	})
}

func TestHeHangsUp(t *testing.T) {
	for _, at := range []float64{0, 1, 2.5, 4, 6, 9} { // while he speaks, while it is written down, while Jarvis thinks and answers
		m := &man{replies: map[string]string{"my day": long}, slow: map[string]float64{"my day": 3}}
		call(t, m, func(<-chan struct{}) {
			m.says("my day", 1500)
			after(at)
		})
		if m.hung {
			t.Error("he hangs up a call that is over")
		}
	}
}

func TestSomethingDoesNotWork(t *testing.T) {
	m := &man{broken: "hear", replies: map[string]string{"my day": "Nothing, sir."}}
	call(t, m, func(<-chan struct{}) {
		m.says("lost", 900)
		after(8)
		m.hear()
		m.says("my day", 900)
		after(8)
		m.got(t, "my day")
		if !m.spoke(unheard) || !m.spoke("Nothing, sir.") {
			t.Error(m.said)
		}
	})
	m = &man{broken: "ask"}
	call(t, m, func(<-chan struct{}) {
		m.says("my day", 900)
		after(8)
		if !m.spoke(broken) {
			t.Error(m.said)
		}
	})
	m = &man{broken: "say"}
	call(t, m, func(over <-chan struct{}) { // without a voice it is a silent call that ends by itself
		m.says("my day", 900)
		after(120)
		<-over
	})
}

func TestTheStreetIsNoVoice(t *testing.T) {
	m := &man{noise: 0.03, replies: map[string]string{"my day": "Nothing, sir."}}
	call(t, m, func(<-chan struct{}) {
		after(6)
		m.hear()
		m.says("my day", 1500)
		m.mu.Lock()
		for i := range m.mine { // he speaks up there
			for j := range m.mine[i] {
				m.mine[i][j] *= 2.5
			}
		}
		m.mu.Unlock()
		after(7)
		m.got(t, "my day")
	})
}

func TestHisOwnEchoDoesNotStopHim(t *testing.T) {
	for _, echo := range []float64{0.02, 0.1, 0.14, 0.25} { // the last: a loudspeaker so loud that he hears himself once
		m := &man{echo: echo, replies: map[string]string{"my day": long}}
		call(t, m, func(<-chan struct{}) {
			after(3) // the greeting may have been held back for a moment
			m.says("my day", 900)
			after(3)
			if echo > 0.2 {
				m.hear("thing is your chemistry exam on the")
			}
			after(25)
			m.got(t, "my day")
			if want := float64(60 * (len(hello) + len(long) - 1)); math.Abs(m.heardMS()-want) > 400 {
				t.Errorf("echo %v: he heard %v ms of %v", echo, m.heardMS(), want)
			}
		})
	}
}

func TestALineThatStaysSilent(t *testing.T) { // 1 Jan: he said goodbye three times into a line that carried only Jarvis
	for i, comes := range []float64{-1, 0, 2, 6, -1} { // after how long his first sound is there; -1: never
		m, works := &man{silent: true}, true
		synctest.Test(t, func(t *testing.T) {
			ctx, end := context.WithCancel(context.Background())
			m.end = end
			talk, ready, over := NewTalk(m, m), make(chan struct{}), make(chan struct{})
			go m.line(ctx, talk)
			talk.second = i == 4
			go func() { works = converse(ctx, talk, ready, hello); close(over) }()
			if comes >= 0 {
				after(comes)
				close(ready)
			}
			after(6.5)
			if !m.spoke(hello) || m.heardMS() < 900 {
				t.Error("he answered and heard nothing", comes)
			}
			after(13)
			if gone := m.gone(over); gone == (comes >= 0) || gone && works {
				t.Error("a deaf line ends, a working one does not", comes, works)
			}
			if m.spoke(oneWay[0]) != (i == 0) || m.spoke(again2[0]) != (i == 4) {
				t.Error("what he is told about it", comes, m.said)
			}
			end()
			<-over
		})
	}
}

func TestWords(t *testing.T) {
	for w, want := range map[string]string{
		"Goodbye.": "Goodbye, sir.", "Good boy.": "Goodbye, sir.", "güle güle": "Görüşürüz efendim.", "he is a good boy": "", "okay, bye bye": "Goodbye, sir.", "That's all, thank you.": "Goodbye, sir.", "Görüşürüz kanka": "Görüşürüz efendim.",
		"tamam görüşürüz": "Görüşürüz efendim.", "Good night, Jarvis.": "Good night, sir.", "İyi geceler.": "İyi geceler efendim.", "you can hang up": "Goodbye, sir.",
		"trade kapat DOGE": "", "close the DOGE trade": "", "say goodbye to Adam for me": "", "what's the weather": "", "tamam": "", "okay": "",
		"is that all for tomorrow": "", "kapat şu müziği": "", "": ""} {
		if got := goodbye(w); got != want {
			t.Errorf("goodbye(%q) = %q", w, got)
		}
	}
	for text, n := range map[string]int{long: 2, "Yes, sir.": 1, "It is 2.5 degrees. Fine.": 1, "": 1, "A trade at 0.1234 is open and it makes money. The next one waits for its price.": 2} {
		if got := halves(text); len(got) != n || strings.Join(got, " ") != text {
			t.Errorf("halves(%q) = %q", text, got)
		}
	}
	if turkish("what is the weather in Ankara") || !turkish("yarın ne var") || !turkish("saat kac") {
		t.Error("the language of the short sentences")
	}
}
