"""
callsigns.py -- pull every flight number out of the sample and list them.

WHAT THIS IS
------------
The first time the project produces something a human can read. It runs the
whole file through the decoder and prints every aircraft it heard announce
itself.

Note what it is NOT doing: it is not tracking planes, not holding state
between messages beyond a dictionary of what it has seen, not aging anything
out. That comes later with the real aircraft table. This is a one-pass
listing.

Usage:
    python scripts/callsigns.py data/sample.txt
"""

import os
import sys
from collections import defaultdict

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from air_traffic_radar.decode import decode_identification
from air_traffic_radar.frame import parse_frame


def main():
    if len(sys.argv) != 2:
        print("usage: callsigns.py <sample.txt>")
        return 1

    # For each aircraft, remember what it called itself and how many times.
    #
    # Why count? Because an aircraft repeats its callsign, and if two of
    # those repeats disagree, one of them is corrupted in a way that still
    # passed the checksum, or our decoder has a bug. Counting lets us see
    # that instead of silently keeping whichever arrived last.
    #
    # defaultdict(dict) means "a dictionary whose missing values start as an
    # empty dictionary", so we can write seen[icao][name] += 1 without
    # checking whether icao is there first.
    seen = defaultdict(dict)
    categories = {}       # icao -> size class
    all_aircraft = set()  # every aircraft, whether or not it gave a name
    ident_messages = 0

    with open(sys.argv[1]) as f:
        for line in f:
            ts_str, hex_str = line.strip().split(",")
            frame = parse_frame(float(ts_str), hex_str)

            # Skip anything that is not a clean ADS-B message. A corrupted
            # message could decode to a plausible-looking but wrong callsign,
            # which is worse than no callsign at all.
            if frame is None or frame.df != 17 or not frame.crc_ok:
                continue

            all_aircraft.add(frame.icao)

            # Identification messages only. Everything else has no name in it.
            if not 1 <= frame.tc <= 4:
                continue

            callsign, category = decode_identification(frame.raw)
            if callsign is None:
                continue

            ident_messages += 1
            counts = seen[frame.icao]
            counts[callsign] = counts.get(callsign, 0) + 1
            categories[frame.icao] = category

    # -----------------------------------------------------------------------
    # Print the listing.
    # -----------------------------------------------------------------------
    print()
    print("=" * 70)
    print("  callsigns heard")
    print("=" * 70)
    print()
    print(f"  {'ICAO':<8} {'callsign':<10} {'heard':>5}  category")
    print(f"  {'-'*8} {'-'*10} {'-'*5}  {'-'*30}")

    # Sorted by callsign so the output is stable between runs and easy to
    # scan. Sorting by ICAO would be equally valid, just less readable.
    rows = []
    for icao, counts in seen.items():
        # If an aircraft reported more than one distinct callsign, show them
        # all rather than picking a winner. We want to notice this, not hide
        # it.
        for name, n in counts.items():
            rows.append((name, icao, n, categories.get(icao, "")))

    for name, icao, n, category in sorted(rows):
        print(f"  {icao:06X}   {name:<10} {n:>5}  {category}")

    # -----------------------------------------------------------------------
    # Summary.
    # -----------------------------------------------------------------------
    named = set(seen.keys())
    unnamed = all_aircraft - named
    conflicted = [icao for icao, counts in seen.items() if len(counts) > 1]

    print()
    print("=" * 70)
    print(f"  identification messages decoded   {ident_messages:>6,}")
    print(f"  aircraft heard in total           {len(all_aircraft):>6,}")
    print(f"  aircraft that gave a callsign     {len(named):>6,}")
    print(f"  aircraft that never did           {len(unnamed):>6,}")
    print(f"  aircraft with conflicting names   {len(conflicted):>6,}")
    print("=" * 70)
    print()

    return 0


if __name__ == "__main__":
    sys.exit(main())


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It reads every message in the file, ignores everything that is not an
# aircraft announcing its name, decodes the name, and prints a list.
#
# HOW TO RUN IT
#
#     $ python scripts/callsigns.py data/sample.txt
#
# WHAT YOU SHOULD SEE
#
# A few hundred rows of real flight numbers -- BAW, DLH, RYR, EZY and so on,
# which are British Airways, Lufthansa, Ryanair and easyJet -- followed by a
# summary.
#
# WHAT THE SUMMARY MEANS
#
#   aircraft that gave a callsign / never did
#     Not every plane announces itself during any given five minutes. The
#     ones that did not are not errors, they are just planes we caught
#     mid-silence. They will still show on the radar with a position and a
#     speed, just no name. Real flight trackers show exactly this.
#
#   aircraft with conflicting names
#     Should be zero or very near it. An aircraft reporting two different
#     names is a red flag: either a corrupted message slipped past the
#     checksum, or our decoder is wrong. Worth investigating if it is not
#     tiny.
# ===========================================================================
