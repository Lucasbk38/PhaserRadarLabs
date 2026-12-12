#!/usr/bin/env bash
# Copy the web radar to the Phaser's Raspberry Pi and start it there.
#   ./web_scan/deploy.sh                  copy, then run (Ctrl-C stops it and switches the beam RAM off)
#   ./web_scan/deploy.sh --sim            same, simulated targets (no Pluto needed)
#   ./web_scan/deploy.sh --steer spi      any server.py option is passed through
#   COPY_ONLY=1 ./web_scan/deploy.sh      copy only
# Then open http://phaser.local:8080 on the Mac.
# Needs ssh key access to analog@phaser.local, and the Pluto plugged into the Pi's USB.
set -euo pipefail
PI="${PI:-analog@phaser.local}"
DEST="${DEST:-aeris_scan}"
cd "$(dirname "$0")/.."
ssh "$PI" "mkdir -p $DEST"
rsync -az --delete --exclude __pycache__ \
  fmcw_core.py tdd_reset.py utils.py gain_cal_val.pkl phase_cal_val.pkl web_scan "$PI:$DEST/"
echo "copied to $PI:~/$DEST"
[ -n "${COPY_ONLY:-}" ] && exit 0
# A server left running (e.g. started over ssh without -t) holds the Pluto: "Device or resource busy".
# ([w] keeps pkill from matching the remote shell running this very command line)
ssh "$PI" "pkill -INT -f '[w]eb_scan/server.py' && sleep 3; pkill -KILL -f '[w]eb_scan/server.py'; true"
exec ssh -t "$PI" "cd $DEST && python3 -u web_scan/server.py $*"
