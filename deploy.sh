#!/bin/bash
# Pocket Jarvis deployment. Run on the server as root:
#   bash deploy.sh install    copy the new code to /home/jarvis/app and run its offline tests (nothing switches)
#   bash deploy.sh switch     stop the old bot, start the new one (old code stays untouched)
#   bash deploy.sh bridge     put the new WhatsApp bridge in place and restart it (old one kept)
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

case "$1" in
install)
  echo "--- the new code is tested first, about a minute. It is over when the last line says yes / yes: do not start it twice"
  # the new code is tested in app.new first; only if every test passes does it replace the current app
  rm -rf "$APP.new" && cp -r "$SRC" "$APP.new" && cp -r "$SRC/../bridge" "$APP.new/bridge"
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
*) echo "usage: bash deploy.sh install|switch|bridge|rollback|rollback-v1|status"; exit 1 ;;
esac
