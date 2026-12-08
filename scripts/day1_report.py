"""
day1_report.py -- run the decoder over the whole sample and print a summary.

WHAT THIS IS
------------
The entry point for phase 1. It is the equivalent of main() in your order
book: it wires the pieces together and does no real work itself.

    read a line  ->  parse_frame()  ->  stats.update()
    ... 304,131 times ...
    stats.print_report()

That is the entire program.

Usage:
    python scripts/day1_report.py data/sample.txt
"""

import os
import sys
import time

# ---------------------------------------------------------------------------
# Make the project root importable.
#
# When you run `python scripts/day1_report.py`, Python adds `scripts/` to its
# search path -- not the folder you were standing in. So `import air_traffic_radar`
# fails, because air_traffic_radar lives one level up from scripts/.
#
# These two lines walk up from this file to the project root and put that on
# the search path. __file__ is this file's own path, dirname takes the folder
# containing it, and doing that twice gets us from
# `.../air_traffic_radar/scripts/day1_report.py` to `.../air_traffic_radar/`.
#
# This has to happen BEFORE the air_traffic_radar imports below, which is why it sits
# awkwardly in the middle of the import block. Normally you would never put
# code between imports; this is the standard exception.
# ---------------------------------------------------------------------------
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from air_traffic_radar.frame import parse_frame
from air_traffic_radar.stats import FrameStats


def main():
    # sys.argv is the command line, split up. argv[0] is always the script
    # name itself, so a program with one argument has len(argv) == 2.
    # Same convention as argc/argv in C++.
    if len(sys.argv) != 2:
        print("usage: day1_report.py <sample.txt>")
        return 1

    path = sys.argv[1]
    stats = FrameStats()

    # perf_counter is a monotonic high-resolution clock. Monotonic means it
    # only ever moves forward -- it cannot jump backwards if the system clock
    # gets corrected mid-run. Never time anything with wall-clock time.
    #
    # We are not benchmarking properly here, just getting a feel for the
    # scale. Real benchmarking with percentiles comes in phase 2.
    start = time.perf_counter()

    # Opening a file this way iterates it line by line, streaming, without
    # loading the whole thing into memory. Our file is only about 12 MB so it
    # would fit, but the habit matters: a live radio feed is infinite and
    # this exact loop shape works on it unchanged.
    with open(path) as f:
        for line in f:
            # Each line looks like:  1429617602.050000,8d4008f95855...
            #
            # .strip() removes the trailing newline. Without it the hex
            # string would end with "\n" and bytes.fromhex would blow up.
            #
            # .split(",") cuts it into two pieces at the comma.
            ts_str, hex_str = line.strip().split(",")

            frame = parse_frame(float(ts_str), hex_str)

            if frame is None:
                # parse_frame rejected it -- wrong length, so not a real
                # message. Count it and move on. We do NOT crash, because a
                # feed handler that dies on one bad line is useless. Bad
                # input is normal, not exceptional.
                stats.unparsed += 1
                continue

            stats.update(frame)

    elapsed = time.perf_counter() - start

    stats.print_report()

    # A rough throughput figure. Not a benchmark -- this includes file
    # reading, text parsing, object creation and counting, all mixed
    # together. Phase 2 measures the decode step alone, in isolation, and
    # reports percentiles rather than an average.
    #
    # Still worth printing, because it tells you what you are working with.
    rate = stats.total / elapsed if elapsed > 0 else 0
    print(f"  processed in {elapsed:.2f}s  ({rate:,.0f} messages/sec)")
    print()

    return 0


if __name__ == "__main__":
    sys.exit(main())


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It opens the file, hands every line to the decoder, hands every result to
# the tally sheet, and prints the tally at the end. It contains no cleverness
# whatsoever, and it should not.
#
# HOW IT FITS IN
#
# It is the top of the stack, and it is deliberately the most disposable file
# in the project. Later, replaying at realistic speed and feeding a live
# radar display will be a different top-level script with the same three
# lines in the middle. Everything below this file gets reused untouched.
#
# HOW TO RUN IT
#
#     $ python scripts/day1_report.py data/sample.txt
#
# Run it from the project root, the folder containing both `air_traffic_radar/` and
# `scripts/`. The sys.path lines near the top let it work from anywhere, but
# the data path argument above is relative, so the root is the sane place to
# stand.
#
# WHAT YOU SHOULD SEE
#
#   messages parsed         304,131
#   distinct aircraft           555
#   DF 17 dominant, around 282,000
#   a pass rate somewhere in the 90s
#   TC 19 and TC 11 dominant, TC 4 much smaller
#   a few seconds of runtime
#
# WHAT THAT MEANS
#
# Phase 1 is done. You have taken 300,000 raw radio transmissions recorded
# over England in 2015 and, with no decoding library involved, established
# what each one is, who sent it, and whether it survived the trip. 555
# aircraft, all talking at once, all correctly separated.
#
# You have not yet read a single word of what any of them SAID. That is next.
# ===========================================================================
