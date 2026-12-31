#!/bin/bash
# Home Assistant can be reached from the internet (its login page). Should anybody ever get into it, he must not reach Jarvis from there:
# his API takes "trade kapat" from everybody on this machine. So the user jarvis-home gets to none of these ports. Runs as root before
# every start; when it fails, Home Assistant does not start.
set -e
for p in 8765 8766 8767 8768 8771; do
  for t in iptables ip6tables; do
    rule=(OUTPUT -o lo -p tcp --dport $p -m owner --uid-owner jarvis-home -j REJECT)
    $t -w 10 -C "${rule[@]}" 2>/dev/null || $t -w 10 -I "${rule[@]}"
  done
done
