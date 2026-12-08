"""
sightings.py -- what has flown past the window box, summarised.

    rsync -a pi@skybox.local:air_traffic_radar/data/sightings/ data/sightings/
    python scripts/sightings.py                      everything pulled so far
    python scripts/sightings.py data/sightings/2026-10-14.csv

Reads the daily CSVs the Pi writes (air_traffic_radar/sightings.py) and answers three
questions: who flies past, on what, and which airline/type pairs are seen
most often WITHOUT a picture -- the to-do list for the artwork folder.
"""

import argparse
import csv
import glob
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.airlines import AIRLINES
from air_traffic_radar.art.assets import catalogue


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*", help="CSV files (default: data/sightings/*.csv)")
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    files = args.files or sorted(glob.glob(os.path.join(root, "data", "sightings", "*.csv")))
    if not files:
        print("no sightings yet -- pull them from the Pi first:")
        print("  rsync -a pi@skybox.local:air_traffic_radar/data/sightings/ data/sightings/")
        return 1

    rows = []
    for path in files:
        with open(path, newline="") as f:
            rows.extend(csv.DictReader(f))

    # Re-resolve every picture against TODAY's catalogue. The logged column
    # says what the radar drew at the time; after adding artwork the question
    # is what it would draw now.
    cat = catalogue()
    for r in rows:
        hit = cat.resolve(r["type_code"], r["operator_icao"])
        r["picture"] = cat.assets[hit.asset_id]["file"] if hit.path else ""

    # The same airframe on two flights is two visits; count both, but also
    # say how many distinct aircraft that was.
    named = [r for r in rows if r["callsign"]]
    print()
    print(f"  {len(rows):,} visits by {len({r['icao'] for r in rows}):,} aircraft "
          f"over {len(files)} day(s), {files[0][-14:-4]} to {files[-1][-14:-4]}")
    print(f"  {len(named):,} with a callsign, "
          f"{sum(1 for r in rows if r['picture']):,} drawn with a real picture")

    by_airline = defaultdict(Counter)
    pictured = Counter()
    for r in named:
        key = r["operator_icao"] or "(none)"
        by_airline[key][r["type_code"] or "?"] += 1
        pictured[key] += bool(r["picture"])
    # Today's name table, not the logged column: names added since still show.
    names = dict(AIRLINES)

    print()
    print("  AIRLINES                         VISITS  PICTURED  TYPES")
    for op, types in sorted(by_airline.items(), key=lambda kv: -sum(kv[1].values()))[: args.top]:
        n = sum(types.values())
        label = f"{op} {names.get(op, '')}"[:32]
        mix = ", ".join(f"{t}×{c}" for t, c in types.most_common(4))
        print(f"  {label:<32} {n:>6}  {pictured[op]:>8}  {mix}")

    # The to-do list. Grouped by family, because one picture serves a whole
    # family: three A321s and two A320s are one missing drawing, not two.
    missing = Counter()
    for r in named:
        if r["picture"] or not r["operator_icao"]:
            continue
        family = cat.type_to_family.get(r["type_code"])
        if family:
            missing[(r["operator_icao"], cat.families[family]["name"])] += 1

    print()
    print("  MOST SEEN WITHOUT A PICTURE (airline + family)")
    for (op, family), n in missing.most_common(args.top):
        print(f"  {n:>4}  {op:<4} {names.get(op, ''):<24} {family}")

    alts = [int(r["max_alt_ft"]) for r in rows if r["max_alt_ft"]]
    near = [float(r["closest_nm"]) for r in rows if r["closest_nm"]]
    if alts and near:
        print()
        print(f"  highest {max(alts):,} ft   closest {min(near)} NM   "
              f"furthest closest-approach {max(near)} NM")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
