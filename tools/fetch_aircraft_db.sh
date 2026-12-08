#!/usr/bin/env bash
#
# fetch_aircraft_db.sh -- download the offline aircraft registry.
#
# ADS-B never broadcasts the aircraft model, the registration or the
# operator. It only broadcasts the 24-bit ICAO address, which is permanent
# and unique. This file maps that address to everything else.
#
# It is roughly 616,000 aircraft in an 8 MB gzipped CSV. It lands in data/,
# which is gitignored, so it is a download rather than a repo file. Rerun
# this occasionally to pick up new airframes.
#
# Source: https://github.com/wiedehopf/tar1090-db
# which repackages the database maintained at
# https://github.com/Mictronics/readsb
#
# Usage:
#     bash tools/fetch_aircraft_db.sh
set -euo pipefail

URL="https://raw.githubusercontent.com/wiedehopf/tar1090-db/csv/aircraft.csv.gz"
DEST="data/aircraft.csv.gz"

mkdir -p data
echo "downloading aircraft registry..."
curl -sL -o "$DEST" "$URL"
echo "wrote $DEST ($(du -h "$DEST" | cut -f1), $(gzip -dc "$DEST" | wc -l | tr -d ' ') aircraft)"
