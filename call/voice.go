package main

import (
	"io"
	"sync"
)

// Voice is one answer on its way to his ear. The first sentence starts while the rest is still being made, and it can be held
// back when he begins to speak and go on when that was only a cough.
type Voice struct {
	mu     sync.Mutex
	parts  [][]float32
	last   bool // no more parts will come
	held   bool
	ended  bool
	done   chan struct{}
	played int // samples of speech he has heard
}

func NewVoice() *Voice { return &Voice{done: make(chan struct{})} }

func (v *Voice) Add(pcm []float32) {
	v.mu.Lock()
	defer v.mu.Unlock()
	if len(pcm) > 0 && !v.ended {
		v.parts = append(v.parts, pcm)
	}
}

func (v *Voice) Last() { v.mu.Lock(); v.last = true; v.mu.Unlock() }

func (v *Voice) Hold(on bool) { v.mu.Lock(); v.held = on; v.mu.Unlock() }

func (v *Voice) Done() <-chan struct{} { return v.done }

// Sounding: he hears it right now.
func (v *Voice) Sounding() bool {
	v.mu.Lock()
	defer v.mu.Unlock()
	return !v.ended && !v.held && len(v.parts) > 0
}

func (v *Voice) Played() int { v.mu.Lock(); defer v.mu.Unlock(); return v.played }

// ReadFrame gives the line its next 60 ms: speech, or silence while nothing is ready.
func (v *Voice) ReadFrame() ([]float32, error) {
	v.mu.Lock()
	defer v.mu.Unlock()
	f := make([]float32, Frame)
	if v.ended || v.last && len(v.parts) == 0 {
		v.end()
		return nil, io.EOF
	}
	if v.held {
		return f, nil
	}
	n := 0
	for n < Frame && len(v.parts) > 0 {
		k := copy(f[n:], v.parts[0])
		n += k
		if v.parts[0] = v.parts[0][k:]; len(v.parts[0]) == 0 {
			v.parts = v.parts[1:]
		}
	}
	v.played += n
	return f, nil
}

func (v *Voice) end() {
	if !v.ended {
		v.ended = true
		close(v.done)
	}
}

// Close is called by the line when something else is played, and by Jarvis when he is interrupted.
func (v *Voice) Close() error {
	v.mu.Lock()
	defer v.mu.Unlock()
	v.parts = nil
	v.end()
	return nil
}
