#!/usr/bin/env bash
#
# deploy_pi.sh -- put the decoder on the window box and run it at boot.
#
#     deploy/deploy_pi.sh                      defaults below
#     PI=pi@skybox.local LAT=43.47 LON=-80.54 deploy/deploy_pi.sh
#     EXTRA=--no-registry deploy/deploy_pi.sh  skip registrations/models
#
# Run from the repo root on the Mac. Safe to run again after every change:
# it copies only what differs, and restarts the service.
#
# Needs: passwordless SSH to the Pi (ssh-copy-id once), and readsb already
# installed there. The Pi gets only what the server imports -- the package,
# the scripts, the page and the registry index -- not tests, CAD or C++.

set -euo pipefail

PI="${PI:-pi@skybox.local}"
DIR="${DIR:-air_traffic_radar}"            # relative to the Pi user's home
LAT="${LAT:-43.47}"
LON="${LON:--80.54}"
RANGE="${RANGE:-60}"             # scope range, nautical miles

cd "$(dirname "$0")/.."

# The registry. As an in-memory dict it is ~260 MB resident and a Pi 3 A+
# has ~270 MB free, so the Pi never gets the CSV. It gets the SQLite index
# built from it instead (tools/build_registry_db.py): ~30 MB on disk, a few
# MB of RAM. Rebuilt here on the Mac whenever the CSV is newer.
CSV=data/aircraft.csv.gz
DB=data/aircraft.sqlite
if [ -f "$CSV" ] && { [ ! -f "$DB" ] || [ "$CSV" -nt "$DB" ]; }; then
    echo "==> building registry index"
    python3 tools/build_registry_db.py "$CSV" "$DB"
fi
# With an index to ship, run with the registry on. Without one, keep it off:
# the server would otherwise fall back to loading a CSV into RAM if one were
# lying around on the Pi from an older deploy.
if [ -f "$DB" ]; then
    EXTRA="${EXTRA-}"
else
    echo "    no $DB (run tools/fetch_aircraft_db.sh); registry off"
    EXTRA="${EXTRA---no-registry}"
fi

echo "==> copying code to $PI:~/$DIR"
rsync -az --delete \
    --exclude '__pycache__' --exclude '*.pyc' --exclude 'hotspot.secret' \
    air_traffic_radar scripts web deploy requirements.txt "$PI:$DIR/"
if [ -f "$DB" ]; then
    rsync -az "$DB" "$PI:$DIR/data/"
fi
# The aircraft pictures (~11 MB, gitignored). The page shows AirCanada/AC_A220
# and friends from here; without them it falls back to the painted schematic.
if [ -d aircraft ]; then
    rsync -az --delete --include '*/' --include '*.png' --exclude '*' \
        aircraft "$PI:$DIR/"
fi

echo "==> python environment on the Pi"
ssh "$PI" bash -s -- "$DIR" <<'REMOTE'
set -euo pipefail
cd "$HOME/$1"
# The decoder is standard library only. The server needs Flask and nothing
# else -- not numpy, Pillow or pyModeS, which are for tools and tests and
# would take an hour to build on a Pi 3.
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
# Only when missing: a deploy over the Pi's own hotspot has no internet.
.venv/bin/python -c "import flask" 2>/dev/null || .venv/bin/pip install --quiet flask
chmod +x deploy/install_service.sh deploy/setup_hotspot.sh
REMOTE

# The fallback hotspot's password: made once, kept out of git, and read again
# by the desk unit's firmware build so the two always agree.
SECRET=deploy/hotspot.secret
if [ ! -s "$SECRET" ]; then
    # In a subshell without pipefail: head closing the pipe after 12
    # characters makes tr "fail", which would otherwise end this script
    # silently, right here.
    ( set +o pipefail; LC_ALL=C tr -dc 'a-km-np-z2-9' </dev/urandom | head -c 12 ) > "$SECRET"
    echo "    new hotspot password written to $SECRET"
fi
PSK="$(cat "$SECRET")"

echo "==> boot service + fallback hotspot (sudo on the Pi will ask for its password)"
ssh -t "$PI" "sudo \$HOME/$DIR/deploy/install_service.sh \$USER \$HOME/$DIR $LAT $LON $RANGE '$EXTRA' \
    && sudo \$HOME/$DIR/deploy/setup_hotspot.sh '$PSK'"

echo
echo "==> done. open http://${PI#*@}:5000"
