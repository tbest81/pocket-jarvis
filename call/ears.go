package main

import (
	"math"
	"slices"
)

// Ears turn the sound of the line into the things he said. WhatsApp hands over one frame of 60 ms after another; nothing at
// all may come while he is silent. A sentence begins with a little speech and is over after a short silence.
const (
	Rate     = 16000
	Frame    = 960 // samples of one frame: 60 ms
	frameMS  = 60
	before   = 6    // frames kept from before he was sure to be speaking, so that the first syllable is not lost
	pauseMS  = 780  // this much silence ends a sentence
	thinkMS  = 1020 // and this much when it is longer than longMS: he thinks while he speaks
	longMS   = 4000
	earlyMS  = 420   // after this much it may be over: it is written down already, so that he waits less
	leastMS  = 240   // less speech than this is a cough or a click
	longest  = 60000 // a sentence is never longer than this, in ms
	quietest = 0.008 // nothing below this is speech, however silent the room is
	steady   = 40    // frames: what never gets quieter for this long is a street or a fan, not a voice
)

// Heard is what the ears report: a sentence has begun, may be over (Early), or is over. Sound is empty when it was no speech after all.
type Heard struct {
	Begun, Early bool
	Same         bool // over, and he has said nothing since the last Early
	Sound        []float32
	Written      <-chan Written // what became of the last Early (talk.go)
}

type Ears struct {
	room   float64 // how loud it is when nobody speaks
	echo   float64 // how loud his own voice comes back from the other side while Jarvis speaks
	past   [][]float32
	loud   []bool
	sound  []float32
	on     bool
	spoken int // ms of speech in this sentence
	quiet  int // ms of silence at its end
	same   bool
	lately []float64
	voice  float64 // how loud he is, for the log
	strict int     // how often Jarvis has already taken himself for him in this call
}

func level(f []float32) float64 {
	if len(f) == 0 {
		return 0
	}
	sum := 0.0
	for _, x := range f {
		sum += float64(x) * float64(x)
	}
	return math.Sqrt(sum / float64(len(f)))
}

// Hear takes the next frame (nil: nothing came for that long). talking: Jarvis is speaking himself, so it takes a clear voice to
// interrupt him, louder than his own echo.
func (e *Ears) Hear(f []float32, talking bool) (Heard, bool) {
	v := level(f)
	if e.room == 0 {
		e.room = 0.003
	}
	if e.lately = append(e.lately, v); len(e.lately) > steady {
		e.lately = e.lately[1:]
		e.room = max(e.room, slices.Min(e.lately))
	}
	line := math.Max(quietest, 3*e.room)
	need := 3
	if talking && !e.on {
		line = max(0.03, 5*e.room, 2.5*e.echo) * float64(1+e.strict)
		need = 5
	}
	loud := v > line
	if !e.on {
		if talking {
			if loud {
				e.echo += (v - e.echo) * 0.02 // rather him than the echo
			} else {
				e.echo += (v - e.echo) * 0.1
			}
		} else {
			e.echo *= 0.98
			if !loud {
				e.room += (v - e.room) * 0.05
			}
		}
		if f == nil {
			f = make([]float32, Frame)
		}
		e.past, e.loud = append(e.past, f), append(e.loud, loud)
		if len(e.past) > before+need {
			e.past, e.loud = e.past[1:], e.loud[1:]
		}
		n := 0
		for _, l := range e.loud[max(0, len(e.loud)-need-1):] {
			if l {
				n++
			}
		}
		if n < need {
			return Heard{}, false
		}
		e.on, e.spoken, e.quiet, e.sound, e.same = true, n*frameMS, 0, nil, false
		for _, p := range e.past {
			e.sound = append(e.sound, p...)
		}
		e.past, e.loud = nil, nil
		return Heard{Begun: true}, true
	}
	if f == nil {
		f = make([]float32, Frame)
	}
	e.sound = append(e.sound, f...)
	if loud {
		e.voice += (v - e.voice) * 0.05
		e.spoken, e.quiet, e.same = e.spoken+frameMS, 0, false
	} else {
		e.quiet += frameMS
	}
	if e.quiet == earlyMS && e.spoken >= leastMS {
		e.same = true
		return Heard{Early: true, Sound: slices.Clone(e.sound)}, true
	}
	enough := pauseMS
	if len(e.sound) > longMS*Rate/1000 {
		enough = thinkMS
	}
	if e.quiet < enough && len(e.sound) < longest*Rate/1000 {
		return Heard{}, false
	}
	h := Heard{Sound: e.sound, Same: e.same}
	if e.spoken < leastMS {
		h.Sound = nil
	}
	e.on, e.sound = false, nil
	return h, true
}
