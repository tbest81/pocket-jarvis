package main

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"go.mau.fi/whatsmeow/types"
)

func TestSoundGoesThereAndBack(t *testing.T) {
	in := []float32{0, .5, -.5, 1, -1, 2, -2}
	got, err := unwav(wav(in))
	if err != nil || len(got) != len(in) {
		t.Fatal(got, err)
	}
	for i, x := range []float64{0, .5, -.5, 1, -1, 1, -1} {
		if math.Abs(float64(got[i])-x) > .001 {
			t.Error(i, got[i], x)
		}
	}
	b := wav(in)
	list := append(append(append([]byte{}, b[:36]...), "LIST\x03\x00\x00\x00abc\x00"...), b[36:]...) // as ffmpeg writes it
	if got, err = unwav(list); err != nil || len(got) != len(in) {
		t.Error("a chunk before the sound:", got, err)
	}
	copy(b[40:], "\xff\xff\xff\xff") // the length of a file that was written into a pipe
	if got, err = unwav(b); err != nil || len(got) != len(in) {
		t.Error("no true length:", got, err)
	}
	fast := wav(in)
	fast[24], fast[25] = 0xc0, 0x5d // 24000
	for _, bad := range [][]byte{nil, []byte("RIFFxxxxWAVE"), b[:20], fast, []byte(strings.Repeat("x", 99))} {
		if _, err := unwav(bad); err == nil {
			t.Error("taken for sound:", len(bad))
		}
	}
}

func TestJarvisIsAskedOnTheCallChannel(t *testing.T) {
	asked := map[string]map[string]string{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var raw map[string]any
		_ = json.NewDecoder(r.Body).Decode(&raw)
		in := map[string]string{}
		for k, v := range raw {
			in[k] = fmt.Sprint(v)
		}
		asked[r.URL.Path] = in
		switch r.URL.Path {
		case "/ask":
			_, _ = w.Write([]byte(`{"reply": "Fine, sir."}`))
		case "/transcribe":
			_, _ = w.Write([]byte(`{"text": "how are you"}`))
		case "/called":
			_, _ = w.Write([]byte(`{"say": "I tried to reach you, sir."}`))
		case "/tts":
			if in["text"] == "bad" {
				_, _ = w.Write([]byte(`{"error": "no voice"}`))
				return
			}
			_, _ = w.Write([]byte(`{"call_b64": "` + base64.StdEncoding.EncodeToString(wav(make([]float32, 99))) + `", "voice": "x"}`))
		}
	}))
	defer srv.Close()
	b, ctx := Brain{URL: srv.URL, HTTP: srv.Client()}, context.Background()
	if r, err := b.Ask(ctx, "merhaba"); r != "Fine, sir." || err != nil || asked["/ask"]["via"] != "call" || asked["/ask"]["text"] != "merhaba" {
		t.Error(r, err, asked)
	}
	if r, err := b.Hear(ctx, make([]float32, 160)); r != "how are you" || err != nil || asked["/transcribe"]["mime"] != "audio/wav" {
		t.Error(r, err)
	}
	if r, err := b.Say(ctx, "Yes, sir?"); len(r) != 99 || err != nil || asked["/tts"]["fmt"] != "call" {
		t.Error(len(r), err)
	}
	p := &Phone{Tell: b.Called}
	if say := p.told("begun", "him", time.Now().Add(-61*time.Second), true); say != "I tried to reach you, sir." ||
		fmt.Sprint(asked["/called"]) != "map[by:him deaf:false event:begun seconds:61]" {
		t.Error(say, asked["/called"])
	}
	if (&Phone{}).told("over", "him", time.Now(), true) != "" {
		t.Error("nobody to tell")
	}
	if _, err := b.Say(ctx, "bad"); err == nil || !strings.Contains(err.Error(), "no voice") {
		t.Error("an error in the answer is an error:", err)
	}
}

func TestOnlyHisNumbersAreRead(t *testing.T) {
	path := filepath.Join(t.TempDir(), "config.env")
	write := func(s string) { _ = os.WriteFile(path, []byte(s), 0o600) }
	write("# numbers\nOWNER_NUMBER=390000000001\r\n BOT_NUMBER = \"+390000000002\"\nOTHER=1\n")
	if o, b, err := numbers(path); o != "390000000001" || b != "390000000002" || err != nil {
		t.Error(o, b, err)
	}
	for _, s := range []string{"", "OWNER_NUMBER=390000000001", "OWNER_NUMBER=39 000\nBOT_NUMBER=390000000002"} {
		write(s)
		if _, _, err := numbers(path); err == nil {
			t.Errorf("%q is no pair of numbers", s)
		}
	}
	if _, _, err := numbers(path + "x"); err == nil {
		t.Error("no file")
	}
}

func TestNobodyElseIsAnswered(t *testing.T) {
	p := &Phone{owner: types.NewJID("390000000001", types.DefaultUserServer)}
	other, lid := types.NewJID("390000000009", types.DefaultUserServer), types.NewJID("77", types.HiddenUserServer)
	his := p.owner
	his.Device = 3
	if !p.his(p.owner) || !p.his(his) || p.his(other) || p.his(lid) || p.his(types.EmptyJID) {
		t.Error("before WhatsApp's own name for him is known")
	}
	p.lid = lid
	if !p.his(lid) || !p.his(p.owner) || p.his(types.NewJID("78", types.HiddenUserServer)) || p.his(types.NewJID("390000000001", types.HiddenUserServer)) {
		t.Error("with WhatsApp's own name for him")
	}
}

func TestTheDoorOnTheServer(t *testing.T) {
	up := false
	h := server{&Phone{}, func() bool { return up }}.handler()
	do := func(method, path, body string) (int, string) {
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest(method, path, strings.NewReader(body)))
		return w.Code, strings.TrimSpace(w.Body.String())
	}
	for _, c := range []struct {
		method, path, body string
		code               int
		want               string
	}{
		{"GET", "/state", "", 200, `{"calling":false,"connected":false,"read":0}`},
		{"POST", "/call", `{"say":"Hello, sir."}`, 200, `{"answered":false,"why":"not connected to WhatsApp"}`},
		{"POST", "/call", `{"say":" "}`, 400, `{"answered":false,"why":"nothing to say"}`},
		{"POST", "/call", `nonsense`, 400, `{"answered":false,"why":"nothing to say"}`},
		{"GET", "/call", "", 405, "Method Not Allowed"},
	} {
		if code, got := do(c.method, c.path, c.body); code != c.code || got != c.want {
			t.Errorf("%s %s %s: %d %s", c.method, c.path, c.body, code, got)
		}
	}
	up = true
	p := &Phone{busy: true}
	h = server{p, func() bool { return up }}.handler()
	if _, got := do("POST", "/call", `{"say":"Hello, sir."}`); got != `{"answered":false,"rang":false,"why":"there is a call already"}` {
		t.Error(got)
	}
	if !p.Busy() {
		t.Error("the call that is going on was forgotten")
	}
}

func TestWhenHeLastLooked(t *testing.T) {
	file := filepath.Join(t.TempDir(), "read.txt")
	p := &Phone{}
	p.Remember(file)
	if p.LastLook() != 0 {
		t.Error("nothing is known yet")
	}
	p.Looked(time.Unix(2000, 0))
	p.Looked(time.Unix(1000, 0)) // an older receipt that comes later
	again := &Phone{}
	again.Remember(file)
	if p.LastLook() != 2000 || again.LastLook() != 2000 {
		t.Error(p.LastLook(), "and after a restart", again.LastLook())
	}
	_ = os.WriteFile(file, []byte("nonsense"), 0o600)
	if again.Remember(file); again.LastLook() != 0 {
		t.Error("a broken file is no knowledge")
	}
}
