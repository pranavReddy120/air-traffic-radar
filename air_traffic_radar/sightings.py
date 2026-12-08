"""
sightings.py -- one line per aircraft that passed by, kept forever.

The aircraft table forgets a plane 60 seconds after it goes quiet, which is
right for a scope and useless for the question "what actually flies over
here?". This file remembers. Each VISIT -- first message to last -- becomes
one row in a daily CSV:

    data/sightings/2026-10-14.csv

    first_seen, last_seen, minutes, icao, callsign, operator_icao, operator,
    registration, type_code, model, max_alt_ft, closest_nm, picture

`picture` is the artwork file the radar would draw, blank when it fell back
to the schematic -- so the log answers "which airline should get a picture
next" by itself. scripts/sightings.py summarises the files.

WHY ON AGE-OUT, NOT ON FIRST SIGHT
----------------------------------
At first sight there is often no callsign yet and certainly no closest
approach. At age-out everything that will ever be known about the visit is
known. The cost: aircraft still on the scope when the service stops are not
written, which close() fixes for a clean shutdown.

WHY ITS OWN RUNNING STATS
-------------------------
The decoder keeps only the latest altitude and position. Highest altitude
and closest approach over a visit are sink-side questions, so they are
tracked here, sampled once a second, rather than added to the decoder.

Size: a busy day near Pearson is about a thousand visits, ~150 kB. A year
fits on the SD card many times over.
"""

import csv
import os
import time

from .geo import haversine_nm

COLUMNS = ["first_seen", "last_seen", "minutes", "icao", "callsign",
           "operator_icao", "operator", "registration", "type_code", "model",
           "max_alt_ft", "closest_nm", "picture"]


class SightingLog:
    def __init__(self, directory, enrich):
        """
        directory   where the daily CSVs go; created if missing.
        enrich      an Enricher: supplies operator, type and picture, and the
                    receiver position closest approach is measured from.
        """
        self.directory = directory
        self.enrich = enrich
        self._visits = {}   # icao -> {"max_alt": int|None, "closest": float|None}
        self.written = 0
        os.makedirs(directory, exist_ok=True)

    def observe(self, table):
        """Fold the table's current state into each visit's running stats."""
        for a in table:
            v = self._visits.setdefault(a.icao, {"max_alt": None, "closest": None})
            if a.altitude_ft is not None and (v["max_alt"] is None or a.altitude_ft > v["max_alt"]):
                v["max_alt"] = a.altitude_ft
            if a.lat is not None:
                d = haversine_nm(self.enrich.lat, self.enrich.lon, a.lat, a.lon)
                if v["closest"] is None or d < v["closest"]:
                    v["closest"] = d

    def drop(self, aircraft):
        """Write the visit. Pass as AircraftTable.prune(on_drop=...)."""
        v = self._visits.pop(aircraft.icao, {"max_alt": None, "closest": None})
        e = self.enrich({"icao": aircraft.icao_hex, "callsign": aircraft.callsign,
                         "lat": None, "lon": None})
        row = {
            "first_seen": _stamp(aircraft.first_seen),
            "last_seen": _stamp(aircraft.last_seen),
            "minutes": round((aircraft.last_seen - aircraft.first_seen) / 60, 1),
            "icao": aircraft.icao_hex,
            "callsign": aircraft.callsign or "",
            "operator_icao": e["operator_icao"] or "",
            "operator": e["operator"] or "",
            "registration": e["registration"] or "",
            "type_code": e["type_code"] or "",
            "model": e["model"] or "",
            "max_alt_ft": v["max_alt"] if v["max_alt"] is not None else "",
            "closest_nm": round(v["closest"], 1) if v["closest"] is not None else "",
            "picture": e.get("art_file") or "",
        }
        path = os.path.join(self.directory,
                            time.strftime("%Y-%m-%d.csv", time.localtime(aircraft.last_seen)))
        new = not os.path.exists(path)
        # Opened per row rather than held open: a handful of writes a minute,
        # and a Pi that loses power mid-day keeps every line already written.
        with open(path, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS)
            if new:
                w.writeheader()
            w.writerow(row)
        self.written += 1

    def close(self, table):
        """Write everything still on the scope. For a clean shutdown."""
        for a in list(table):
            self.drop(a)


def _stamp(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
