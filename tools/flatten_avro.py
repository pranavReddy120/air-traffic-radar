"""
flatten_avro.py -- one-time converter. Run once, then forget it exists.

The OpenSky sample ships as Avro, a compact binary container format.
Nothing else in this project should ever have to know that. This script
pulls out the only two fields we care about and writes plain text:

    <unix timestamp>,<message as hex>

Usage:
    python tools/flatten_avro.py <input.avro> <output.txt>

The output is a dictionary that tells us {msg hex len: how many messages}
"""

import sys
import fastavro
import os


def main():
    if len(sys.argv) != 3:
        print("usage: flatten_avro.py <input.avro> <output.txt>")
        return 1

    in_path = sys.argv[1]
    out_path = sys.argv[2]

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)

    count = 0
    lengths = {}   # hex-string length -> how many times we saw it

    with open(in_path, "rb") as f_in, open(out_path, "w") as f_out:
        for record in fastavro.reader(f_in):
            ts = record["timeAtServer"]    # unix seconds, float
            raw = record["rawMessage"]     # hex string, no "0x" prefix

            f_out.write(f"{ts:.6f},{raw}\n")

            count += 1
            n = len(raw)
            lengths[n] = lengths.get(n, 0) + 1

    print(f"wrote {count} records to {out_path}")
    print(f"Received {count} messages, each with length the same length")
    print(f"message lengths in hex chars: {lengths}")
    return 0


if __name__ == "__main__":
    sys.exit(main())