#!/bin/bash
# Pocket Jarvis deployment. Run on the server as root:
#   bash deploy.sh install    copy the new code to /home/jarvis/app and run its offline tests (nothing switches)
#   bash deploy.sh switch     stop the old bot, start the new one (old code stays untouched)
#   bash deploy.sh bridge     put the new WhatsApp bridge in place and restart it (old one kept)
#   bash deploy.sh call       build the program that phones over WhatsApp, link it once and start it (the bridge is not touched)
#   bash deploy.sh call qr    the same, linked by scanning a picture: for a WhatsApp Business number that takes no typed code
#   bash deploy.sh home       Home Assistant, the ear of his phone (place, movement, sleep), as a user of its own that reaches only one door
#   bash deploy.sh home open  let the phone in from outside: encrypted, through Tailscale Funnel, once his account exists
#   bash deploy.sh check      try everything on the running Jarvis, one after another: PASS or FAIL; nothing of it stays
#   bash deploy.sh try        say everyday sentences to the running Jarvis and read how he sounds; nothing of it stays
#   bash deploy.sh rollback   go back to the version before this one in seconds (again: forward again)
#   bash deploy.sh rollback-v1  go back to the very first bot and bridge (it knows nothing of the copied trades)
#   bash deploy.sh status     which version is running, and its last log lines
set -e
APP=/home/jarvis/app
UNIT=/etc/systemd/system/jarvis.service
PY=/home/jarvis/venv/bin/python
SRC="$(cd "$(dirname "$0")" && pwd)/server"
WA=/home/jarvis/wa
TRADES=/home/jarvis/jarvis-data/autotrade.json                 # what is being opened or checked right now

again() {                                                      # does this service come back by itself? "yes / yes"
  if [ "$(systemctl show "$1" -p Restart --value)" != no ]; then printf 'yes / '; else printf 'NO / '; fi
  if systemctl is-enabled -q "$1" 2>/dev/null; then echo yes; else echo NO; fi
}

calm() {                                                       # an update must not cut off an order or "trade kontrol" (30 Dec: it did)
  for i in $(seq 60); do
    grep -qE '"(pending|begun)": \{"|"check": "' "$TRADES" 2>/dev/null || return 0
    [ "$i" = 1 ] && echo "--- a trade is being opened or checked right now, waiting for it (5 minutes at most)" >&2
    sleep 5
  done
}

new_go() { [ "$(go env GOVERSION 2>/dev/null | sed -nE 's/^go1\.([0-9]+).*/\1/p' | grep . || echo 0)" -ge 21 ]; }

get_go() {                                                     # the language the calling program is written in; from 1.21 on it updates itself
  new_go && return 0
  echo "--- installing Go, once"
  apt-get update -qq || true
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends golang-go ca-certificates >/dev/null || true
  for v in 1.25 1.24 1.23 1.22 1.21; do
    new_go && return 0
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "golang-$v-go" >/dev/null 2>&1 || continue
    export PATH="/usr/lib/go-$v/bin:$PATH"
  done
  new_go || { echo "This server has no Go that is new enough. Nothing was changed."; exit 1; }
}

case "$1" in
install)
  echo "--- the new code is tested first, about a minute. It is over when the last line says yes / yes: do not start it twice"
  # the new code is tested in app.new first; only if every test passes does it replace the current app
  rm -rf "$APP.new" && cp -r "$SRC" "$APP.new" && cp -r "$SRC/../bridge" "$APP.new/bridge" && cp -r "$SRC/../call" "$APP.new/call" && cp -r "$SRC/../home" "$APP.new/home"
  find "$APP.new" -name __pycache__ -prune -exec rm -rf {} +
  chown -R jarvis:jarvis "$APP.new"
  $PY -m pip install -q pytest >/dev/null 2>&1 || true
  # the packages the code needs (pinned in requirements.txt), so a new one such as telethon is never missing
  $PY -m pip install -q -r "$APP.new/requirements.txt" >/dev/null 2>&1 || echo "--- WARNING: could not install requirements.txt"
  echo "--- google-genai on this server: $($PY -m pip show google-genai 2>/dev/null | grep -i ^version)"
  echo "--- node for the WhatsApp bridge test: $(sudo -u jarvis sh -c 'command -v node' || echo MISSING)"
  echo "--- offline tests:"
  if (cd "$APP.new" && sudo -u jarvis $PY -m pytest -q -rs -p no:cacheprovider tests > /tmp/jarvis_tests.log 2>&1); then
    tail -4 /tmp/jarvis_tests.log
  else
    tail -40 /tmp/jarvis_tests.log
    echo "TESTS FAILED - nothing was changed, the running Jarvis is untouched."
    exit 1
  fi
  [ -d "$APP" ] && rm -rf "$APP.prev" && mv "$APP" "$APP.prev"
  mv "$APP.new" "$APP"
  echo "--- installed (previous version kept in $APP.prev)"
  ;;
switch)
  [ -f "$UNIT.v1" ] || cp "$UNIT" "$UNIT.v1"            # keep the old unit for rollback
  sed -e "s#^WorkingDirectory=.*#WorkingDirectory=$APP#" \
      -e "s#^ExecStart=.*#ExecStart=$PY $APP/main.py#" "$UNIT.v1" > "$UNIT"
  calm
  systemctl daemon-reload && systemctl restart jarvis
  sleep 8
  journalctl -u jarvis -n 25 --no-pager -o cat
  echo "--- starts again by itself after a crash / a reboot: Jarvis $(again jarvis), WhatsApp $(again jarvis-wa)"
  ;;
bridge)
  [ -f "$APP/bridge/wa_bridge.mjs" ] || { echo "run install first"; exit 1; }
  [ -f "$WA/wa_bridge.mjs.v1" ] || cp "$WA/wa_bridge.mjs" "$WA/wa_bridge.mjs.v1"   # keep the old bridge
  cp "$APP/bridge/wa_bridge.mjs" "$WA/wa_bridge.mjs" && chown jarvis:jarvis "$WA/wa_bridge.mjs"
  systemctl restart jarvis-wa
  sleep 6
  journalctl -u jarvis-wa -n 8 --no-pager -o cat
  ;;
call)
  get_go
  echo "--- building the calling program, a few minutes the first time ($(free -m | awk '/^Mem/ {print $7}') MB of memory are free)"
  bash "$SRC/../call/build.sh" /usr/local/bin/jarvis-call
  install -d -o jarvis -g jarvis -m 700 /home/jarvis/wa-call
  sudo -u jarvis /usr/local/bin/jarvis-call link ${2:+"$2"}
  cp "$SRC/../call/jarvis-call.service" /etc/systemd/system/jarvis-call.service
  systemctl daemon-reload && systemctl enable -q jarvis-call && systemctl restart jarvis-call
  sleep 8
  journalctl -u jarvis-call -n 5 --no-pager -o cat
  echo "--- starts again by itself after a crash / a reboot: the phone $(again jarvis-call)"
  ;;
check)
  python3 "$SRC/tests/selftest.py"
  ;;
try)
  python3 "$SRC/tests/conversation.py" ${2:+"$2"}
  ;;
home)
  H=/opt/jarvis-home; D=/var/lib/jarvis-home; HA=2026.12.4          # the version that was tried; a newer one is chosen by hand
  ask() { curl -s -m 5 -o /dev/null -w '%{http_code}' "${@:2}" "http://127.0.0.1:8123$1" || true; }
  outside() { ask /manifest.json -H 'X-Forwarded-For: 203.0.113.9' -H 'X-Forwarded-Proto: https'; }      # as Tailscale hands it over
  if [ "$2" = open ]; then
    [ "$(outside)" = 200 ] || { echo "Home Assistant is not running, or does not let anybody in: bash deploy.sh home"; exit 1; }
    if curl -s -m 5 http://127.0.0.1:8123/api/onboarding | tr -d ' ' | grep -q '"step":"user","done":false'; then
      echo "There is no account yet, and whoever comes first would make it. Make yours first, then open the door."; exit 1
    fi
    tailscale funnel --bg 8123
    echo "--- the address for the app on the phone:"
    tailscale funnel status | grep -o 'https://[^ ]*' | head -1
    exit 0
  fi
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 14, 2))' || { echo "Home Assistant $HA needs Python 3.14.2 or newer. Nothing was changed."; exit 1; }
  echo "--- installing Home Assistant $HA, a few minutes the first time"
  python3 -c 'import ensurepip, venv' 2>/dev/null || { apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv >/dev/null; }
  id jarvis-home >/dev/null 2>&1 || useradd -r -d "$D" -s /usr/sbin/nologin jarvis-home
  install -d -m 750 -o jarvis-home -g jarvis-home "$D" && install -d -m 755 "$H"
  [ -x "$H/venv/bin/pip" ] || python3 -m venv "$H/venv"
  # two parts it asks for are only there as C++ and are built here, not inside the service with its small memory (31 Dec: Python.h was missing)
  [ -f "$(python3 -c 'import sysconfig; print(sysconfig.get_path("include"))')/Python.h" ] && command -v g++ >/dev/null || {
    apt-get update -qq || true; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-dev g++ >/dev/null; }
  "$H/venv/bin/pip" install -q --no-cache-dir --disable-pip-version-check "homeassistant==$HA" pymicro-vad==1.0.1 pyspeex-noise==1.0.2
  chown -R jarvis-home:jarvis-home "$H/venv"
  install -m 755 "$SRC/../home/wall.sh" "$H/wall.sh"
  install -m 640 -o jarvis-home -g jarvis-home "$SRC/../home/configuration.yaml" "$D/configuration.yaml"
  systemctl stop jarvis-home 2>/dev/null || true                  # it would write its own over this one
  install -d -m 700 -o jarvis-home -g jarvis-home "$D/.storage"
  install -m 600 -o jarvis-home -g jarvis-home "$SRC/../home/http.json" "$D/.storage/http"
  cp "$SRC/../home/jarvis-home.service" /etc/systemd/system/jarvis-home.service
  systemctl daemon-reload && systemctl enable -q jarvis-home && systemctl restart jarvis-home
  echo "--- starting it, up to three minutes the first time"
  for i in $(seq 60); do [ "$(ask /api/mobile_app/registrations)" = 405 ] && break; sleep 3; done
  [ "$(ask /api/mobile_app/registrations)" = 405 ] || {
    journalctl -u jarvis-home -n 30 --no-pager -o cat; systemctl stop jarvis-home; echo "It did not start, so it was stopped. Do not go on."; exit 1; }
  if [ "$(outside)" != 200 ] || ss -ltnH 'sport = :8123' | awk '{print $4}' | grep -qv '^127.0.0.1:'; then
    systemctl stop jarvis-home; echo "It does not take what comes over Tailscale, or listens to the whole network, so it was stopped."; exit 1
  fi
  # the wall: from its user Jarvis must be out of reach, and the one door open
  if setpriv --reuid=jarvis-home --regid=jarvis-home --clear-groups curl -s -m 3 -o /dev/null http://127.0.0.1:8765/status; then
    systemctl stop jarvis-home; echo "The wall does not hold, so it was stopped. Nothing is open."; exit 1
  fi
  echo "--- it runs ($(ps -o rss= -C hass | awk '{s+=$1} END {print int(s/1024)}') MB), and it cannot reach Jarvis: the wall holds"
  echo "--- starts again by itself after a crash / a reboot: Home Assistant $(again jarvis-home)"
  ;;
rollback)
  [ -d "$APP.prev" ] || { echo "nothing to roll back"; exit 1; }
  mv "$APP" "$APP.swap" && mv "$APP.prev" "$APP" && mv "$APP.swap" "$APP.prev"
  systemctl restart jarvis
  echo "The previous version is running (the newer one is kept in $APP.prev; run rollback again to return to it)."
  ;;
rollback-v1)
  [ -f "$UNIT.v1" ] || { echo "nothing to roll back"; exit 1; }
  cp "$UNIT.v1" "$UNIT" && systemctl daemon-reload && systemctl restart jarvis
  if [ -f "$WA/wa_bridge.mjs.v1" ]; then
    cp "$WA/wa_bridge.mjs.v1" "$WA/wa_bridge.mjs" && systemctl restart jarvis-wa && echo "Old bridge is back."
  fi
  echo "Old Jarvis is running again."
  ;;
status)
  grep ExecStart "$UNIT"
  journalctl -u jarvis -n 15 --no-pager -o cat
  ;;
*) echo "usage: bash deploy.sh install|switch|bridge|call|home|rollback|rollback-v1|status"; exit 1 ;;
esac
