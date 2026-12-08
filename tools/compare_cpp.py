"""
compare_cpp.py -- do the Python and the C++ decoder agree on every frame?

    make -C cpp
    python tools/compare_cpp.py data/sample.txt

WHAT THIS IS FOR
----------------
The C++ port exists to be fast. The reason it is trustworthy is that it was
written second, against an implementation already cross-validated field by
field against pyModeS over 670,269 comparisons. This closes the loop: if the
two agree on all 304,131 frames, the C++ inherits that validation for free.

That is the whole argument for porting rather than rewriting, and it is worth
more than the speedup, because a fast decoder that is wrong is worthless and
nothing else in a benchmark tells you which you have.

WHY THE TWO SIDES SHARE NOTHING
-------------------------------
They exchange lines of text and nothing else. No shared header, no ctypes, no
pybind11, no common constant. Both read the same bytes off disk and both write
what they made of them, and the only thing they have in common is the
specification. A check where one side can reach into the other is a check of
the plumbing.

It also means the C++ can be verified with no Python anywhere near it, which
is the situation on the microcontroller.

WHAT COUNTS AS AGREEMENT
------------------------
Integers, flags, callsigns and NL are compared exactly, with no tolerance at
all. Floating point -- speed, track, latitude, longitude -- is compared two
ways and both are reported: byte-identical after formatting, and numerically
within a stated tolerance. They are not the same claim and printing only the
friendlier one would be dishonest.
"""

import argparse
import os
import subprocess
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from air_traffic_radar import cpr
from air_traffic_radar.decode import (
    decode_identification, decode_position, decode_velocity,
)
from air_traffic_radar.frame import parse_frame

# Must match the constants at the top of cpp/src/decode_all.cpp.
REF_LAT = 51.0
REF_LON = 1.0

FLOAT_TOLERANCE = 1e-6
BINARY = os.path.join(PROJECT_ROOT, "cpp", "build", "decode_all")


def number(value):
    """One formatting rule, used on both sides. %.6f in C, .6f here."""
    return f"{value:.6f}"


def python_lines(sample_path):
    """The same canonical dump decode_all.cpp writes, from the Python."""
    index = 0
    with open(sample_path) as f:
        for raw_line in f:
            line = raw_line.rstrip("\n")
            if "," not in line:
                continue
            _, _, hex_str = line.partition(",")

            frame = parse_frame(0.0, hex_str, repair=True)
            if frame is None:
                index += 1
                continue

            out = (f"{index}|{frame.df}|{int(frame.crc_ok)}|"
                   f"{int(frame.parity_stripped)}|"
                   f"{-1 if frame.repaired is None else frame.repaired}|"
                   f"{(frame.icao or 0):06X}|"
                   f"{-1 if frame.tc is None else frame.tc}")

            if frame.df == 17 and frame.crc_ok:
                tc = frame.tc
                if 1 <= tc <= 4:
                    callsign, _ = decode_identification(frame.raw)
                    out += f"|I|{callsign}"
                elif (9 <= tc <= 18) or (20 <= tc <= 22):
                    pos = decode_position(frame.raw)
                    lat, lon = cpr.decode_local(
                        pos.lat_cpr, pos.lon_cpr, pos.odd, REF_LAT, REF_LON)
                    alt = "-" if pos.altitude_ft is None else str(pos.altitude_ft)
                    out += (f"|P|{pos.lat_cpr}|{pos.lon_cpr}|{int(pos.odd)}|"
                            f"{alt}|{number(lat)}|{number(lon)}")
                elif tc == 19:
                    vel = decode_velocity(frame.raw)
                    if vel is not None:
                        ground = vel.subtype in (1, 2)
                        speed = vel.ground_speed_kt if ground else vel.airspeed_kt
                        angle = vel.track_deg if ground else vel.heading_deg
                        out += (
                            f"|V|{vel.subtype}"
                            f"|{'-' if speed is None else number(speed)}"
                            f"|{'-' if angle is None else number(angle)}"
                            f"|{int(ground)}"
                            f"|{int(vel.airspeed_type == 'TAS')}"
                            f"|{'-' if vel.vertical_rate_fpm is None else vel.vertical_rate_fpm}"
                            f"|{'-' if vel.gnss_baro_diff_ft is None else vel.gnss_baro_diff_ft}")

            yield out
            index += 1


def python_nl():
    i = -89000
    while i <= 89000:
        lat = i / 1000.0
        yield f"{lat:.3f}|{cpr.nl(lat)}"
        i += 1


def compare(name, ours, theirs, show):
    """Diff two streams of pipe-separated records, field by field."""
    rows = exact = near = 0
    mismatches = []
    float_gap = 0.0

    for a, b in zip(ours, theirs):
        rows += 1
        if a == b:
            exact += 1
            near += 1
            continue

        fields_a = a.split("|")
        fields_b = b.split("|")
        ok = len(fields_a) == len(fields_b)
        if ok:
            for x, y in zip(fields_a, fields_b):
                if x == y:
                    continue
                try:
                    gap = abs(float(x) - float(y))
                except ValueError:
                    ok = False
                    break
                if gap > FLOAT_TOLERANCE:
                    ok = False
                    break
                float_gap = max(float_gap, gap)
        if ok:
            near += 1
        elif len(mismatches) < 40:
            mismatches.append((a, b))

    leftover_a = sum(1 for _ in ours)
    leftover_b = sum(1 for _ in theirs)

    print(f"  {name}")
    print(f"    records compared              {rows:>12,}")
    print(f"    byte-identical                {exact:>12,}   "
          f"{100 * exact / rows if rows else 0:.4f}%")
    print(f"    agreeing within {FLOAT_TOLERANCE:g}          {near:>12,}   "
          f"{100 * near / rows if rows else 0:.4f}%")
    if float_gap:
        print(f"    largest numeric difference   {float_gap:>12.3e}")
    if leftover_a or leftover_b:
        print(f"    ** LENGTH MISMATCH: python had {leftover_a} extra, "
              f"C++ had {leftover_b} extra")
    if mismatches:
        print(f"    disagreements captured       {len(mismatches):>12,}")
        for a, b in mismatches[:show]:
            print(f"      python  {a}")
            print(f"      c++     {b}")
    print()
    return rows == near and not leftover_a and not leftover_b


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sample")
    ap.add_argument("--show", type=int, default=5)
    args = ap.parse_args()

    if not os.path.exists(BINARY):
        print(f"no binary at {BINARY}")
        print("build it first:  make -C cpp")
        return 1

    print()
    print("=" * 74)
    print("  air_traffic_radar -- Python vs C++")
    print("=" * 74)
    print()

    ok = True

    frames = subprocess.run([BINARY, args.sample], capture_output=True,
                            text=True, check=True).stdout.splitlines()
    ok &= compare("every frame in the sample",
                  python_lines(args.sample), iter(frames), args.show)

    sweep = subprocess.run([BINARY, "--nl"], capture_output=True,
                           text=True, check=True).stdout.splitlines()
    ok &= compare("NL(lat), swept pole to pole",
                  python_nl(), iter(sweep), args.show)

    print("  " + ("no disagreements." if ok else "DISAGREEMENTS FOUND."))
    print()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
