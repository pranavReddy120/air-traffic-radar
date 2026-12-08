"""
render_ascii.py -- draw a radar scope in the terminal from a snapshot file.

    python scripts/track.py data/sample.txt --json snapshot.json
    python scripts/render_ascii.py snapshot.json --lat 51.5 --lon -0.5

WHY THIS EXISTS
---------------
Two reasons, and the second one is the real one.

The obvious one: it is a radar scope you can look at without a browser, and
it is how you tell at a glance whether the decoder is producing sensible
geography or a cloud of noise.

The one that matters: THIS PROGRAM IS THE PROOF THAT THE BOUNDARY IS REAL.

It reads a JSON file. It imports the lat/lon-to-screen maths, because that
is deliberately shared with every other renderer. It imports nothing else
from this project -- no decoder, no CRC, no CPR, no aircraft table -- and
tests/test_snapshot_boundary.py enforces that by running this file in a
process where those modules cannot be imported at all.

If that ever stops passing, something leaked across the boundary, and the
display layer has grown a dependency on the decoder that will have to be
untangled before any of this can be rewritten in C for a microcontroller.
Finding that out in week one is worth far more than the hour it costs.
"""

import argparse
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The ONLY import from this project. Pure trigonometry, no state, shared on
# purpose so the browser and the hardware renderer cannot drift apart.
from air_traffic_radar.geo import haversine_nm, to_radar_xy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("snapshot")
    ap.add_argument("--lat", type=float, default=51.5, help="receiver latitude")
    ap.add_argument("--lon", type=float, default=-0.5, help="receiver longitude")
    ap.add_argument("--range", type=float, default=250.0, help="scope range, NM")
    ap.add_argument("--width", type=int, default=79, help="columns")
    args = ap.parse_args()

    with open(args.snapshot) as f:
        aircraft = json.load(f)

    # Terminal cells are about twice as tall as they are wide, so a scope
    # drawn on a square grid of characters comes out as an ellipse. Halving
    # the row count is what makes the rings look round.
    width = args.width | 1
    height = width // 2 | 1
    radius = width // 2

    grid = [[" "] * width for _ in range(height)]
    cx, cy = radius, height // 2

    # Range rings at a quarter, a half and three quarters of the scope.
    for fraction in (0.25, 0.5, 0.75, 1.0):
        for step in range(360):
            angle = math.radians(step)
            x = int(round(cx + radius * fraction * math.sin(angle)))
            y = int(round(cy - (height // 2) * fraction * math.cos(angle)))
            if 0 <= x < width and 0 <= y < height and grid[y][x] == " ":
                grid[y][x] = "." if fraction < 1.0 else "o"

    grid[cy][cx] = "+"

    plotted = 0
    beyond = 0
    unplaced = 0
    labels = []

    for a in aircraft:
        if a["lat"] is None:
            unplaced += 1
            continue

        x, y, inside = to_radar_xy(
            a["lat"], a["lon"], args.lat, args.lon, args.range, radius
        )
        if not inside:
            beyond += 1
            continue

        # to_radar_xy works in a square pixel space. Squashing y here rather
        # than inside that function keeps the shared maths free of any
        # assumption about the display it is drawing on -- the round LCD is
        # square-pixelled and will want it unsquashed.
        col = int(round(cx + x))
        row = int(round(cy + y * (height / width)))
        if not (0 <= col < width and 0 <= row < height):
            continue

        grid[row][col] = "#"
        plotted += 1
        labels.append((
            haversine_nm(args.lat, args.lon, a["lat"], a["lon"]),
            a["icao"], a["callsign"] or "-", a["altitude_ft"],
            a["ground_speed_kt"], a["track_deg"],
        ))

    print()
    print(f"  receiver {args.lat:.3f}, {args.lon:.3f}   range {args.range:.0f} NM")
    print()
    for row in grid:
        print("  " + "".join(row))
    print()
    print(f"  {plotted} on scope, {beyond} beyond range, {unplaced} without a fix")
    print()

    labels.sort()
    print(f"  {'DIST':>6}  {'ICAO':<7} {'CALLSIGN':<9} {'ALT':>7} {'GS':>5} {'TRK':>5}")
    for distance, icao, callsign, alt, gs, trk in labels[:12]:
        alt_s = f"{alt:,}" if alt is not None else "-"
        gs_s = f"{gs:.0f}" if gs is not None else "-"
        trk_s = f"{trk:.0f}" if trk is not None else "-"
        print(f"  {distance:>6.1f}  {icao:<7} {callsign:<9} {alt_s:>7} "
              f"{gs_s:>5} {trk_s:>5}")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
