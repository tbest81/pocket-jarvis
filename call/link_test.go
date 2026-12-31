package main

import (
	"strings"
	"testing"

	waBinary "go.mau.fi/whatsmeow/binary"
	waLog "go.mau.fi/whatsmeow/util/log"
)

func TestTheStepsAreToldWithoutTheirKeys(t *testing.T) {
	for node, want := range map[string]string{
		`<notification from="s.whatsapp.net"><link_code_companion_reg stage="primary_hello"><primary_identity_pub>SECRET</primary_identity_pub></link_code_companion_reg></notification>`: "the code has arrived from the phone",
		`<notification><link_code_companion_reg stage="refresh_code" force_manual_refresh="false"/></notification>`:                                                                       "the phone wants a new code",
		`<iq id="1" type="set"><link_code_companion_reg stage="companion_finish">SECRET</link_code_companion_reg></iq>`:                                                                   "answered, waiting for WhatsApp",
		`<iq id="1"><pair-success><device-identity>SECRET</device-identity></pair-success></iq>`:                                                                                          "WhatsApp agrees",
		`<iq id="1"><pair-success><encryption-metadata version="1">SECRET</encryption-metadata></pair-success></iq>`:                                                                      "WhatsApp agrees, with the new block of business numbers",
		`<stream:error code="516"/>`:                                                                                   "WhatsApp ends it with error 516",
		`<stream:error code="515"/>`:                                                                                   "",
		`<notification type="passkey_prologue_request">SECRET</notification>`:                                          "WhatsApp wants a passkey (fingerprint) for this",
		`<iq id="2" type="error"><error code="429" text="rate-overlimit"/></iq>`:                                       "WhatsApp refuses a step with error 429",
		`<iq id="3" type="set"><link_code_companion_reg stage="companion_hello">SECRET</link_code_companion_reg></iq>`: "",
		`<iq id="4" type="result"/>`:                                                                                   "",
	} {
		var told []string
		w := watch{waLog.Noop, func(s string) { told = append(told, s) }}.Sub("Recv")
		w.Debugf("%s", node)
		if got := strings.Join(told, "|"); got != want {
			t.Errorf("%s\n told %q, want %q", node, got, want)
		}
	}
	var told []string
	w := watch{waLog.Noop, func(s string) { told = append(told, s) }}
	w.Infof("nothing %s", "SECRET")
	w.Errorf("Unknown stream error: %s", `<stream:error code="516"><x>SECRET</x></stream:error>`)
	w.Warnf("Failed to pair device: %v", "hmac\n mismatch")
	if strings.Join(told, "|") != "WhatsApp library: Unknown stream error:|WhatsApp library: Failed to pair device: hmac  mismatch" {
		t.Errorf("%q", told)
	}
}

func TestTheWordsAreThoseOfTheLibrary(t *testing.T) {
	inside := waBinary.Node{Tag: "link_code_companion_reg", Attrs: waBinary.Attrs{"stage": "primary_hello", "jid": "x"}, Content: []waBinary.Node{
		{Tag: "primary_identity_pub", Content: []byte{1, 2, 3}}}}
	for want, node := range map[string]waBinary.Node{
		"the code has arrived from the phone": {Tag: "notification", Attrs: waBinary.Attrs{"id": "1"}, Content: []waBinary.Node{inside}},
		"WhatsApp ends it with error 516":     {Tag: "stream:error", Attrs: waBinary.Attrs{"code": "516"}},
		"WhatsApp refuses a step with error 400": {Tag: "iq", Attrs: waBinary.Attrs{"type": "error"}, Content: []waBinary.Node{
			{Tag: "error", Attrs: waBinary.Attrs{"text": "bad-request", "code": "400"}}}},
		"WhatsApp agrees": {Tag: "iq", Content: []waBinary.Node{{Tag: "pair-success", Content: []waBinary.Node{{Tag: "device-identity", Content: []byte{9}}}}}},
	} {
		var told []string
		watch{waLog.Noop, func(s string) { told = append(told, s) }}.Debugf("%s", &node)
		if strings.Join(told, "|") != want {
			t.Errorf("%s\n told %q, want %q", &node, told, want)
		}
	}
}
