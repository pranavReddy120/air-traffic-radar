"""
bench_python.py -- the same three stages, in Python, on the same frames.

    python scripts/bench_python.py data/sample.txt

WHY THIS EXISTS
---------------
An absolute latency invites the question "compared to what?" A ratio does not,
provided both halves are honest, and the only way to keep them honest is to
measure the same work, on the same messages, on the same machine, on the same
afternoon.

So this mirrors cpp/src/bench.cpp stage for stage. Same three workloads, same
warm-up, same best-of-N, same batch trick for the percentiles. Where the two
files differ it is because the languages differ, and those places are marked.

WHAT IS MEASURED, AND WHAT IS NOT
---------------------------------
Decode only. The frames are already bytes in a list before the clock starts:
no file reading, no hex parsing, no object creation beyond what decoding
itself does. Exactly the claim the C++ side makes.

WHAT PYTHON CANNOT BE MADE TO DO
--------------------------------
Nothing here is a fair fight and pretending otherwise would be worse than not
measuring. Every attribute lookup is a dictionary probe, every integer is a
heap object, and the loop itself is interpreted. The gap this reports is
mostly the interpreter, not the algorithm -- which is the honest finding, and
the reason the port was worth doing rather than a reason to be embarrassed by
the Python.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar import cpr
from air_traffic_radar.crc import syndrome
from air_traffic_radar.decode import (
    decode_identification, decode_position, decode_velocity,
)
from air_traffic_radar.frame import parse_frame

REF_LAT = 51.0
REF_LON = 1.0


def load(path):
    frames = []
    with open(path) as f:
        for line in f:
            _, _, hex_str = line.strip().partition(",")
            if len(hex_str) not in (14, 28):
                continue
            frames.append(bytes.fromhex(hex_str))
    return frames


# ---------------------------------------------------------------------------
# The three workloads, matching cpp/src/bench.cpp exactly.
# ---------------------------------------------------------------------------

def parity_only(raw):
    return syndrome(raw)


def parse_only(raw):
    frame = parse_frame(0.0, raw.hex(), repair=False)
    return 0 if frame is None else (frame.icao or 0) + frame.df


def full_decode(raw):
    # parse_frame takes hex, so this pays a bytes.hex() the C++ does not.
    # Measured separately below and subtracted, because otherwise this
    # benchmark is partly a hex formatter benchmark and the ratio is a lie.
    frame = parse_frame(0.0, raw.hex(), repair=False)
    if frame is None:
        return 0
    acc = frame.icao or 0
    if frame.df != 17 or not frame.crc_ok:
        return acc

    tc = frame.tc
    if 1 <= tc <= 4:
        callsign, _ = decode_identification(frame.raw)
        acc += sum(map(ord, callsign or ""))
    elif (9 <= tc <= 18) or (20 <= tc <= 22):
        pos = decode_position(frame.raw)
        if pos is not None:
            lat, _ = cpr.decode_local(pos.lat_cpr, pos.lon_cpr, pos.odd,
                                      REF_LAT, REF_LON)
            acc += round(lat * 1e6) + (pos.altitude_ft or 0)
    elif tc == 19:
        vel = decode_velocity(frame.raw)
        if vel is not None:
            acc += round((vel.ground_speed_kt or vel.airspeed_kt or 0) * 1e3)
            acc += vel.vertical_rate_fpm or 0
    return acc


def clock_granularity(trials=2000):
    smallest = float("inf")
    for _ in range(trials):
        start = time.perf_counter_ns()
        stop = start
        while stop == start:
            stop = time.perf_counter_ns()
        smallest = min(smallest, stop - start)
    return float(smallest)


def measure(frames, work, repeats, granularity):
    best = float("inf")
    for _ in range(repeats):
        start = time.perf_counter_ns()
        acc = 0
        for raw in frames:
            acc += work(raw)
        stop = time.perf_counter_ns()
        best = min(best, (stop - start) / len(frames))

    batch = max(1, min(int(100 * granularity / best), len(frames) // 64))
    samples = []
    for i in range(0, len(frames) - batch + 1, batch):
        chunk = frames[i:i + batch]
        start = time.perf_counter_ns()
        acc = 0
        for raw in chunk:
            acc += work(raw)
        stop = time.perf_counter_ns()
        samples.append((stop - start) / batch)
    samples.sort()

    def at(q):
        return samples[int(q * (len(samples) - 1))]

    return best, at(0.50), at(0.90), at(0.99), at(0.999), batch


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sample")
    ap.add_argument("--repeats", type=int, default=3,
                    help="bulk sweeps; fewer than the C++ because each one "
                         "takes seconds rather than milliseconds")
    ap.add_argument("--limit", type=int, default=0,
                    help="use only the first N frames, for a quick run")
    args = ap.parse_args()

    frames = load(args.sample)
    if args.limit:
        frames = frames[:args.limit]

    granularity = clock_granularity()

    # Warm up: import-time tables, branch prediction, and whatever the
    # interpreter caches.
    for raw in frames[:20000]:
        full_decode(raw)

    print()
    print("=" * 82)
    print("  air_traffic_radar -- Python decode benchmark")
    print("=" * 82)
    print()
    print(f"  frames            {len(frames):,}")
    print(f"  best of           {args.repeats} sweeps")
    print(f"  interpreter       {sys.implementation.name} "
          f"{'.'.join(map(str, sys.version_info[:3]))}")
    print(f"  measuring         decode only: warm, no I/O, frames already bytes")
    print(f"  clock granularity {granularity:.1f} ns")
    print()
    print(f"  {'stage':<22} {'ns/frame':>9} {'frames/sec':>11} "
          f"{'p50':>8} {'p90':>8} {'p99':>8} {'p999':>8}  {'batch':>6}")
    print("  " + "-" * 80)

    results = {}
    for name, work in (("parity check only", parity_only),
                       ("parity + framing", parse_only),
                       ("full decode", full_decode)):
        best, p50, p90, p99, p999, batch = measure(
            frames, work, args.repeats, granularity)
        results[name] = best
        print(f"  {name:<22} {best:>9.1f} {1e9 / best:>11,.0f} "
              f"{p50:>8.1f} {p90:>8.1f} {p99:>8.1f} {p999:>8.1f}  {batch:>6}")

    # What the hex round trip costs, so the ratio is not partly a formatter.
    start = time.perf_counter_ns()
    for raw in frames:
        raw.hex()
    hex_ns = (time.perf_counter_ns() - start) / len(frames)

    print()
    print(f"  of which bytes.hex(), which the C++ does not pay: {hex_ns:.1f} ns/frame")
    print(f"  full decode without it:                           "
          f"{results['full decode'] - hex_ns:.1f} ns/frame")
    print()
    print("  Nothing here is a fair fight. Every attribute lookup is a")
    print("  dictionary probe, every integer is a heap object, and the loop")
    print("  itself is interpreted. Most of the gap is the interpreter rather")
    print("  than the algorithm, which is the point of having ported it.")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
