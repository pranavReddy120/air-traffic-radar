"""
inspect_avro.py -- what the flattener threw away, and why it matters.

    python tools/inspect_avro.py ../osky-sample/avro/raw20150421_sample.avro

WHY THIS EXISTS
---------------
tools/flatten_avro.py reduces each record to `timestamp,hex` and drops
everything else, which is the right call: nothing downstream should have to
know Avro exists. But one of the dropped fields turned out to explain the
single most quoted number in this project, and getting that wrong in public
would have been embarrassing.

THE NUMBER, AND WHAT IT ACTUALLY MEANS
--------------------------------------
38% of the DF17 messages in the sample pass their parity check. That was
read, reasonably, as radio conditions: busy European airspace, aircraft
transmitting over each other, two in three messages arriving damaged. The
figure was even cross-validated against pyModeS, which agreed on every
message -- so it was certainly TRUE that they failed.

It is not corruption. Every one of the 175,016 failures has its 24-bit
parity field set to all zeros, and which messages those are is decided
entirely by the `sensorType` field this tool prints. SBS-3 receivers verify
the checksum in hardware and blank it before forwarding. Radarcape and
dump1090 receivers pass the frame through intact.

Two populations of receiver, one file, no overlap whatsoever.

The consequence runs the other way from what you would expect. Those 175,016
messages are not damaged -- their bodies are fine, and the decoder was
throwing them away for failing a check that had been removed rather than
failed. Recovering them is worth roughly a third more traffic, and needs a
different technique from error correction: see accept_stripped in
air_traffic_radar/aircraft.py.
"""

import argparse
import collections
import sys

try:
    import fastavro
except ImportError:
    print("needs fastavro:  pip install fastavro")
    sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("avro")
    args = ap.parse_args()

    by_type = collections.defaultdict(collections.Counter)
    receivers = collections.defaultdict(set)
    positions = {}
    total = 0

    with open(args.avro, "rb") as f:
        reader = fastavro.reader(f)
        schema_fields = [x["name"] for x in reader.writer_schema["fields"]]

        for record in reader:
            raw = record["rawMessage"]
            total += 1
            if len(raw) != 28 or int(raw[0:2], 16) >> 3 != 17:
                continue

            sensor = record["sensorType"]
            stripped = raw[-6:] == "000000"
            by_type[sensor]["stripped" if stripped else "intact"] += 1
            receivers[sensor].add(record["sensorSerialNumber"])
            if record.get("sensorLatitude") is not None:
                positions[record["sensorSerialNumber"]] = (
                    sensor, record["sensorLatitude"], record["sensorLongitude"])

    print()
    print("=" * 74)
    print("  what the Avro carries that sample.txt does not")
    print("=" * 74)
    print()
    print("  fields in the record:")
    print("   ", ", ".join(schema_fields))
    print()
    print(f"  records: {total:,}")
    print()
    print("  DF17 messages by receiver model")
    print()
    print(f"  {'sensorType':<14} {'parity intact':>15} {'parity zeroed':>15} "
          f"{'receivers':>10}")
    print("  " + "-" * 58)

    intact_total = stripped_total = 0
    for sensor, counts in sorted(by_type.items(),
                                 key=lambda kv: -sum(kv[1].values())):
        intact_total += counts["intact"]
        stripped_total += counts["stripped"]
        print(f"  {sensor:<14} {counts['intact']:>15,} {counts['stripped']:>15,} "
              f"{len(receivers[sensor]):>10}")

    print("  " + "-" * 58)
    everything = intact_total + stripped_total
    print(f"  {'':<14} {intact_total:>15,} {stripped_total:>15,}")
    print()
    print(f"  so-called parity pass rate: {100 * intact_total / everything:.1f}%")
    print()

    mixed = [s for s, c in by_type.items() if c["intact"] and c["stripped"]]
    if mixed:
        print(f"  ** {len(mixed)} receiver model(s) produce both, so the split is not "
              f"purely hardware: {mixed}")
    else:
        print("  The split is perfect. Every receiver of a given model does the")
        print("  same thing to every message, and no message contradicts its")
        print("  model. Radio conditions do not produce that. Firmware does.")
    print()

    if positions:
        print("  where the receivers are")
        for serial, (sensor, lat, lon) in sorted(positions.items(),
                                                 key=lambda kv: kv[1][0])[:20]:
            print(f"    {sensor:<12} {serial:>10}   {lat:>9.4f}, {lon:>9.4f}")
        if len(positions) > 20:
            print(f"    ... and {len(positions) - 20} more")
        print()

    return 0


if __name__ == "__main__":
    sys.exit(main())
