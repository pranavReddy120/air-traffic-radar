"""
track.py -- run the whole decoder over the sample and report what it found.

This is the phase 1 deliverable. Raw hex in, a list of aircraft with real
positions on the Earth out.

    python scripts/track.py data/sample.txt
    python scripts/track.py data/sample.txt --json snapshot.json
    python scripts/track.py data/sample.txt --top 20
    python scripts/track.py data/sample.txt --speed 8
    python scripts/track.py --live skybox.local          the real sky
    python scripts/track.py --live skybox.local:30002 --every 2

--live connects to a readsb raw feed instead of reading a file, redraws the
aircraft table every few seconds, and prints the full report on Ctrl-C.

The --json flag writes a snapshot to a file, which is what the boundary
acceptance test consumes. See tests/test_snapshot_boundary.py.

A note on two different clocks. The table ages aircraft out after 60 seconds
of silence, and we want that to behave exactly as it would live. So the clock
that DECIDES AGEING is the TIMESTAMP IN THE FILE, never the wall clock, and
that is true no matter how fast the file is read. Using time.time() for it
would mean nothing ever aged out and the numbers would be a fiction.

--speed is a separate thing: the wall-clock PACE at which frames are handed
over. The default, unset, is as fast as the disk allows -- what a report
wants, since a report that sleeps for five minutes to print the same table at
the end is just slower. --speed 1 paces the replay to the recording so the
run takes as long as the recording did, and --speed 8 does it eight times
over; the final report is identical either way, because the ageing clock
above does not depend on it. It is here so `track.py --json` can snapshot a
feed that is behaving exactly as the live server's would.
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.aircraft import AircraftTable
from air_traffic_radar import source


class Extents:
    """
    The furthest corners of everything heard, over the whole run.

    Taken from the table once a second rather than from the final snapshot,
    because by the end the snapshot only holds what is still live. The
    first live capture showed why that matters: an aircraft at 34,000 ft
    flew through, aged out, and the report claimed nothing above 23,000.
    """

    def __init__(self):
        self.lat = self.lon = self.alt = None

    def take(self, table):
        for a in table:
            if a.lat is not None:
                self.lat = _widen(self.lat, a.lat)
                self.lon = _widen(self.lon, a.lon)
            if a.altitude_ft is not None:
                self.alt = _widen(self.alt, a.altitude_ft)


def _widen(span, value):
    if span is None:
        return (value, value)
    return (min(span[0], value), max(span[1], value))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sample", nargs="?", help="a flattened capture file")
    ap.add_argument("--live", metavar="HOST[:PORT]",
                    help="read a readsb raw feed instead of a file, e.g. "
                         "skybox.local (port 30002 unless given)")
    ap.add_argument("--every", type=float, default=5.0,
                    help="with --live: seconds between table redraws")
    ap.add_argument("--json", help="write the final snapshot here")
    ap.add_argument("--top", type=int, default=15, help="how many aircraft to print")
    ap.add_argument("--speed", type=float, default=None,
                    help="pace the replay to the recording: 1 is real time, "
                         "8 is eight times faster, unset is as fast as the "
                         "disk allows (the default, and what a report wants)")
    ap.add_argument("--no-stripped", action="store_true",
                    help="refuse messages whose forwarding receiver blanked "
                         "the checksum, even from a confirmed aircraft")
    ap.add_argument("--no-repair", action="store_true",
                    help="do not attempt single-bit error correction")
    ap.add_argument("--no-dedupe", action="store_true",
                    help="keep every copy of a message, including the ones "
                         "another ground station already reported")
    args = ap.parse_args()

    if bool(args.sample) == bool(args.live):
        ap.error("give either a sample file or --live HOST, not both")

    table = AircraftTable(accept_stripped=not args.no_stripped)
    extents = Extents()

    total = 0
    repaired = 0
    last_prune = 0.0
    last_draw = 0.0
    now = 0.0

    if args.live:
        # One receiver, so no cross-station copies to drop. See source.live.
        deduper = None
        host, port = source.parse_hostport(args.live)
        frames = source.live(host, port, repair=not args.no_repair)
        print(f"\n  listening to {host}:{port} ... Ctrl-C for the full report\n")
    else:
        deduper = None if args.no_dedupe else source.Deduplicator()
        frames = source.replay(args.sample, speed=args.speed, deduper=deduper,
                               repair=not args.no_repair)

    try:
        for frame in frames:
            total += 1
            repaired += frame.repaired is not None
            now = frame.ts
            table.update(frame)

            # Once a second, not once a message. Sweeping a few hundred
            # records on every one of 300,000 messages is pure waste.
            if now - last_prune >= 1.0:
                table.prune(now)
                extents.take(table)
                last_prune = now

            if args.live and now - last_draw >= args.every:
                draw_live(table, total, now, args.top)
                last_draw = now
    except KeyboardInterrupt:
        # Live mode ends here, and that is not an error: it is how a feed
        # that never runs out is asked for its report.
        print()

    extents.take(table)
    report(table, deduper, total, repaired, extents, now, args.top)

    if args.json:
        snap = table.snapshot(now)
        with open(args.json, "w") as f:
            json.dump(snap, f, indent=2)
        print(f"  snapshot of {len(snap)} aircraft written to {args.json}")
        print()

    return 0


def draw_live(table, total, now, top):
    """Clear the terminal and redraw the sky as it is right now."""
    snap = table.snapshot(now)
    positioned = [r for r in snap if r["lat"] is not None]
    print("\033[2J\033[H", end="")   # clear screen, cursor home
    print(f"  air_traffic_radar live   {time.strftime('%H:%M:%S', time.localtime(now))}   "
          f"{len(snap)} aircraft, {len(positioned)} with a position   "
          f"{total:,} frames")
    aircraft_table(positioned, top)


def aircraft_table(positioned, top):
    print("-" * 72)
    print(f"  {'ICAO':<7} {'CALLSIGN':<9} {'LATITUDE':>10} {'LONGITUDE':>11} "
          f"{'ALT':>7} {'GS':>6} {'TRK':>5}")
    print("-" * 72)

    for r in sorted(positioned, key=lambda x: -x["messages"])[:top]:
        alt = f"{r['altitude_ft']:,}" if r["altitude_ft"] is not None else "-"
        gs = f"{r['ground_speed_kt']:.0f}" if r["ground_speed_kt"] is not None else "-"
        trk = f"{r['track_deg']:.0f}" if r["track_deg"] is not None else "-"
        callsign = r["callsign"] or "-"
        print(
            f"  {r['icao']:<7} {callsign:<9} "
            f"{r['lat']:>10.4f} {r['lon']:>11.4f} "
            f"{alt:>7} {gs:>6} {trk:>5}"
        )
    print("-" * 72)
    print()


def report(table, deduper, total, repaired, extents, now, top):
    # -----------------------------------------------------------------------
    # THE REPORT
    # -----------------------------------------------------------------------
    print()
    print("=" * 72)
    print("  air_traffic_radar -- phase 1 tracking report")
    print("=" * 72)
    print()
    if deduper is not None:
        seen = deduper.passed + deduper.suppressed
        print(f"  frames read               {seen:>10,}")
        print(f"  duplicate copies dropped  {deduper.suppressed:>10,}   "
              f"({100 * deduper.suppressed / seen:.1f}% of the feed)")
        print(f"  frames decoded            {total:>10,}")
    else:
        print(f"  frames decoded            {total:>10,}   (dedupe off)")
    print()
    print(f"  aircraft still live       {len(table):>10,}")
    print(f"  aircraft aged out         {table.aged_out:>10,}")
    print()
    print("  messages that did not carry a checksum")
    print(f"    admitted, address confirmed {table.stripped_accepted:>10,}")
    print(f"    refused, address unknown    {table.stripped_refused:>10,}")
    print(f"  repaired by a single bit flip {repaired:>10,}")
    print()
    print("  position fixes")
    print(f"    from an even/odd pair   {table.global_fixes:>10,}   (acquire)")
    print(f"    from one message        {table.local_fixes:>10,}   (track)")
    print()
    print("  positions refused")
    print(f"    physically impossible   {table.rejected_implausible:>10,}")
    print(f"    beyond local range      {table.rejected_out_of_range:>10,}")
    print(f"    pair crossed a band     {table.unusable_pairs:>10,}")
    print()

    snap = table.snapshot(now)
    positioned = [r for r in snap if r["lat"] is not None]
    named = [r for r in snap if r["callsign"]]
    moving = [r for r in snap if r["ground_speed_kt"] is not None]

    if snap:
        print("  of the aircraft still live")
        print(f"    with a position         {len(positioned):>10,}   "
              f"({100 * len(positioned) / len(snap):.1f}%)")
        print(f"    with a callsign         {len(named):>10,}   "
              f"({100 * len(named) / len(snap):.1f}%)")
        print(f"    with a speed            {len(moving):>10,}   "
              f"({100 * len(moving) / len(snap):.1f}%)")
        print()

    if extents.lat is not None:
        print("  bounding box of everything heard, over the whole run")
        print(f"    latitude   {extents.lat[0]:8.3f} to {extents.lat[1]:8.3f}")
        print(f"    longitude  {extents.lon[0]:8.3f} to {extents.lon[1]:8.3f}")
        if extents.alt is not None:
            print(f"    altitude   {extents.alt[0]:8,} to {extents.alt[1]:8,} ft")
        print()

    aircraft_table(positioned, top)


if __name__ == "__main__":
    sys.exit(main())
