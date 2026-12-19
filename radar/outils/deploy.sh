#!/usr/bin/env bash
# Copy the web radar to the Phaser's Raspberry Pi and start it there.
#   ./radar/outils/deploy.sh                  copy, then run (Ctrl-C stops it and switches the beam RAM off)
#   ./radar/outils/deploy.sh --sim            same, simulated targets (no Pluto needed)
#   ./radar/outils/deploy.sh --steer spi      any server.py option is passed through
#   COPY_ONLY=1 ./radar/outils/deploy.sh      copy only
# Then open http://phaser.local:8080 on the Mac.
# Needs ssh key access to analog@phaser.local, and the Pluto plugged into the Pi's USB.
set -euo pipefail
PI="${PI:-analog@phaser.local}"
DEST="${DEST:-aeris_scan}"
cd "$(dirname "$0")/../.."  # repo root
ssh "$PI" "mkdir -p $DEST"
rsync -az --delete --exclude __pycache__ --exclude tests \
  radar "$PI:$DEST/"
echo "copied to $PI:~/$DEST"
[ -n "${COPY_ONLY:-}" ] && exit 0
# A server left running (e.g. started over ssh without -t) holds the Pluto: "Device or resource busy".
# ([w] keeps pkill from matching the remote shell running this very command line)
ssh "$PI" "pkill -INT -f '([r]adar|[w]eb_scan)/server.py' && sleep 3; pkill -KILL -f '([r]adar|[w]eb_scan)/server.py'; true"
exec ssh -t "$PI" "cd $DEST && python3 -u radar/server.py $*"
