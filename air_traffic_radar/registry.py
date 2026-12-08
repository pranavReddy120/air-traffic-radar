"""
registry.py -- looking up what an aircraft actually IS.

WHAT PROBLEM THIS SOLVES
------------------------
ADS-B has a hole in it. An aircraft broadcasts where it is, how fast it is
going, and what flight it is operating. It never broadcasts what KIND of
aircraft it is. There is no "Boeing 747" field anywhere in the protocol.

What it does broadcast is the ICAO address: a permanent, unique, 24-bit
serial number burned into the transponder at the factory. Every civil
aircraft on earth has one, and the assignments are public.

So the model comes from a lookup table, not from the radio. This file is
that lookup. It is how every flight tracking website in existence does it,
including the ones that look like magic.

THE DATA
--------
About 616,000 aircraft in a gzipped CSV, semicolon-separated, no header:

    4008F9;G-VROM;B744;00;;;;
    A2F948;N291AY;A332;00;AIRBUS A-330-200;2014;BANK OF UTAH TRUSTEE;
    |      |      |    |  |                |    |
    |      |      |    |  |                |    +-- registered owner
    |      |      |    |  |                +-- year built
    |      |      |    |  +-- long description
    |      |      |    +-- flags (military, interesting, etc.)
    |      |      +-- ICAO type code, 4 characters
    |      +-- registration, the tail number
    +-- ICAO address, hex

Fields are often blank. That is normal: the database is community
maintained and coverage is uneven. Code that reads it must cope with gaps
rather than assume every field is populated.

Get the file with:
    bash tools/fetch_aircraft_db.sh
"""

import gzip
import os
import sqlite3
import threading
from dataclasses import dataclass
from functools import lru_cache


DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DEFAULT_PATH = os.path.join(DATA_DIR, "aircraft.csv.gz")

# The same table as an on-disk index, built from DEFAULT_PATH by
# tools/build_registry_db.py. See SqliteRegistry below for why it exists.
DEFAULT_DB_PATH = os.path.join(DATA_DIR, "aircraft.sqlite")


@dataclass(slots=True)
class Aircraft:
    """One row of the registry. Any field may be an empty string."""
    registration: str    # tail number, e.g. "G-VROM"
    type_code: str       # ICAO type designator, e.g. "B744"
    description: str     # long name, e.g. "AIRBUS A-330-200"
    year: str            # year built
    owner: str           # registered owner

    def label(self) -> str:
        """
        The best short name we can offer, preferring the long description
        and falling back through what we have.

        This ordering matters for the radar display: it should show the most
        informative thing available rather than a blank when a field is
        missing.
        """
        if self.description:
            return self.description
        if self.type_code:
            return self.type_code
        return "unknown type"


def read_rows(path: str = DEFAULT_PATH):
    """
    Yield (icao, Aircraft) for every usable row of the gzipped CSV.

    One parser, two consumers: Registry loads these into a dict, and
    tools/build_registry_db.py writes them into SQLite. Sharing it means the
    two backends cannot disagree about what counts as a valid row.
    """
    # gzip.open with "rt" means read as TEXT rather than bytes, so we
    # get strings out and do not have to decode each line ourselves.
    # errors="replace" keeps one badly encoded row from killing the load;
    # the database has a few, and one bad byte should not cost us 616,000
    # aircraft.
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            # maxsplit is not used here because trailing empty fields
            # matter -- we want a consistent field count.
            parts = line.rstrip("\n").split(";")

            # Defensive: skip anything that is not shaped like a row.
            # The database is community maintained and occasionally has
            # a malformed line. Same principle as parse_frame: bad input
            # is normal, do not crash on it.
            if len(parts) < 7 or not parts[0]:
                continue

            # Stored as an integer, not a hex string, so it matches the
            # `icao` field on a Frame directly. Comparing integers is
            # faster than comparing strings and avoids any question of
            # upper versus lower case.
            try:
                icao = int(parts[0], 16)
            except ValueError:
                continue

            yield icao, Aircraft(
                registration=parts[1],
                type_code=parts[2],
                description=parts[4],
                year=parts[5],
                owner=parts[6],
            )


class Registry:
    """
    The whole database, held in memory as a dictionary.

    WHY A DICTIONARY AND NOT A FILE READ PER LOOKUP
    -----------------------------------------------
    616,000 rows is about 60 MB of text uncompressed. Held as a Python dict
    keyed on the integer address it is maybe 150 MB, which sounds like a lot
    until you notice the alternative: scanning a 60 MB file once per
    aircraft, hundreds of times a second, forever.

    Load once, look up in constant time. Classic space-for-time trade, same
    instinct as the CRC table in crc.py, several orders of magnitude larger.

    Measured on the Mac it is ~260 MB resident, which is the whole free RAM
    of the Pi 3 A+ in the window box. That is what SqliteRegistry is for.
    """

    def __init__(self, path: str = DEFAULT_PATH):
        self.by_icao = {}
        for icao, aircraft in read_rows(path):
            self.by_icao[icao] = aircraft

    def lookup(self, icao: int):
        """
        Find an aircraft by its ICAO address. Returns None if unknown.

        Returning None rather than raising is deliberate. An aircraft we
        have never seen before is completely normal -- new airframes enter
        service constantly and the database lags. The caller shows a blank
        and carries on.
        """
        return self.by_icao.get(icao)

    def __len__(self):
        """So `len(registry)` works, like any container."""
        return len(self.by_icao)


class SqliteRegistry:
    """
    The same lookup, answered from an index on disk instead of from RAM.

    WHY THIS EXISTS
    ---------------
    The dict above costs ~260 MB. The window box has ~270 MB free. But look
    at what the radar actually asks: "who is 4008F9?", for the twenty-odd
    aircraft in the sky, about once a second each. It needs one row out of
    616,000 at a time, so holding all of them in memory is paying for a
    library to read one page.

    WHY SQLITE AND NOT A HAND-ROLLED SORTED FILE
    --------------------------------------------
    The obvious hand-rolled version is a file sorted by ICAO address plus a
    binary search with seek(). That works, and it is ~20 disk reads per
    lookup. SQLite does the same thing better: the table is a B-tree keyed
    on the address (`icao INTEGER PRIMARY KEY` IS the B-tree key, no
    separate index), each node holds hundreds of keys, so a lookup is about
    3 page reads, and the OS page cache keeps the hot top of the tree in
    memory for free. It is also in the Python standard library, so the Pi
    needs nothing installed, and it is the most tested database engine
    there is. Writing our own would be a fine exercise and a worse result.

    WHAT IT COSTS
    -------------
    ~10 us per lookup on the Mac against ~0.1 us for the dict. At ~20
    lookups a second that is 0.02 % of one core, and a small LRU cache in
    front of it means the same aircraft asking again every second never
    reaches SQLite at all. Resident memory is SQLite's page cache, capped
    below, plus the cache: a couple of MB rather than 260.

    THREADS
    -------
    Flask serves each request on its own thread, and a sqlite3 connection
    belongs to the thread that made it unless told otherwise. One shared
    read-only connection behind a lock is simpler than one per thread and
    plenty fast for this load.
    """

    # SQLite's own page cache, in KiB when negative. 1 MB holds the upper
    # levels of the B-tree comfortably; the leaves come from the OS cache.
    CACHE_KIB = 1024

    def __init__(self, path: str = DEFAULT_DB_PATH, cache_size: int = 4096):
        if not os.path.exists(path):
            # sqlite3.connect would happily create an empty database here
            # and every lookup would quietly miss. Fail loudly instead, with
            # the same exception type a missing CSV raises.
            raise FileNotFoundError(f"no registry index at {path}")

        # mode=ro: we never write, and the OS can enforce it.
        self._db = sqlite3.connect(f"file:{path}?mode=ro", uri=True,
                                   check_same_thread=False)
        self._db.execute(f"PRAGMA cache_size = -{self.CACHE_KIB}")
        self._lock = threading.Lock()
        self._len = None

        # Wrap the query in an LRU cache per instance. Misses are cached
        # too (as None), which matters: most addresses on a live scope are
        # either well known or not in the database at all, and both answers
        # are stable for the life of the process.
        self._cached = lru_cache(maxsize=cache_size)(self._query)

    def _query(self, icao: int):
        with self._lock:
            row = self._db.execute(
                "SELECT registration, type_code, description, year, owner "
                "FROM aircraft WHERE icao = ?", (icao,)).fetchone()
        return Aircraft(*row) if row else None

    def lookup(self, icao: int):
        """Find an aircraft by its ICAO address. Returns None if unknown."""
        return self._cached(icao)

    def __len__(self):
        if self._len is None:
            with self._lock:
                self._len = self._db.execute(
                    "SELECT COUNT(*) FROM aircraft").fetchone()[0]
        return self._len

    def close(self):
        self._db.close()


def open_registry(db_path: str = DEFAULT_DB_PATH, csv_path: str = DEFAULT_PATH):
    """
    The registry to use: the on-disk index if it has been built, otherwise
    the in-memory dict.

    The index wins whenever it exists, even if the CSV looks newer, because
    the fallback is the expensive one: on the Pi, silently "upgrading" to
    the dict would eat all the free RAM. A stale index only means a few
    recently registered airframes show blank, so it gets a warning, not a
    260 MB surprise.
    """
    if os.path.exists(db_path):
        if (os.path.exists(csv_path)
                and os.path.getmtime(csv_path) > os.path.getmtime(db_path)):
            print(f"  registry index older than {os.path.basename(csv_path)}; "
                  f"rebuild with tools/build_registry_db.py")
        return SqliteRegistry(db_path)
    return Registry(csv_path)


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It is the phone book. The radio tells you a number; this tells you whose
# number it is.
#
# A plane broadcasts "I am 4008F9." That is all it ever says about its own
# identity. This file turns that into "G-VROM, a Boeing 747-400."
#
# HOW IT FITS IN
#
# It is completely separate from the decoder. Nothing in crc.py, frame.py or
# decode.py knows it exists. It is a garnish applied at display time, after
# the protocol work is finished.
#
# That separation is on purpose. The decoder is the part of the project that
# is genuinely yours; the registry is a CSV someone else maintains. Keeping
# them apart means nobody can look at the repo and wonder how much of the
# work was the lookup table.
#
# WHAT YOU SHOULD SEE
#
#     $ python -m air_traffic_radar.registry
#     loaded 615,000-ish aircraft (SqliteRegistry)
#     4008F9  ->  G-VROM   B744  (Boeing 747-400)
#
# WHAT IT DOES NOT DO
#
# It does not tell you the airline. Aircraft get sold, leased and repainted,
# and the registered owner in this database is often a bank or a leasing
# company rather than whoever's logo is on the tail. The operator on the day
# comes from the CALLSIGN instead, whose first three letters are the
# airline's designator. That is a different lookup, in airlines.py.
# ===========================================================================


if __name__ == "__main__":
    registry = open_registry()
    print(f"loaded {len(registry):,} aircraft ({type(registry).__name__})")

    for icao in (0x4008F9, 0xA2F948, 0x43C566, 0x43C076):
        ac = registry.lookup(icao)
        if ac is None:
            print(f"{icao:06X}  ->  not in database")
        else:
            print(f"{icao:06X}  ->  {ac.registration:<10} {ac.type_code:<6} {ac.label()}")
