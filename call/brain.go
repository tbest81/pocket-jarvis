package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"time"
)

// Brain is Jarvis himself, on this server. The call program only lends him an ear and a voice: the same memory, the same rules
// and the same question before anything that moves money ("via": "call" is a spoken channel, see server/jarvis/spoken.py).
type Brain struct {
	URL  string
	HTTP *http.Client
}

func (b Brain) post(ctx context.Context, path string, wait time.Duration, in, out any) error {
	ctx, stop := context.WithTimeout(ctx, wait)
	defer stop()
	body, err := json.Marshal(in)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, "POST", b.URL+path, bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	res, err := b.HTTP.Do(req)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(res.Body, 64<<20))
	if err != nil {
		return err
	}
	var failed struct{ Error string }
	if res.StatusCode != 200 || json.Unmarshal(raw, &failed) == nil && failed.Error != "" {
		return fmt.Errorf("%s: HTTP %d %.120s", path, res.StatusCode, failed.Error)
	}
	return json.Unmarshal(raw, out)
}

func (b Brain) Ask(ctx context.Context, text string) (string, error) {
	var out struct{ Reply string }
	err := b.post(ctx, "/ask", 3*time.Minute, map[string]string{"text": text, "via": "call"}, &out)
	return out.Reply, err
}

// Write down what he said. "" when it was no speech.
func (b Brain) Hear(ctx context.Context, sound []float32) (string, error) {
	var out struct{ Text string }
	err := b.post(ctx, "/transcribe", 40*time.Second,
		map[string]string{"audio_b64": base64.StdEncoding.EncodeToString(wav(sound)), "mime": "audio/wav", "via": "call"}, &out)
	return out.Text, err
}

// Say makes the sound of a text.
func (b Brain) Say(ctx context.Context, text string) ([]float32, error) {
	var out struct {
		Call string `json:"call_b64"`
	}
	if err := b.post(ctx, "/tts", 60*time.Second, map[string]string{"text": text, "fmt": "call"}, &out); err != nil {
		return nil, err
	}
	raw, err := base64.StdEncoding.DecodeString(out.Call)
	if err != nil {
		return nil, err
	}
	return unwav(raw)
}

// Called tells him about a call: {"event": "begun" or "over", "by": "him" or "jarvis", "seconds"}.
func (b Brain) Called(event map[string]any) string {
	var out struct{ Say string }
	if err := b.post(context.Background(), "/called", 4*time.Second, event, &out); err != nil {
		log.Println("Jarvis was not told about the call:", err)
	}
	return out.Say
}

func wav(sound []float32) []byte {
	n := len(sound) * 2
	b := bytes.NewBuffer(make([]byte, 0, 44+n))
	b.WriteString("RIFF")
	put := func(x any) { _ = binary.Write(b, binary.LittleEndian, x) }
	put(uint32(36 + n))
	b.WriteString("WAVEfmt ")
	put([]uint16{16, 0, 1, 1})
	put([]uint32{Rate, Rate * 2})
	put([]uint16{2, 16})
	b.WriteString("data")
	put(uint32(n))
	pcm := make([]int16, len(sound))
	for i, x := range sound {
		pcm[i] = int16(max(-1, min(1, x)) * 32767)
	}
	put(pcm)
	return b.Bytes()
}

// unwav reads 16 kHz mono 16 bit WAV. ffmpeg writes other chunks before the sound, and into a pipe no true length.
func unwav(b []byte) ([]float32, error) {
	if len(b) < 12 || string(b[:4]) != "RIFF" || string(b[8:12]) != "WAVE" {
		return nil, errors.New("no WAV")
	}
	good := false
	for at := 12; at+8 <= len(b); {
		name, size := string(b[at:at+4]), int(binary.LittleEndian.Uint32(b[at+4:]))
		at += 8
		if name == "fmt " && at+16 <= len(b) {
			good = binary.LittleEndian.Uint16(b[at:]) == 1 && binary.LittleEndian.Uint16(b[at+2:]) == 1 &&
				binary.LittleEndian.Uint32(b[at+4:]) == Rate && binary.LittleEndian.Uint16(b[at+14:]) == 16
		}
		if name == "data" {
			if !good {
				return nil, errors.New("not 16 kHz mono")
			}
			end := min(len(b), at+size)
			out := make([]float32, (end-at)/2)
			for i := range out {
				out[i] = float32(int16(binary.LittleEndian.Uint16(b[at+2*i:]))) / 32768
			}
			return out, nil
		}
		at += size + size%2
	}
	return nil, errors.New("a WAV without sound")
}
