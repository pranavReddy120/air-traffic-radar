"""
recovery.py -- what is actually wrong with the messages we throw away.

    python scripts/recovery.py data/sample.txt

62% of the DF17 messages in this recording fail their parity check. That is
175,016 messages binned, and the obvious next move is single-bit error
correction: work out which bit flipped, flip it back, keep the message.

This measures that, and measures the thing that turned out to matter more,
which is that almost none of those messages are damaged at all.

THREE NUMBERS, NOT ONE
----------------------
  what is broken       failures split by what is actually wrong with them:
                       a corrupted frame and a frame whose checksum was
                       removed before it reached us are different problems

  error correction     how many one flipped bit explains, and -- the part
                       that matters -- how often the repair is a lie. Take
                       known-good messages, damage them beyond repair, and
                       count how often a repair is claimed anyway

  corroboration        the recovery that works here: accepting an
                       unverifiable message when its address belongs to an
                       aircraft already confirmed the hard way
"""

import argparse
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.aircraft import AircraftTable
from air_traffic_radar.crc import ERROR_SIGNATURES, repair, syndrome
from air_traffic_radar.decode import decode_identification, decode_position, decode_velocity
from air_traffic_radar.source import Deduplicator, replay


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sample")
    ap.add_argument("--trials", type=int, default=20000,
                    help="synthetic corruptions per damage level")
    args = ap.parse_args()

    clean = stripped = damaged = 0
    recovered = 0
    clean_icaos = set()
    stripped_icaos = []
    donors = []
    callsigns = bad_callsigns = 0
    altitudes = []
    speeds = []

    # -----------------------------------------------------------------------
    # PASS ONE: sort the failures by what is actually wrong with them.
    # -----------------------------------------------------------------------
    with open(args.sample) as f:
        for line in f:
            _, _, hex_str = line.strip().partition(",")
            if len(hex_str) != 28:
                continue
            raw = bytes.fromhex(hex_str)
            if raw[0] >> 3 != 17:
                continue

            if syndrome(raw) == 0:
                clean += 1
                clean_icaos.add(int.from_bytes(raw[1:4], "big"))
                if len(donors) < args.trials:
                    donors.append(raw)
                continue

            if raw[11:14] == b"\x00\x00\x00":
                stripped += 1
                stripped_icaos.append(int.from_bytes(raw[1:4], "big"))

                # Is the BODY intact? A corrupted message decodes to nonsense
                # and there is no faking that: the 6-bit callsign alphabet has
                # 27 unused codes out of 64, so a random eight-character
                # callsign is over 97% likely to contain at least one.
                tc = raw[4] >> 3
                if 1 <= tc <= 4:
                    call, _ = decode_identification(raw)
                    if call:
                        callsigns += 1
                        bad_callsigns += "#" in call
                elif 9 <= tc <= 18:
                    pos = decode_position(raw)
                    if pos and pos.altitude_ft is not None:
                        altitudes.append(pos.altitude_ft)
                elif tc == 19:
                    vel = decode_velocity(raw)
                    if vel and vel.ground_speed_kt:
                        speeds.append(vel.ground_speed_kt)
            else:
                damaged += 1
                if repair(raw)[0] is not None:
                    recovered += 1

    failed = stripped + damaged

    print()
    print("=" * 74)
    print("  air_traffic_radar -- what is wrong with the messages we throw away")
    print("=" * 74)
    print()
    print(f"  DF17 messages, checksum passes   {clean:>10,}   "
          f"({100 * clean / (clean + failed):.1f}%)")
    print(f"  DF17 messages, checksum fails    {failed:>10,}")
    print()
    print("  and of those failures:")
    print(f"    parity field is all zeros      {stripped:>10,}   "
          f"({100 * stripped / failed:.2f}%)")
    print(f"    genuinely damaged              {damaged:>10,}   "
          f"({100 * damaged / failed:.2f}%)")
    print()
    print("  A zeroed parity field is not corruption. SBS-3 receivers verify")
    print("  the checksum in hardware and blank it before forwarding; the")
    print("  Radarcape and dump1090 receivers in this network do not. Run")
    print("  tools/inspect_avro.py for the receiver-by-receiver split, which")
    print("  is perfect: twelve receivers of one kind, five of the other, and")
    print("  no message on the wrong side of the line.")
    print()

    # -- is the body of a blanked message actually fine? --------------------
    print("  are those messages otherwise intact?")
    if callsigns:
        print(f"    callsigns decoded              {callsigns:>10,}")
        print(f"      containing an invalid glyph  {bad_callsigns:>10,}   "
              f"({100 * bad_callsigns / callsigns:.2f}%)")
        print("      -- random bits would put one in over 97% of them")
    if altitudes:
        altitudes.sort()
        print(f"    altitudes                      {len(altitudes):>10,}   "
              f"median {altitudes[len(altitudes) // 2]:,} ft, "
              f"range {min(altitudes):,} to {max(altitudes):,}")
    if speeds:
        speeds.sort()
        print(f"    ground speeds                  {len(speeds):>10,}   "
              f"median {speeds[len(speeds) // 2]:.0f} kt, "
              f"range {min(speeds):.0f} to {max(speeds):.0f}")
    print()

    # -----------------------------------------------------------------------
    # PASS TWO: single-bit correction, and how often it lies.
    # -----------------------------------------------------------------------
    rng = random.Random(1090)
    print("  single-bit error correction")
    print(f"    on the {damaged:,} genuinely damaged messages: "
          f"{recovered:,} repaired")
    print()
    print("    claimed repairs on messages broken on purpose")
    print(f"      {'flips':>6}  {'claimed':>9}  {'and right':>10}  {'claim rate':>11}")
    for n_flips in (1, 2, 3, 5, 8):
        claimed = correct = 0
        for raw in donors:
            broken_bytes = bytearray(raw)
            for bit in rng.sample(range(112), n_flips):
                broken_bytes[bit // 8] ^= 0x80 >> (bit % 8)
            fixed, _ = repair(bytes(broken_bytes))
            if fixed is not None:
                claimed += 1
                correct += fixed == raw
        print(f"      {n_flips:>6}  {claimed:>9,}  {correct:>10,}  "
              f"{100 * claimed / len(donors):>10.3f}%")
    print()
    print("    One flip is always caught and always right. Beyond that it")
    print("    refuses, which is the whole design: there are 2^24 syndromes")
    print("    and only 112 mean 'one bit flipped here', so badly mangled")
    print("    input lands on one about once in 150,000 messages.")
    print()
    print("    It recovers almost nothing HERE because this recording's")
    print("    failures are not corruption. Keep it for phase 4, where a real")
    print("    aerial and a real noise floor produce exactly the single-bit")
    print("    errors it is built for.")
    print()

    # -----------------------------------------------------------------------
    # PASS THREE: corroboration, which is the recovery that works.
    # -----------------------------------------------------------------------
    print("  corroborated acceptance")
    print()
    results = {}
    for accept in (False, True):
        table = AircraftTable(accept_stripped=accept)
        last_prune = now = 0.0
        for frame in replay(args.sample, deduper=Deduplicator(), repair=True):
            now = frame.ts
            table.update(frame)
            if now - last_prune >= 1.0:
                table.prune(now)
                last_prune = now
        snap = table.snapshot(now)
        results[accept] = (table, snap)

    off_table, off_snap = results[False]
    on_table, on_snap = results[True]

    def row(label, a, b, fmt="{:,}"):
        arrow = ""
        if isinstance(a, (int, float)) and a:
            arrow = f"   {100 * (b - a) / a:+.0f}%"
        print(f"    {label:<30} {fmt.format(a):>12} {fmt.format(b):>12}{arrow}")

    print(f"    {'':<30} {'refusing':>12} {'accepting':>12}")
    print("    " + "-" * 56)
    row("messages admitted", 0, on_table.stripped_accepted)
    row("aircraft with a position",
        sum(1 for r in off_snap if r["lat"] is not None),
        sum(1 for r in on_snap if r["lat"] is not None))
    row("aircraft with a callsign",
        sum(1 for r in off_snap if r["callsign"]),
        sum(1 for r in on_snap if r["callsign"]))
    row("position fixes", off_table.local_fixes + off_table.global_fixes,
        on_table.local_fixes + on_table.global_fixes)
    row("aircraft aged out", off_table.aged_out, on_table.aged_out)
    row("positions refused as impossible",
        off_table.rejected_implausible, on_table.rejected_implausible)
    print()
    print(f"    refused for an unconfirmed address "
          f"{on_table.stripped_refused:,}")
    print()
    known = sum(1 for a in stripped_icaos if a in clean_icaos)
    print(f"    Of the {len(stripped_icaos):,} blanked messages, {known:,} "
          f"({100 * known / len(stripped_icaos):.1f}%) name an aircraft")
    print(f"    independently confirmed by a message that did carry its")
    print(f"    checksum. Random 24-bit numbers would hit that set of")
    print(f"    {len(clean_icaos)} addresses {100 * len(clean_icaos) / 2**24:.4f}% "
          f"of the time.")
    print()
    print(f"  error signature table: {len(ERROR_SIGNATURES[14])} entries for long "
          f"messages, {len(ERROR_SIGNATURES[7])} for short")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
