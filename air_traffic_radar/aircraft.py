"""
aircraft.py -- the only file in this project that remembers anything.

WHAT PROBLEM THIS SOLVES
------------------------
Everything up to here is pure. Bytes go in, an answer comes out, nothing is
kept. That is a good property and it is also why nothing so far can produce
a position: a CPR fix needs two messages, and a pure function only ever
sees one.

This file is where that changes. It holds one record per aircraft, keyed on
the 24-bit ICAO address, feeds each decoded message into the right record,
and hands out a snapshot of the sky on request.

Three jobs, in order of how easy they are to get wrong:

  1. STITCH POSITIONS TOGETHER. Hold the most recent even and odd position
     message per aircraft and combine them. Prefer the cheap single-message
     path once the aircraft is acquired, fall back to the two-message path
     when it is not.

  2. REJECT IMPOSSIBLE FIXES. A bad CPR decode does not look like an error.
     It looks like a perfectly ordinary position several hundred miles
     away. The only thing that catches it is asking whether the aircraft
     could physically have got there.

  3. FORGET. An aircraft that has stopped transmitting has flown out of
     range, and leaving it on the scope is worse than dropping it.

WHY THE KEY IS THE ICAO ADDRESS AND NOT THE CALLSIGN
----------------------------------------------------
This was checked against live data rather than assumed, and the answer is
not close. One airframe flew eight different flight numbers in six days,
and the same flight number was operated by two different aircraft types
seven years apart. Callsign to aircraft is many-to-many in both directions.

The ICAO address is assigned at the factory, stays with the airframe for
life, and is unique worldwide. It is the only stable identity in the
protocol. Everything is keyed on it, and nothing -- especially not the
aircraft model, which drives which artwork gets drawn -- is ever cached
against a callsign.
"""

import time
from dataclasses import dataclass, field

from . import cpr
from .decode import decode_identification, decode_position, decode_velocity
from .geo import haversine_nm


# ---------------------------------------------------------------------------
# THE DIALS
# ---------------------------------------------------------------------------
#
# Every one of these is a judgement call rather than something the standard
# fixes, so they live together at the top where they can be argued with,
# instead of scattered through the code as magic numbers.

TTL_SECONDS = 60.0
# How long an aircraft stays on the scope after it goes quiet. Aircraft
# transmit position about twice a second, so 60 seconds is roughly 120
# missed messages -- comfortably past "we lost one" and into "it is gone".

CPR_PAIR_WINDOW = 10.0
# How far apart an even and an odd message may be and still be combined.
# This is the number the standard actually specifies. The reason it is
# small: the two-grid trick assumes both messages came from the same
# 6-degree latitude band. At 500 knots an aircraft covers 1.4 NM in 10
# seconds, which is nothing against a 360 NM band. Let the pair go stale
# and eventually it is not, and then the decode is confidently wrong.

LOCAL_RANGE_NM = 180.0
# How far a single-message fix may land from its reference before we
# disbelieve it. Longitude cells are about 360 NM apart, so anything beyond
# half that is more likely the neighbouring cell than real movement.

MAX_GROUND_SPEED_KT = 1200.0
# Physical plausibility. Airliners cruise around 500 knots. Concorde
# managed 1350 and is retired. 1200 leaves enormous headroom for genuine
# aircraft while still catching a decode that jumped a CPR cell, which
# shows up as hundreds of knots to hundreds of thousands.

CLOCK_SLACK_SECONDS = 1.0
# How much timestamp error to forgive when checking whether a jump was
# possible. This is not a fudge factor, it is a measured property of the
# feed, and getting it wrong in either direction is expensive.
#
# The sample is a merged feed from a network of ground stations and each one
# stamps arrival on its own clock. Those clocks agree to a few hundred
# milliseconds, not to milliseconds. So two consecutive messages stamped
# 0.53 seconds apart may really be 1.5 seconds apart, and an aircraft that
# covered a perfectly ordinary quarter of a mile in that time appears to
# have done 2,578 knots.
#
# That is not hypothetical. Checking speed alone against a flat 1,200 knot
# limit threw out 119 good positions across 47 aircraft, every one of them a
# jump of under half a mile that only looked fast because the interval
# underneath it was wrong. Inspecting one of those tracks by hand showed a
# dead straight line at 440 knots with a single "impossible" step in the
# middle of it.
#
# Adding a second of slack to the interval before working out what was
# possible costs almost nothing in detection power, because the thing this
# check exists to catch is not subtle. A CPR cell error moves an aircraft a
# whole cell -- 330 to 360 nautical miles at this latitude. The gap between
# "half a mile" and "three hundred miles" is nearly three orders of
# magnitude, so there is room to be generous.


@dataclass(slots=True)
class Aircraft:
    """
    Everything currently known about one airframe.

    slots=True again, same reasoning as Frame: a fixed layout per field
    rather than a dictionary per object. There are only a few hundred of
    these alive at once so it hardly matters here, but the habit is the
    point -- and on a Pi Zero holding a busy sky it stops being free.
    """
    icao: int
    first_seen: float
    last_seen: float

    callsign: str | None = None
    category: str | None = None

    lat: float | None = None
    lon: float | None = None
    position_ts: float = 0.0
    position_source: str | None = None       # "global" or "local"

    altitude_ft: int | None = None
    altitude_source: str | None = None       # "baro" or "gnss"
    altitude_ts: float = 0.0

    ground_speed_kt: float | None = None
    track_deg: float | None = None
    airspeed_kt: float | None = None
    airspeed_type: str | None = None
    heading_deg: float | None = None
    vertical_rate_fpm: int | None = None
    velocity_ts: float = 0.0

    confirmed: bool = False   # at least one message arrived with its checksum
    messages: int = 0
    position_msgs: int = 0
    velocity_msgs: int = 0
    identification_msgs: int = 0
    rejected_positions: int = 0

    # The CPR staging area: the most recent message of each grid, as
    # (lat_cpr, lon_cpr, timestamp). This is the state that makes a
    # two-message scheme possible at all, and it is the reason this file
    # cannot be a pure function.
    even: tuple[int, int, float] | None = field(default=None, repr=False)
    odd: tuple[int, int, float] | None = field(default=None, repr=False)

    @property
    def icao_hex(self) -> str:
        return f"{self.icao:06X}"


class AircraftTable:
    """
    The live picture of the sky.

    Feed it Frames, ask it for a snapshot.
    """

    def __init__(
        self,
        ttl: float = TTL_SECONDS,
        pair_window: float = CPR_PAIR_WINDOW,
        local_range_nm: float = LOCAL_RANGE_NM,
        max_speed_kt: float = MAX_GROUND_SPEED_KT,
        accept_stripped: bool = True,
    ):
        self._aircraft: dict[int, Aircraft] = {}
        self.ttl = ttl
        self.pair_window = pair_window
        self.local_range_nm = local_range_nm
        self.max_speed_kt = max_speed_kt
        self.accept_stripped = accept_stripped

        # Counters for the report. Cheap to keep, and they are what turns
        # "it seems to work" into a number you can put in a README.
        self.global_fixes = 0
        self.local_fixes = 0
        self.rejected_implausible = 0
        self.rejected_out_of_range = 0
        self.unusable_pairs = 0
        self.aged_out = 0
        self.stripped_accepted = 0
        self.stripped_refused = 0

    # -----------------------------------------------------------------------
    # INPUT
    # -----------------------------------------------------------------------

    def update(self, frame):
        """
        Take one parsed frame and fold it into the picture.

        Returns the Aircraft record that was touched, or None if the frame
        was not something we can use.
        """
        if frame.df != 17 or frame.icao is None:
            return None

        record = self._aircraft.get(frame.icao)

        if not frame.crc_ok:
            # -----------------------------------------------------------
            # A message that did not check out. There are two reasons for
            # that and they need opposite treatment.
            # -----------------------------------------------------------
            #
            # DAMAGED. A DF17 that fails its CRC still has an ICAO address
            # field, and that field is often exactly what got corrupted.
            # Trusting it invents aircraft that do not exist -- counting
            # addresses from every DF17 regardless of parity gives 555 on
            # this sample against 308 real ones. Refused, always.
            #
            # UNVERIFIABLE. The parity was blanked by the receiver that
            # forwarded it (see frame.py). Nothing is wrong with the
            # message; there is simply no checksum left to confirm it with.
            # Refusing these throws away 175,016 messages, 62% of the DF17
            # traffic in the sample, for no gain.
            #
            # The gate is corroboration rather than arithmetic: the address
            # has to belong to an aircraft ALREADY CONFIRMED by a message
            # that did carry its checksum. A corrupted address will almost
            # never name a confirmed aircraft, and an aircraft heard only
            # through blanked-parity messages never gets on the scope at
            # all -- which is the conservative failure, and the right one.
            #
            # This is the same trick the DF11 note further down describes:
            # build a list of aircraft confirmed the hard way, then admit
            # cheaper evidence about aircraft already on it.
            if not (self.accept_stripped
                    and frame.parity_stripped
                    and record is not None
                    and record.confirmed):
                if frame.parity_stripped:
                    self.stripped_refused += 1
                return None
            self.stripped_accepted += 1

        if record is None:
            record = Aircraft(
                icao=frame.icao, first_seen=frame.ts, last_seen=frame.ts
            )
            self._aircraft[frame.icao] = record

        if frame.crc_ok:
            # Confirmation lives on the record, so it dies when the aircraft
            # ages out. A permanent set of every address ever confirmed
            # would grow without bound on a receiver left running for weeks,
            # and would keep vouching for an aircraft long after it left.
            record.confirmed = True

        record.last_seen = frame.ts
        record.messages += 1

        tc = frame.tc
        if tc is None:
            return record

        if 1 <= tc <= 4:
            record.identification_msgs += 1
            callsign, category = decode_identification(frame.raw)
            if callsign:
                record.callsign = callsign
                record.category = category

        elif (9 <= tc <= 18) or (20 <= tc <= 22):
            record.position_msgs += 1
            self._apply_position(record, frame)

        elif tc == 19:
            record.velocity_msgs += 1
            self._apply_velocity(record, frame)

        return record

    def _apply_velocity(self, record, frame):
        velocity = decode_velocity(frame.raw)
        if velocity is None:
            return

        record.velocity_ts = frame.ts
        if velocity.ground_speed_kt is not None:
            record.ground_speed_kt = velocity.ground_speed_kt
            record.track_deg = velocity.track_deg
        if velocity.airspeed_kt is not None:
            record.airspeed_kt = velocity.airspeed_kt
            record.airspeed_type = velocity.airspeed_type
        if velocity.heading_deg is not None:
            record.heading_deg = velocity.heading_deg
        if velocity.vertical_rate_fpm is not None:
            record.vertical_rate_fpm = velocity.vertical_rate_fpm

    def _apply_position(self, record, frame):
        message = decode_position(frame.raw)
        if message is None:
            return

        # Altitude is independent of the CPR business and arrives on every
        # position message, so take it whether or not the fix resolves.
        # An aircraft with a known altitude and no position is still worth
        # something -- it is at least a confirmed aircraft.
        if message.altitude_ft is not None:
            record.altitude_ft = message.altitude_ft
            record.altitude_source = message.altitude_source
            record.altitude_ts = frame.ts

        staged = (message.lat_cpr, message.lon_cpr, frame.ts)
        if message.odd:
            record.odd = staged
        else:
            record.even = staged

        # -------------------------------------------------------------------
        # LOCAL FIRST, GLOBAL AS THE FALLBACK.
        # -------------------------------------------------------------------
        #
        # This ordering is the one real design choice in the file, and it
        # is the opposite of how the two decodes are usually presented.
        #
        # Global decode needs a matched pair, so it can only produce a fix
        # on every OTHER message -- half your update rate thrown away. It
        # also fails outright whenever the pair straddles a latitude band
        # boundary, which is a real thing that happens mid-flight.
        #
        # Local decode needs one message and a reference. Once the aircraft
        # is acquired we always have a reference, so it fires on every
        # single position message and doubles the effective update rate.
        #
        # The catch is that local decode CANNOT FAIL. Hand it a stale
        # reference and it returns a confident answer one cell width out.
        # So it is only trusted when the reference is fresh, and the result
        # is range-checked before it is believed. If either check says no,
        # we fall through to global and lose nothing but a second.
        position = self._try_local(record, message, frame.ts)
        if position is not None:
            source = "local"
        else:
            position = self._try_global(record, message, frame.ts)
            source = "global"

        if position is None:
            return

        if not self._plausible(record, position, frame.ts):
            record.rejected_positions += 1
            self.rejected_implausible += 1
            return

        record.lat, record.lon = position
        record.position_ts = frame.ts
        record.position_source = source

        if source == "local":
            self.local_fixes += 1
        else:
            self.global_fixes += 1

    def _try_local(self, record, message, ts):
        """Single-message fix against the aircraft's own last position."""
        if record.lat is None:
            return None
        if ts - record.position_ts > self.ttl:
            return None

        lat, lon = cpr.decode_local(
            message.lat_cpr, message.lon_cpr, message.odd,
            record.lat, record.lon,
        )

        # The range check that makes local decoding safe. A fix more than
        # half a cell from the reference is far more likely to be the
        # neighbouring cell than a genuine 180 NM jump between two messages
        # half a second apart.
        if haversine_nm(record.lat, record.lon, lat, lon) > self.local_range_nm:
            self.rejected_out_of_range += 1
            return None

        return lat, lon

    def _try_global(self, record, message, ts):
        """Two-message fix, needing a fresh pair from both grids."""
        if record.even is None or record.odd is None:
            return None

        even_lat, even_lon, even_ts = record.even
        odd_lat, odd_lon, odd_ts = record.odd

        if abs(even_ts - odd_ts) > self.pair_window:
            return None

        result = cpr.decode_global(
            even_lat, even_lon, odd_lat, odd_lon,
            odd_is_newer=odd_ts >= even_ts,
        )
        if result is None:
            # The pair straddled a latitude band boundary. Not an error --
            # the next message resolves it. Counted because a receiver
            # seeing a lot of these is looking at something odd.
            self.unusable_pairs += 1
            return None

        return result

    def _plausible(self, record, position, ts):
        """
        Could the aircraft actually have got there?

        The last line of defence, and the only one that catches a CPR
        decode that went wrong in a way the arithmetic considers valid.
        A wrong fix does not look wrong. It looks like an ordinary position
        several hundred miles away, and the giveaway is not the position
        itself but the speed it implies.
        """
        if record.lat is None:
            return True

        # The furthest the aircraft could have got, allowing for the fact
        # that the interval itself is only known to about a second.
        #
        # Written as a distance budget rather than as an implied speed on
        # purpose. Dividing by a time that might be near zero produces a
        # near-infinite speed and an argument about what to do at dt = 0;
        # multiplying by a time that might be near zero produces a small
        # budget and no special case at all. Same check, no singularity.
        dt = max(ts - record.position_ts, 0.0)
        budget_nm = self.max_speed_kt * (dt + CLOCK_SLACK_SECONDS) / 3600.0

        distance = haversine_nm(record.lat, record.lon, position[0], position[1])
        return distance <= budget_nm

    # -----------------------------------------------------------------------
    # HOUSEKEEPING
    # -----------------------------------------------------------------------

    def prune(self, now: float | None = None, on_drop=None) -> int:
        """
        Drop aircraft that have gone quiet. Returns how many were dropped.

        on_drop, if given, is called with each Aircraft just before it goes:
        the last moment anything can still read it. The sightings log uses
        this to write one line per visit.

        Called explicitly rather than automatically on every update,
        because sweeping the whole table on every one of several hundred
        messages a second is wasted work. Once a second is plenty.
        """
        now = time.time() if now is None else now
        cutoff = now - self.ttl

        stale = [k for k, v in self._aircraft.items() if v.last_seen < cutoff]
        for k in stale:
            if on_drop is not None:
                on_drop(self._aircraft[k])
            del self._aircraft[k]

        self.aged_out += len(stale)
        return len(stale)

    def __len__(self):
        return len(self._aircraft)

    def __iter__(self):
        return iter(self._aircraft.values())

    def get(self, icao: int):
        return self._aircraft.get(icao)

    # -----------------------------------------------------------------------
    # THE BOUNDARY
    # -----------------------------------------------------------------------

    def snapshot(self, now: float | None = None) -> list[dict]:
        """
        The whole sky as plain data. THIS IS THE INTERFACE.

        Everything downstream -- the JSON endpoint, the browser radar, the
        SPI framebuffer on a microcontroller -- consumes this and nothing
        else. No object references back into the table, no live handles, no
        methods, no numpy, no custom classes. Strings, numbers, None,
        lists and dicts. Things that survive being written to a file.

        WHY THIS MATTERS MORE THAN IT LOOKS
        -----------------------------------
        The renderer is the one part of this project that will definitely
        be thrown away and rewritten -- once for the browser, again in C
        for the display. The decoder is the part that must never be
        reopened, because that is where all the difficulty and all the risk
        live.

        A boundary made of plain data is what keeps those two facts
        compatible. If the renderer can only ever see a list of
        dictionaries, it cannot accidentally reach into the aircraft table
        and grow a dependency on it, and rewriting it stays a contained
        job rather than an excavation.

        THE TEST THAT PROVES IT
        -----------------------
        Dump a snapshot to a JSON file. Run the renderer against the file
        with the decoder not running at all, not even imported. If the
        display works, the boundary is real. If it does not, something
        leaked, and finding that out in week one is worth far more than
        the hour it costs.

        DELIBERATELY NOT IN HERE
        ------------------------
        Registration, aircraft model, and airline. All three are lookups
        keyed on data that IS here -- the ICAO address and the callsign --
        and all three come from static tables that have nothing to do with
        decoding. Putting them in would mean the decoder holds a 150 MB
        registry in memory, which is exactly what must not happen on a Pi
        Zero. The sink does the lookup, and only for the aircraft it is
        actually about to draw.
        """
        now = time.time() if now is None else now

        out = []
        for a in self._aircraft.values():
            out.append({
                "icao": a.icao_hex,
                "callsign": a.callsign,
                "category": a.category,

                "lat": a.lat,
                "lon": a.lon,
                "position_source": a.position_source,
                "position_age_s": round(now - a.position_ts, 2) if a.lat is not None else None,

                "altitude_ft": a.altitude_ft,
                "altitude_source": a.altitude_source,

                "ground_speed_kt": round(a.ground_speed_kt, 1) if a.ground_speed_kt is not None else None,
                "track_deg": round(a.track_deg, 1) if a.track_deg is not None else None,
                "airspeed_kt": a.airspeed_kt,
                "airspeed_type": a.airspeed_type,
                "heading_deg": round(a.heading_deg, 1) if a.heading_deg is not None else None,
                "vertical_rate_fpm": a.vertical_rate_fpm,

                "age_s": round(now - a.last_seen, 2),
                "messages": a.messages,
            })

        # Sorted so the output is deterministic. A snapshot that reorders
        # itself between calls makes diffing two of them useless, and
        # diffing two snapshots is how the acceptance test works.
        out.sort(key=lambda r: r["icao"])
        return out


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It is the memory. Everything before it looks at one message and forgets;
# this holds a card per aircraft and updates it as messages arrive.
#
# The reason it has to exist is position. A plane sends its location in two
# halves on two different grids, so no single message contains a position
# and no pure function can produce one. Something has to hold the first half
# until the second arrives. That is this.
#
# It also does the two jobs nobody thinks about until they are missing:
# throwing away positions that would require an aircraft to move at 40,000
# knots, and forgetting aircraft that have flown out of range.
#
# HOW IT FITS IN
#
#   crc.py       is this message intact
#   frame.py     what kind is it, who from
#   decode.py    what does it say
#   cpr.py       two half-positions into one real position
#   aircraft.py  THIS FILE: remember all of it, per aircraft
#   snapshot()   the boundary -- plain data out, nothing else crosses
#
# WHAT YOU SHOULD SEE
#
#     $ python scripts/track.py data/sample.txt
#     ... a table of aircraft with real latitudes, longitudes and speeds
#
# WHAT THAT MEANS
#
# Radio noise recorded over England in 2015 has become a list of aircraft
# with positions on the Earth. That is the whole of phase 1.
# ===========================================================================
