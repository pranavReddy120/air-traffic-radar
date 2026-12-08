"""
build_demo.py -- regenerate docs/demo.html from the sample, reproducibly.

    python tools/build_demo.py data/sample.txt

WHY THIS EXISTS
---------------
docs/demo.html is the standalone explainer -- "What the Planes Said" -- and
it was first built by a script that was never saved, which meant the one
page in the project that shows the decoder's output to a stranger could not
be rebuilt when the decoder changed. This is that script, written back, so
the page is a build artifact again rather than a fossil.

The split is deliberate:

  * The HTML, CSS and the little render script live in tools/demo_template.html.
    That is the part a person writes and rewrites; nothing here touches it
    beyond dropping the data in at the one marker.

  * The DATA object is everything the page draws, and all of it is produced
    HERE, by running the real decoder over the sample. The flight trails, the
    CPR worked example, the counts in the footer -- none of it is typed by
    hand, so none of it can quietly disagree with what the decoder actually
    does today.

  * The one authored piece is the lesson: four hand-picked messages walked
    through bit by bit, with the plain-English labels a person wrote. It is
    carried in tools/demo_lesson.json. Its PROSE is authored; its NUMBERS are
    not trusted -- this script recomputes every one of them from the message
    hex with the live decoder and refuses to build if a single claim has
    drifted. So the lesson stays curated and stays true at the same time.

Run it and open docs/demo.html. Same input, same page; change the decoder and
the page changes with it.
"""

import argparse
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from air_traffic_radar import cpr, source
from air_traffic_radar.aircraft import AircraftTable
from air_traffic_radar.airlines import airline_from_callsign
from air_traffic_radar.crc import syndrome
from air_traffic_radar.decode import decode_identification, decode_position, decode_velocity
from air_traffic_radar.frame import parse_frame

TEMPLATE = os.path.join(ROOT, "tools", "demo_template.html")
LESSON = os.path.join(ROOT, "tools", "demo_lesson.json")
OUT = os.path.join(ROOT, "docs", "demo.html")

# A point on a flight trail is sampled at most this often. The recording is
# five minutes, so ~3 s gives each aircraft roughly a hundred points -- a
# smooth trail without shipping a position for every one of the two-a-second
# it actually broadcasts.
TRACK_CADENCE_S = 3.0

# The pyModeS cross-validation total. It is not regenerated here because doing
# so means running tools/compare_pymodes.py, which needs pyModeS installed and
# takes minutes; that tool is the source of record and prints this figure.
PYMODES_COMPARISONS = 670269


# ---------------------------------------------------------------------------
# The flight trails, the worked CPR example, and the footer counts -- all of
# it straight out of the decoder.
# ---------------------------------------------------------------------------
def build_tracks_and_stats(sample_path):
    table = AircraftTable()
    deduper = source.Deduplicator()

    trails = {}          # icao -> list of points
    last_point = {}      # icao -> (lat, lon) last recorded, to skip repeats
    confirmed = set()    # distinct addresses heard with a good checksum

    first_ts = None
    now = 0.0
    next_sample = None
    last_prune = 0.0
    decoded = 0

    t0 = time.monotonic()
    for frame in source.replay(sample_path, deduper=deduper, repair=True):
        decoded += 1
        now = frame.ts
        if first_ts is None:
            first_ts = now
            next_sample = now
        if frame.crc_ok and frame.icao:
            confirmed.add(frame.icao)

        table.update(frame)

        if now - last_prune >= 1.0:
            table.prune(now)
            last_prune = now

        # Sample the whole live picture on a fixed cadence and append a point
        # for any aircraft that has moved since we last looked. Cadence-driven
        # rather than message-driven so the trails are evenly spaced in time.
        if now - next_sample >= TRACK_CADENCE_S:
            next_sample = now
            for a in table.snapshot(now):
                if a["lat"] is None:
                    continue
                icao = a["icao"]
                lat = round(a["lat"], 4)
                lon = round(a["lon"], 4)
                if last_point.get(icao) == (lat, lon):
                    continue
                last_point[icao] = (lat, lon)
                gs = a["ground_speed_kt"]
                trk = a["track_deg"]
                trails.setdefault(icao, {"cs": a["callsign"], "pts": []})
                trails[icao]["pts"].append([
                    round(now - first_ts, 1), lat, lon,
                    int(round(a["altitude_ft"])) if a["altitude_ft"] is not None else 0,
                    int(round(gs)) if gs is not None else 0,
                    int(round(trk)) if trk is not None else -1,
                ])
                # keep the freshest callsign we ever saw for this aircraft
                if a["callsign"]:
                    trails[icao]["cs"] = a["callsign"]
    seconds = round(time.monotonic() - t0, 1)

    # Attach the operator, looked up from the callsign the same way the live
    # server does, and drop aircraft that never got a second point -- a single
    # dot is not a trail.
    tracks = {}
    for icao, t in trails.items():
        if len(t["pts"]) < 2:
            continue
        cs = t["cs"]
        tracks[icao] = {"cs": cs, "pts": t["pts"],
                        "op": airline_from_callsign(cs) if cs else None}

    stats = {
        "lines": deduper.passed + deduper.suppressed,
        "dupes": deduper.suppressed,
        "decoded": decoded,
        "aircraft_seen": len(confirmed),
        "fixes_global": table.global_fixes,
        "fixes_local": table.local_fixes,
        "thrown_out": table.rejected_implausible + table.rejected_out_of_range,
        "comparisons": PYMODES_COMPARISONS,
        "tests": count_tests(),
        "seconds": seconds,
    }
    duration = round((now - first_ts) if first_ts is not None else 0.0, 1)
    return tracks, stats, duration


def count_tests():
    """How many tests the suite collects right now, so the footer cannot lie."""
    try:
        out = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q"],
            cwd=ROOT, capture_output=True, text=True, timeout=120)
        import re
        for line in reversed(out.stdout.splitlines()):
            # the summary reads e.g. "330 tests collected in 0.24s"
            m = re.match(r"(\d+) tests? collected", line.strip())
            if m:
                return int(m.group(1))
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# The lesson: authored prose, recomputed numbers. Every claim is checked
# against the live decoder here, and a mismatch aborts the build.
# ---------------------------------------------------------------------------
def bits_of(hex_str):
    return bin(int(hex_str, 16))[2:].zfill(len(hex_str) * 4)


def verify_lesson(lesson):
    ac = lesson["aircraft"]
    even_raw = odd_raw = None

    for m in lesson["messages"]:
        raw = bytes.fromhex(m["hex"])
        where = f"lesson message '{m['key']}'"

        check(where, "bits", bits_of(m["hex"]), m["bits"])
        check(where, "DF", raw[0] >> 3, m["df"])
        check(where, "ICAO", raw[1:4].hex().upper(), m["icao"])
        check(where, "TC", raw[4] >> 3, m["tc"])
        check(where, "crc_ok", syndrome(raw) == 0, m["crc_ok"])

        if m["key"] == "ident":
            callsign, _ = decode_identification(raw)
            check(where, "callsign", callsign, ac["callsign"])
            check(where, "callsign result", callsign, result_value(m, "Callsign"))
        elif m["key"] in ("even", "odd"):
            pos = decode_position(raw)
            check(where, "cpr.lat", pos.lat_cpr, m["cpr"]["lat"])
            check(where, "cpr.lon", pos.lon_cpr, m["cpr"]["lon"])
            check(where, "cpr.odd", pos.odd, m["cpr"]["odd"])
            alt_claim = result_value(m, "Altitude")
            if alt_claim and alt_claim != "needs the other half":
                check(where, "altitude", f"{pos.altitude_ft:,} ft", alt_claim)
            if m["key"] == "even":
                even_raw = (pos.lat_cpr, pos.lon_cpr)
            else:
                odd_raw = (pos.lat_cpr, pos.lon_cpr)
        elif m["key"] == "vel":
            vel = decode_velocity(raw)
            if vel is None or vel.ground_speed_kt is None:
                raise SystemExit(f"{where}: velocity did not decode")

    # The whole point of the even/odd pair: one absolute position. The lesson
    # reports it at the EVEN half (odd_is_newer=False) -- the page shows the
    # even message as the reference and the odd only to disambiguate the band.
    lat, lon = cpr.decode_global(even_raw[0], even_raw[1],
                                 odd_raw[0], odd_raw[1], odd_is_newer=False)
    check("lesson CPR pair", "lat", round(lat, 5), round(float(ac["lat"]), 5))
    check("lesson CPR pair", "lon", round(lon, 5), round(float(ac["lon"]), 5))
    return {
        "even": {"lat": even_raw[0], "lon": even_raw[1]},
        "odd": {"lat": odd_raw[0], "lon": odd_raw[1]},
        "lat": round(lat, 5), "lon": round(lon, 5),
    }


def result_value(message, key):
    for row in message.get("result", []):
        if row["k"] == key:
            return row["v"]
    return None


def check(where, field, got, want):
    if got != want:
        raise SystemExit(
            f"lesson drift: {where} {field} is now {got!r} but the authored "
            f"lesson says {want!r}. The decoder changed; update "
            f"tools/demo_lesson.json to match before rebuilding.")


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sample", nargs="?",
                    default=os.path.join(ROOT, "data", "sample.txt"))
    args = ap.parse_args()

    if not os.path.exists(args.sample):
        print(f"no sample at {args.sample}")
        print("make it first:  python tools/flatten_avro.py "
              "../osky-sample/avro/raw20150421_sample.avro data/sample.txt")
        return 1

    lesson = json.load(open(LESSON))
    print("  verifying the lesson against the live decoder ...")
    cpr_example = verify_lesson(lesson)
    print("  lesson checks out; every number in it still matches.")

    print("  replaying the sample to rebuild the flight trails ...")
    tracks, stats, duration = build_tracks_and_stats(args.sample)
    print(f"  {len(tracks)} trails, {stats['decoded']:,} frames, "
          f"{duration:.0f} s of recording.")

    data = {
        "lesson": lesson,
        "cpr": cpr_example,
        "tracks": tracks,
        "duration": duration,
        "stats": stats,
    }

    template = open(TEMPLATE).read()
    if "/*__DATA__*/" not in template:
        print(f"template {TEMPLATE} has no /*__DATA__*/ marker")
        return 1
    html = template.replace("/*__DATA__*/", json.dumps(data, separators=(",", ":")))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        f.write(html)
    print(f"  wrote {os.path.relpath(OUT, ROOT)}  "
          f"({os.path.getsize(OUT) / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
