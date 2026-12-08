"""
compare_pymodes.py -- check every decoded field against a reference decoder.

WHY THIS MATTERS MORE THAN IT LOOKS
-----------------------------------
Anyone can write code that produces plausible-looking numbers. The hard part
is proving the numbers are right. Tests catch the cases you thought of; they
cannot catch the cases you did not.

So we run a mature, widely used ADS-B decoder (pyModeS) over the exact same
messages and diff the answers, field by field. Every disagreement is either
a bug here, or something we can explain. Nothing else in phase 1 comes close
to this for confidence per line of code.

It is also the number that makes the finished repository credible. There are
hundreds of half-finished ADS-B projects on GitHub and almost none of them
can tell you whether they work.

WHAT IS COMPARED
----------------
    parity        every DF17 frame
    callsign      TC 1-4
    altitude      TC 9-18 barometric, TC 20-22 GNSS
    velocity      TC 19: speed, track, vertical rate, and which kind
    NL(lat)       swept across every latitude, not sampled
    position      global, from every even/odd pair the file contains
    position      local, against a reference

Usage:
    python tools/compare_pymodes.py data/sample.txt
    python tools/compare_pymodes.py data/sample.txt --show 20

A NOTE ON WHAT "AGREEMENT" MEANS
--------------------------------
Not all of these are exact-equality comparisons, and pretending they are
would be dishonest.

Position is floating point trigonometry run in a different order, so it is
compared in METRES on the ground with a stated tolerance, which is the unit
anyone actually cares about. Speed comes back from pyModeS already rounded
to a whole knot, so it is compared to within one. Callsign, altitude,
vertical rate and NL are integers or strings and are compared exactly, with
no tolerance at all.

The tolerances are printed in the report so nobody has to take this
docstring's word for it.
"""

import argparse
import os
import sys
from collections import defaultdict

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import pyModeS as pms

from air_traffic_radar import cpr
from air_traffic_radar.decode import decode_identification, decode_position, decode_velocity
from air_traffic_radar.geo import haversine_nm
from air_traffic_radar.source import Deduplicator, replay

# Tolerances, stated once, printed in the report.
POSITION_TOLERANCE_M = 1.0     # both decode the same 17-bit fractions; any
                               # difference is float ordering, not method
SPEED_TOLERANCE_KT = 1.0       # pyModeS rounds speed to a whole knot
ANGLE_TOLERANCE_DEG = 0.01
PAIR_WINDOW = 10.0


class Field:
    """One field's running tally, plus the first few disagreements."""

    def __init__(self, name, tolerance=""):
        self.name = name
        self.tolerance = tolerance
        self.checked = 0
        self.agree = 0
        self.ours_only = 0      # we produced an answer, pyModeS did not
        self.theirs_only = 0
        self.examples = []

    def compare(self, ours, theirs, close=None, context=""):
        if ours is None and theirs is None:
            return
        if ours is not None and theirs is None:
            self.ours_only += 1
            return
        if ours is None and theirs is not None:
            self.theirs_only += 1
            return

        self.checked += 1
        same = close(ours, theirs) if close else (ours == theirs)
        if same:
            self.agree += 1
        elif len(self.examples) < 40:
            self.examples.append((context, ours, theirs))

    @property
    def rate(self):
        return 100.0 * self.agree / self.checked if self.checked else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sample")
    ap.add_argument("--show", type=int, default=5,
                    help="how many disagreements to print per field")
    args = ap.parse_args()

    parity = Field("parity", "exact")
    callsign = Field("callsign", "exact")
    altitude = Field("altitude (ft)", "exact")
    speed = Field("ground speed (kt)", f"+/- {SPEED_TOLERANCE_KT:g}")
    track = Field("track (deg)", f"+/- {ANGLE_TOLERANCE_DEG:g}")
    vrate = Field("vertical rate (ft/min)", "exact")
    vkind = Field("velocity kind", "exact")
    pos_global = Field("position, global", f"+/- {POSITION_TOLERANCE_M:g} m")
    pos_local = Field("position, local", f"+/- {POSITION_TOLERANCE_M:g} m")

    def metres_close(a, b):
        return haversine_nm(a[0], a[1], b[0], b[1]) * 1852.0 <= POSITION_TOLERANCE_M

    # Per-aircraft staging so position can be compared on real pairs from the
    # file rather than on invented ones.
    last = defaultdict(dict)   # icao -> {"even": (hex, ts), "odd": (hex, ts)}
    ref = {}                   # icao -> last agreed position, for local decode

    frames = 0
    for frame in replay(args.sample, deduper=Deduplicator()):
        if frame.df != 17:
            continue
        frames += 1

        hex_str = frame.raw.hex()

        # ---- parity, on every frame including the broken ones -------------
        parity.compare(frame.crc_ok, pms.crc(hex_str) == 0,
                       context=hex_str)

        if not frame.crc_ok or frame.icao is None or frame.tc is None:
            continue

        tc = frame.tc
        icao = frame.icao

        # ---- callsign -----------------------------------------------------
        if 1 <= tc <= 4:
            ours, _ = decode_identification(frame.raw)
            theirs = pms.adsb.callsign(hex_str)
            # pyModeS pads to 8 with underscores and leaves trailing spaces.
            if theirs is not None:
                theirs = theirs.replace("_", "").strip()
            callsign.compare(ours, theirs, context=hex_str)

        # ---- altitude, and position ---------------------------------------
        elif (9 <= tc <= 18) or (20 <= tc <= 22):
            message = decode_position(frame.raw)
            altitude.compare(message.altitude_ft, pms.adsb.altitude(hex_str),
                             context=hex_str)

            slot = "odd" if message.odd else "even"
            last[icao][slot] = (hex_str, frame.ts, message)

            # -- global: needs a fresh pair of opposite parity --------------
            other = last[icao].get("even" if message.odd else "odd")
            if other is not None and abs(other[1] - frame.ts) <= PAIR_WINDOW:
                if message.odd:
                    even_hex, even_ts, even_msg = other
                    odd_hex, odd_ts, odd_msg = last[icao]["odd"]
                else:
                    even_hex, even_ts, even_msg = last[icao]["even"]
                    odd_hex, odd_ts, odd_msg = other

                ours = cpr.decode_global(
                    even_msg.lat_cpr, even_msg.lon_cpr,
                    odd_msg.lat_cpr, odd_msg.lon_cpr,
                    odd_is_newer=odd_ts >= even_ts,
                )
                # pyModeS decides which message is newer from t0 and t1, so
                # handing it the real timestamps makes both implementations
                # report the position of the same message. Comparing an even
                # fix against an odd fix would look like a disagreement and
                # would be our mistake, not theirs.
                theirs = pms.adsb.position(even_hex, odd_hex, even_ts, odd_ts)
                pos_global.compare(ours, theirs, close=metres_close,
                                   context=f"{even_hex} / {odd_hex}")
                if ours is not None:
                    ref[icao] = ours

            # -- local: needs a reference we already trust -----------------
            if icao in ref:
                r_lat, r_lon = ref[icao]
                ours = cpr.decode_local(
                    message.lat_cpr, message.lon_cpr, message.odd, r_lat, r_lon
                )
                theirs = pms.adsb.position_with_ref(hex_str, r_lat, r_lon)
                pos_local.compare(ours, theirs, close=metres_close,
                                  context=f"{hex_str} ref {r_lat:.4f},{r_lon:.4f}")
                ref[icao] = ours

        # ---- velocity -----------------------------------------------------
        elif tc == 19:
            ours = decode_velocity(frame.raw)
            theirs = pms.adsb.velocity(hex_str)
            if ours is None or theirs is None:
                continue

            their_speed, their_angle, their_vr, their_kind = theirs

            if ours.subtype in (1, 2):
                speed.compare(ours.ground_speed_kt, their_speed,
                              close=lambda a, b: abs(a - b) <= SPEED_TOLERANCE_KT,
                              context=hex_str)
                track.compare(ours.track_deg, their_angle,
                              close=lambda a, b: abs(a - b) <= ANGLE_TOLERANCE_DEG,
                              context=hex_str)
                vkind.compare("GS", their_kind, context=hex_str)
            else:
                speed.compare(ours.airspeed_kt, their_speed,
                              close=lambda a, b: abs(a - b) <= SPEED_TOLERANCE_KT,
                              context=hex_str)
                track.compare(ours.heading_deg, their_angle,
                              close=lambda a, b: abs(a - b) <= ANGLE_TOLERANCE_DEG,
                              context=hex_str)
                vkind.compare(ours.airspeed_type, their_kind, context=hex_str)

            vrate.compare(ours.vertical_rate_fpm, their_vr, context=hex_str)

    # -----------------------------------------------------------------------
    # NL(lat), swept rather than sampled.
    # -----------------------------------------------------------------------
    #
    # This one is not driven by the file. NL is a step function with 58
    # boundaries and the interesting behaviour is entirely AT the boundaries,
    # so sampling wherever the sample happens to have aircraft would test
    # almost none of it. Sweeping every thousandth of a degree from pole to
    # pole tests all 58 transitions, from both sides, for the cost of a
    # second.
    nl_field = Field("NL(lat) sweep", "exact")
    lat = -89.0
    while lat <= 89.0:
        nl_field.compare(cpr.nl(lat), int(pms.cprNL(lat)),
                         context=f"lat={lat:.3f}")
        lat = round(lat + 0.001, 3)

    # -----------------------------------------------------------------------
    # REPORT
    # -----------------------------------------------------------------------
    fields = [parity, callsign, altitude, speed, track, vrate, vkind,
              pos_global, pos_local, nl_field]

    print()
    print("=" * 78)
    print("  air_traffic_radar vs pyModeS")
    print("=" * 78)
    print(f"  DF17 frames seen: {frames:,}")
    print()
    print(f"  {'field':<24} {'compared':>10} {'agree':>10} {'rate':>10}  "
          f"{'tolerance':<12}")
    print("  " + "-" * 74)

    total_checked = total_agree = 0
    for f in fields:
        total_checked += f.checked
        total_agree += f.agree
        rate = f"{f.rate:.4f}%" if f.checked else "-"
        print(f"  {f.name:<24} {f.checked:>10,} {f.agree:>10,} {rate:>10}  "
              f"{f.tolerance:<12}")

    print("  " + "-" * 74)
    overall = 100.0 * total_agree / total_checked if total_checked else float("nan")
    print(f"  {'ALL FIELDS':<24} {total_checked:>10,} {total_agree:>10,} "
          f"{overall:>9.4f}%")
    print()

    # Where only one implementation produced an answer. Not a disagreement,
    # but worth showing rather than hiding: a large count on either side
    # means one decoder is refusing something the other accepts, and the
    # reason should be understood.
    asymmetric = [f for f in fields if f.ours_only or f.theirs_only]
    if asymmetric:
        print("  one side declined to answer")
        for f in asymmetric:
            print(f"    {f.name:<24} ours only {f.ours_only:>7,}   "
                  f"theirs only {f.theirs_only:>7,}")
        print()

    bad = [f for f in fields if f.examples]
    if not bad:
        print("  no disagreements.")
        print()
        return 0

    for f in bad:
        print(f"  {f.name}: {len(f.examples)} disagreement(s) captured")
        for context, ours, theirs in f.examples[: args.show]:
            print(f"    {context}")
            print(f"      ours   {ours}")
            print(f"      theirs {theirs}")
        print()

    return 1


if __name__ == "__main__":
    sys.exit(main())
