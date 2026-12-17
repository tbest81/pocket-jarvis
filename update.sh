#!/bin/bash
# Put this package live and check it. Run as root on the server:  bash update.sh
# 1 offline tests (stops here if anything fails)  2 new Jarvis  3 new WhatsApp bridge  4 live self-test
cd "$(dirname "$0")" || exit 1
echo "================ 1. offline tests ================"
bash deploy.sh install || exit 1
echo; echo "================ 2. Jarvis ================"
bash deploy.sh switch | tail -4
echo; echo "================ 3. WhatsApp bridge ================"
bash deploy.sh bridge
echo; echo "================ 4. live self-test ================"
mkdir -p /home/jarvis/tests && cp /home/jarvis/app/tests/selftest.py /home/jarvis/tests/selftest.py
chown -R jarvis:jarvis /home/jarvis/tests
sleep 10
python3 /home/jarvis/tests/selftest.py | tail -21
