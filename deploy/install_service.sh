#!/usr/bin/env bash
#
# install_service.sh -- the root half of the deploy, run ON THE PI.
#
#     sudo deploy/install_service.sh USER DIR LAT LON RANGE [EXTRA]
#
# deploy_pi.sh calls this over `ssh -t`, so the sudo password prompt lands
# in your terminal. Kept separate so nothing else in the deploy needs root.

set -euo pipefail

USER_="$1"; DIR="$2"; LAT="$3"; LON="$4"; RANGE="$5"; EXTRA="${6:-}"

sed -e "s|@USER@|$USER_|" -e "s|@DIR@|$DIR|g" \
    -e "s|@LAT@|$LAT|" -e "s|@LON@|$LON|" -e "s|@RANGE@|$RANGE|" \
    -e "s|@EXTRA@|$EXTRA|" \
    "$DIR/deploy/air_traffic_radar.service" > /etc/systemd/system/air_traffic_radar.service

systemctl daemon-reload
systemctl enable --quiet air_traffic_radar
systemctl restart air_traffic_radar
sleep 3
systemctl --no-pager --lines=5 status air_traffic_radar || true
