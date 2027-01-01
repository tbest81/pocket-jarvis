#!/bin/bash
# Builds the calling program from its sources, on the machine it will run on:   bash build.sh /usr/local/bin/jarvis-call
#
# WhatsApp's calls are spoken by github.com/purpshell/meowcaller (MIT). It is written for a copy of the WhatsApp library; here
# it is put on the original one (go.mau.fi/whatsmeow), so only one well-known library holds the login. Both are pinned to the
# commits that were read before they were used. Newer ones are not taken by themselves.
set -e
MEOWCALLER=c1b157f253b1
WHATSMEOW=64f7de68a738
OUT="$1"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${JARVIS_BUILD_DIR:-/root/.cache/jarvis-call}"
[ -n "$OUT" ] || { echo "usage: bash build.sh <where the program goes>"; exit 1; }

export GOFLAGS=-mod=mod GOTOOLCHAIN=auto CGO_ENABLED=0
# it shares the server with Jarvis: little memory, one step at a time, and the first to go when memory is short
export GOMEMLIMIT=500MiB GOGC=40
low() { nice -n 19 choom -n 900 -- "$@"; }

rm -rf "$WORK/src" && mkdir -p "$WORK/src"
cp "$HERE"/*.go "$HERE/go.mod" "$WORK/src/"
cd "$WORK/src"
mkdir ../fetch 2>/dev/null || true
got=$(cd ../fetch && low go mod download -json "github.com/purpshell/meowcaller@$MEOWCALLER")
from=$(printf '%s' "$got" | sed -n 's/^[[:space:]]*"Dir": "\(.*\)",\{0,1\}$/\1/p')
[ -d "$from" ] || { echo "$got"; echo "the calling library could not be fetched"; exit 1; }
cp -r "$from" meowcaller && chmod -R u+w meowcaller
grep -rl --include='*.go' polymorfa meowcaller | xargs sed -i 's#github.com/polymorfa/hypermeow#go.mau.fi/whatsmeow#g'
if grep -rq --include='*.go' polymorfa meowcaller; then echo "the calling library still needs the copy"; exit 1; fi
# and it learns to say which relay it sits on (library/own_relay.go tells why)
cp "$HERE/library/own_relay.go" meowcaller/
sed -i 's/^\te\.onRelay(callID, ack)$/&\n\te.tellOwnRelay(callID, ack)/' meowcaller/engine.go
[ "$(grep -c 'e\.tellOwnRelay(callID, ack)' meowcaller/engine.go)" = 1 ] || { echo "the calling library looks different than expected"; exit 1; }
(cd meowcaller && go mod edit -droprequire github.com/polymorfa/hypermeow -droprequire github.com/polymorfa/libsignal-protocol-go)
low go get "go.mau.fi/whatsmeow@$WHATSMEOW"
low go test -p 1 . >/tmp/jarvis_call_tests.log 2>&1 || { tail -30 /tmp/jarvis_call_tests.log; echo "TESTS FAILED - nothing was changed"; exit 1; }
tail -1 /tmp/jarvis_call_tests.log
low go build -p 1 -trimpath -ldflags "-s -w" -o "$OUT.new" .
mv "$OUT.new" "$OUT"
