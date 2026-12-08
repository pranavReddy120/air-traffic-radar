"""
build_registry_db.py -- turn the registry CSV into an on-disk SQLite index.

    python tools/build_registry_db.py                 data/aircraft.csv.gz -> data/aircraft.sqlite
    python tools/build_registry_db.py IN.csv.gz OUT.sqlite

WHY
---
The in-memory registry is ~260 MB resident, and the Pi 3 A+ in the window
box has ~270 MB free. This writes the same 616,000 rows into a SQLite file
whose primary key is the ICAO address, so the server can answer "who is
4008F9?" with ~3 page reads instead of holding the whole table in RAM. See
SqliteRegistry in air_traffic_radar/registry.py for the reasoning.

Run it on the Mac after tools/fetch_aircraft_db.sh. deploy/deploy_pi.sh runs
it for you when the index is missing or older than the CSV, then copies the
index (not the CSV) to the Pi. Rows stream straight from the gzip into
SQLite, so the build itself is light enough for the Pi too; it runs on the
Mac only because that is faster and already has the CSV.
"""

import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.registry import DEFAULT_DB_PATH, DEFAULT_PATH, read_rows


def build(csv_path: str = DEFAULT_PATH, db_path: str = DEFAULT_DB_PATH) -> int:
    """Build the index. Returns the number of aircraft written."""
    # Build beside the target and rename at the end. os.replace is atomic,
    # so a server that opens the index mid-build sees the old file or the
    # new one, never half of one. Same for a build that crashes.
    tmp = db_path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)

    db = sqlite3.connect(tmp)
    # `icao INTEGER PRIMARY KEY` makes the address the table's own B-tree
    # key (SQLite's rowid), so no separate index is needed and a lookup is
    # one tree walk.
    db.execute("""
        CREATE TABLE aircraft (
            icao         INTEGER PRIMARY KEY,
            registration TEXT NOT NULL,
            type_code    TEXT NOT NULL,
            description  TEXT NOT NULL,
            year         TEXT NOT NULL,
            owner        TEXT NOT NULL
        )""")

    # A single transaction: committing per row would fsync 616,000 times.
    # INSERT OR REPLACE so a duplicated address keeps the LAST row, which is
    # exactly what the dict in Registry does. The two backends must agree.
    with db:
        db.executemany(
            "INSERT OR REPLACE INTO aircraft VALUES (?, ?, ?, ?, ?, ?)",
            ((icao, a.registration, a.type_code, a.description, a.year, a.owner)
             for icao, a in read_rows(csv_path)))
    count = db.execute("SELECT COUNT(*) FROM aircraft").fetchone()[0]

    # Rows arrive in CSV order, not address order, which leaves B-tree
    # pages part-filled. VACUUM rewrites the file packed.
    db.execute("VACUUM")
    db.close()

    os.replace(tmp, db_path)
    return count


def main(argv):
    csv_path = argv[1] if len(argv) > 1 else DEFAULT_PATH
    db_path = argv[2] if len(argv) > 2 else DEFAULT_DB_PATH
    if not os.path.exists(csv_path):
        print(f"no registry CSV at {csv_path}; run tools/fetch_aircraft_db.sh")
        return 1

    t = time.perf_counter()
    count = build(csv_path, db_path)
    size = os.path.getsize(db_path) / (1 << 20)
    print(f"wrote {db_path}: {count:,} aircraft, {size:.1f} MB, "
          f"{time.perf_counter() - t:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
