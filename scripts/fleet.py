"""
fleet.py -- everything we know about every aircraft in the sample.

WHAT THIS IS
------------
The first time the three sources of information get joined together:

    the radio      ->  ICAO address, callsign, size class
    registry.py    ->  registration and aircraft model
    airlines.py    ->  the operator

Nothing here is new decoding. It is a join, and it is the shape the aircraft
table will take in the next session -- one row per plane rather than one row
per message.

Usage:
    python scripts/fleet.py data/sample.txt
"""

import os
import sys
from collections import Counter

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from air_traffic_radar.airlines import airline_from_callsign
from air_traffic_radar.decode import decode_identification
from air_traffic_radar.frame import parse_frame
from air_traffic_radar.registry import Registry


def main():
    if len(sys.argv) != 2:
        print("usage: fleet.py <sample.txt>")
        return 1

    print("loading aircraft registry...")
    registry = Registry()
    print(f"  {len(registry):,} aircraft on file")

    callsigns = {}     # icao -> callsign
    messages = Counter()  # icao -> how many clean messages we heard

    with open(sys.argv[1]) as f:
        for line in f:
            ts_str, hex_str = line.strip().split(",")
            frame = parse_frame(float(ts_str), hex_str)

            if frame is None or frame.df != 17 or not frame.crc_ok:
                continue

            messages[frame.icao] += 1

            if 1 <= frame.tc <= 4:
                name, _ = decode_identification(frame.raw)
                if name:
                    callsigns[frame.icao] = name

    # -----------------------------------------------------------------------
    # Join and print, busiest aircraft first.
    # -----------------------------------------------------------------------
    print()
    print("=" * 104)
    print(f"  {'ICAO':<7} {'callsign':<9} {'reg':<9} {'type':<6} {'aircraft':<28} {'operator':<22} {'msgs':>5}")
    print("  " + "-" * 100)

    known_type = 0
    known_airline = 0

    for icao, count in messages.most_common():
        callsign = callsigns.get(icao, "")
        aircraft = registry.lookup(icao)
        airline = airline_from_callsign(callsign) or ""

        if aircraft:
            known_type += 1
            reg = aircraft.registration
            type_code = aircraft.type_code
            label = aircraft.label()[:28]
        else:
            reg = type_code = ""
            label = ""

        if airline:
            known_airline += 1

        print(f"  {icao:06X}  {callsign:<9} {reg:<9} {type_code:<6} {label:<28} {airline[:22]:<22} {count:>5}")

    # -----------------------------------------------------------------------
    # Coverage summary. This is the number that tells you whether the radar
    # display will look complete or patchy.
    # -----------------------------------------------------------------------
    total = len(messages)
    print()
    print("=" * 104)
    print(f"  aircraft heard                {total:>6,}")
    print(f"  with a callsign               {len(callsigns):>6,}   ({100*len(callsigns)/total:.1f}%)")
    print(f"  found in the registry         {known_type:>6,}   ({100*known_type/total:.1f}%)")
    print(f"  operator identified           {known_airline:>6,}   ({100*known_airline/total:.1f}%)")
    print("=" * 104)
    print()

    return 0


if __name__ == "__main__":
    sys.exit(main())


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It answers the question "will the radar display actually be able to draw
# these planes properly, or will half of them be anonymous blips?"
#
# For every aircraft in the sample it joins what the radio said to what the
# offline databases know, and then reports what fraction came out complete.
#
# HOW TO RUN IT
#
#     $ bash tools/fetch_aircraft_db.sh      # once
#     $ python scripts/fleet.py data/sample.txt
#
# WHAT THE COVERAGE NUMBERS MEAN
#
#   with a callsign -- the aircraft announced itself during the recording.
#     Low here only because the window is five minutes. On a live feed this
#     goes close to 100%.
#
#   found in the registry -- we know the model and tail number. Anything
#     missing is usually a brand new airframe or a military aircraft that
#     is deliberately not listed.
#
#   operator identified -- the callsign matched an airline in our table.
#     Will always be well under 100%, because private and military aircraft
#     do not have airline callsigns and never will. Those get a generic
#     silhouette, which is the right answer.
#
# WHY THIS MATTERS BEFORE BUYING HARDWARE
#
# It settles what the display can promise. It is much better to find out now
# that the model is available for 95% of aircraft than to build the whole
# renderer first and then discover the data is not there.
# ===========================================================================
