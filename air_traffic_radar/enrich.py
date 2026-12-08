"""
enrich.py -- everything a display wants that the radio never said.

WHY THIS IS NOT IN THE DECODER
------------------------------
An aircraft broadcasts its ICAO address and its callsign. It never
broadcasts what it is. There is no "Boeing 737" field in the protocol, no
registration, no operator. Those three come from lookup tables that have
nothing to do with radio, and one of them is 150 MB.

That is exactly the wrong thing to put behind snapshot(). The decoder has
to run on a Pi Zero, so it holds decoded state and nothing else, and
tests/test_snapshot_boundary.py enforces that by running the renderer in a
process where the decoder cannot even be imported.

So the joins happen HERE, on the sink side, after the boundary. The server
calls this on its way out to the browser. The hardware renderer will call
the same function, or a cut-down version of it that reads a smaller table
off an SD card.

WHAT GETS ADDED, AND FROM WHERE
-------------------------------
    registration    registry.py   ICAO address -> tail number
    type_code       registry.py   ICAO address -> B738, A320, DH8D
    model           registry.py   ICAO address -> the long description
    operator        airlines.py   callsign prefix -> "British Airways"
    operator_icao   airlines.py   callsign prefix -> "BAW"
    artwork         art/assets.py (type, operator) -> a photograph, or not
    bearing         geo.py        where to look from the receiver
    distance_nm     geo.py        how far away

The last two are geometry rather than lookup, and they are computed in
Python on purpose. The plan calls for the lat/lon-to-scope maths to live in
one place so the browser and the microcontroller cannot drift apart, and
this is that place: the browser receives a bearing and a distance and only
has to scale them to its own pixels.

DEGRADING RATHER THAN FAILING
-----------------------------
Every lookup here is allowed to come up empty, and on real data they
regularly do. The registry lags new airframes, the name table is short and
handwritten on purpose, and the artwork catalogue covers three airlines.
Nothing raises. A field that could not be answered is None and the display
shows a blank, which is the honest thing to put on screen.
"""

import sqlite3

from .airlines import airline_from_callsign, designator_from_callsign
from .geo import bearing_deg, haversine_nm


# ---------------------------------------------------------------------------
# REGIONALS FOR HIRE -- whose paint is a Republic or SkyWest jet wearing?
#
# These two fly for United, Delta and American at once, under their own
# callsign, so the callsign cannot say which paint the aircraft has. Each
# airframe is painted for one partner for good, and when that partner owns
# the airframe the registry says so. Measured over the first four days: 26
# of 166 visits resolved this way. The rest stay on the schematic rather
# than guess.
HIRED_REGIONALS = {"RPA", "SKW"}
OWNER_TO_PAINT = {
    "UNITED AIRLINES INC": "UAL",
    "DELTA AIR LINES INC": "DAL",
    "AMERICAN AIRLINES INC": "AAL",
}


# DEMO REPAINT -- proving the model-recognition path with real graphics
# ---------------------------------------------------------------------------
#
# The catalogue only has real photographs for Air Canada, United and WestJet
# (see art/assets.json), and the OpenSky sample is European traffic from
# 2015. On an unmodified clone almost nothing in the replay is operated by
# one of those three airlines, so the overhead panel falls through to the
# painted schematic silhouette every time, and the photograph route in
# assets.py basically never fires.
#
# This table repaints a small, curated set of REAL aircraft from the sample
# as Air Canada flights, by rewriting the airline prefix on their callsign.
# Nothing else about them changes -- position, altitude, speed and the
# registry type code are exactly what was actually decoded and looked up.
# The only thing that changes is "who is flying it", which is precisely the
# one fact ADS-B never broadcasts in the first place (see the module
# docstring in airlines.py) -- a callsign's airline prefix is the display's
# only source for that, live traffic included, so repainting it here is the
# same kind of join every other field on this page already goes through.
#
# Each entry was picked from a real registry lookup against
# air_traffic_radar/data/sample.txt: an ICAO address whose actual type code already
# falls in a family Air Canada has art for (art/assets.json). The set
# deliberately covers two different registry type codes per family --
# a 737-300 and a 737-800, a 777-200 and a 777-300ER, an A330-200 and an
# A330-300 -- plus both the generic and the airline-specific Air Canada
# A320-family picture, so the demo shows assets.py's family grouping
# actually doing the work described in "Remember that all plane submodels
# are mapped to the primary associated model", rather than one lucky exact
# match. Regenerate this table with tools/pick_demo_repaint.py if the
# sample or the catalogue ever changes.
DEMO_REPAINT = {
    "392AF8": "ACA",  # A320   was AFR1068  (Air France)
    "4010EC": "ACA",  # A319   was EZY65JU  (easyJet)       -> same picture as the A320 above
    "400B00": "ACA",  # A321   was BAW553   (British Airways) -> Air Canada's own A321 picture
    "4CA704": "ACA",  # B738   was RYR13PZ  (Ryanair)
    "0200A1": "ACA",  # B733   was RAM353   (Royal Air Maroc) -> same picture as the B738 above
    "8963CC": "ACA",  # B77W   was ETD19    (Etihad)
    "4007EE": "ACA",  # B772   was BAW118   (British Airways) -> same picture as the B77W above
    "4063E6": "ACA",  # A333   was VIR111   (Virgin Atlantic)
    "C078C2": "ACA",  # A332   was TSC823   (Air Transat)     -> same picture as the A333 above
    "406890": "ACA",  # B788   was BAW276   (British Airways)
}


class Enricher:
    """
    The lookup tables, loaded once and held.

    The registry is optional. Held as a dict it is 615,898 rows and ~260 MB
    resident, which is fine on a laptop and is not fine on the Pi. So
    open_registry() prefers the on-disk SQLite index when it has been built
    (tools/build_registry_db.py), which answers the same lookups in a couple
    of MB, and only falls back to the dict without one. A server started
    with registry=False still works -- it just shows no registrations or
    models.

    `registry` may also be an already-open registry object (anything with
    .lookup(icao)), which is how the tests hand in a tiny one.
    """

    def __init__(self, receiver_lat, receiver_lon, registry=True, artwork=True,
                 demo_repaint=True):
        self.lat = receiver_lat
        self.lon = receiver_lon
        self.demo_repaint = demo_repaint

        self.registry = None
        if registry is True:
            try:
                from .registry import open_registry
                self.registry = open_registry()
            except (OSError, ImportError, sqlite3.Error) as exc:
                # Missing database file is normal on a fresh clone -- it is
                # gitignored and fetched by tools/fetch_aircraft_db.sh. Say
                # so once, carry on without it.
                print(f"  registry unavailable ({exc}); "
                      f"registrations and models will be blank")
        elif registry is not False and registry is not None:
            # Not `elif registry:` -- registries define __len__, so an empty
            # one is falsy and would be silently dropped.
            self.registry = registry

        self.catalogue = None
        if artwork:
            try:
                from .art.assets import catalogue
                self.catalogue = catalogue()
            except (OSError, ValueError, ImportError) as exc:
                print(f"  artwork catalogue unavailable ({exc})")

    def __call__(self, record: dict) -> dict:
        """
        Take one plain snapshot record and return a copy with the joins done.

        A COPY, not a mutation. The record came from snapshot(), which is
        supposed to hand out data nobody upstream still holds a reference to.
        Editing it in place would work today and would quietly couple the two
        sides the moment anything caches a snapshot.
        """
        out = dict(record)

        # -- who is flying it -------------------------------------------------
        callsign = record.get("callsign")
        if self.demo_repaint and callsign and len(callsign) >= 4:
            repaint = DEMO_REPAINT.get(record["icao"])
            if repaint:
                callsign = repaint + callsign[3:]
                out["callsign"] = callsign
        out["operator"] = airline_from_callsign(callsign)
        out["operator_icao"] = designator_from_callsign(callsign)

        # -- what it is -------------------------------------------------------
        out["registration"] = None
        out["type_code"] = None
        out["model"] = None
        owner = None
        if self.registry is not None:
            aircraft = self.registry.lookup(int(record["icao"], 16))
            if aircraft is not None:
                out["registration"] = aircraft.registration or None
                out["type_code"] = aircraft.type_code or None
                out["model"] = aircraft.label()
                owner = aircraft.owner

        # -- what to draw -----------------------------------------------------
        #
        # Keyed on the TYPE and the OPERATOR, never on the callsign. That was
        # checked against live data rather than assumed: one airframe flew
        # eight different flight numbers in six days, and one flight number
        # was operated by two different aircraft types seven years apart.
        #
        # art_family and art_file are there to be checked by eye: the page
        # prints them under the picture, so "BCS3 -> Airbus A220 ->
        # AirCanada/AC_A220.png" can be compared with what is actually flying.
        out["art"] = None
        out["art_level"] = "none"
        out["art_family"] = None
        out["art_file"] = None
        if self.catalogue is not None:
            paint = out["operator_icao"]
            if paint in HIRED_REGIONALS:
                paint = OWNER_TO_PAINT.get((owner or "").upper().strip())
            match = self.catalogue.resolve(out["type_code"], paint)
            out["art_level"] = match.level
            if match.family:
                out["art_family"] = self.catalogue.families[match.family]["name"]
            if match.asset_id and match.path:
                out["art"] = match.asset_id
                out["art_file"] = self.catalogue.assets[match.asset_id]["file"]

        # -- where to look ----------------------------------------------------
        out["bearing_deg"] = None
        out["distance_nm"] = None
        if record.get("lat") is not None:
            out["bearing_deg"] = round(
                bearing_deg(self.lat, self.lon, record["lat"], record["lon"]), 1)
            out["distance_nm"] = round(
                haversine_nm(self.lat, self.lon, record["lat"], record["lon"]), 1)

        return out

    def all(self, snapshot):
        return [self(r) for r in snapshot]


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# The radio tells you an aircraft's serial number and its flight number. It
# never tells you that the aircraft is a Boeing 737 painted for easyJet.
# This file looks that up, from tables that live on disk and have nothing to
# do with radio.
#
# It sits deliberately on the far side of snapshot(), because the biggest of
# those tables is 150 MB and the decoder has to fit on a Pi Zero.
#
# HOW IT FITS IN
#
#   aircraft.py   the decoded picture of the sky
#   snapshot()    the boundary: plain data, nothing else crosses
#   enrich.py     THIS FILE: join the lookups on, sink side
#   server.py     hand it to a browser as JSON
# ===========================================================================
