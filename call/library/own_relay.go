package meowcaller

// Added by build.sh to the calling library (package meowcaller); it is no part of the program in the folder above.
//
// A call goes over one of WhatsApp's relays. The one who calls has to say which one he sits on, as the phone does for its own calls;
// this library did that only for calls it takes. When his phone then chose another relay, the call stood, he heard Jarvis, and not a
// single packet of his came back (1 Jan). whatsapp-rust had the same trouble and cured it so (#1098, send_caller_relay_latency).

import (
	"context"
	"encoding/binary"
	"net"

	waBinary "go.mau.fi/whatsmeow/binary"
	"go.mau.fi/whatsmeow/types"

	"github.com/purpshell/meowcaller/signaling"
)

// tellOwnRelay announces the relay of a call we have begun to the devices it rings on, once.
func (e *engine) tellOwnRelay(callID string, ack *waBinary.Node) {
	e.mu.Lock()
	m := e.calls[callID]
	if m == nil || m.group || m.direction != CallDirectionOutgoing || m.ownRelayLatencySent || m.relay == nil {
		e.mu.Unlock()
		return
	}
	relay := getMediaRelayEndpoint(m.relay, false) // the one maybeStartMedia takes
	to, creator, devices := m.from, m.creator, ackDevices(ack)
	if len(devices) == 0 {
		devices = append(devices, m.rungDevices...)
	}
	m.ownRelayLatencySent = true
	e.mu.Unlock()
	if relay == nil || len(relay.addresses) == 0 {
		return
	}
	ip := net.ParseIP(relay.addresses[0].ipv4).To4()
	if ip == nil {
		return
	}
	latency := relay.c2rRTTMs
	if latency == 0 {
		latency = defaultOwnRelayLatencyMs
	}
	node := signaling.BuildRelayLatency(&signaling.RelayLatencyParams{
		CallID: callID, To: to, CallCreator: creator, LatencyMs: latency, RelayName: relay.relayName, Devices: devices,
		AddressBytes: binary.BigEndian.AppendUint16(append([]byte(nil), ip...), relay.addresses[0].port), CrossRegion: relay.crossRegion,
	})
	node.Attrs["id"] = e.nextCallNodeID() // without it the server leaves it aside
	if err := e.transmitCallNode(context.Background(), node); err != nil {
		e.c.log.Warn().Err(err).Str("call_id", callID).Msg("our relay could not be announced")
		return
	}
	e.c.log.Info().Str("call_id", callID).Str("relay_name", relay.relayName).Int("devices", len(devices)).Msg("our relay is announced")
}

// ackDevices are the devices the server lists in its answer to our offer.
func ackDevices(node *waBinary.Node) (out []types.JID) {
	for _, child := range node.GetChildren() {
		switch child.Tag {
		case "relay": // keys and addresses, never devices
		case "device":
			if jid, ok := child.Attrs["jid"].(types.JID); ok {
				out = append(out, jid)
			}
		default:
			out = append(out, ackDevices(&child)...)
		}
	}
	return out
}
