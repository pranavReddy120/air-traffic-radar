"""
test_aircraft.py -- the aircraft table, and the guards that protect it.

Run with:
    pytest

Frames here are built rather than replayed, because the interesting cases
are the ones the sample does not contain: a message that should be refused,
a position that jumped a CPR cell, an aircraft that went quiet. Waiting for
real data to produce those is waiting for a bug to reach the display.

Every built frame carries a correct CRC, so nothing here tests the table by
handing it something the parity check would already have thrown out.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar import cpr
from air_traffic_radar.aircraft import AircraftTable
from air_traffic_radar.crc import crc24
from air_traffic_radar.frame import parse_frame
from air_traffic_radar.geo import haversine_nm
from air_traffic_radar.source import Deduplicator


ICAO = 0x4CA2D6


def build(ts: float, me: int, icao: int = ICAO, break_parity: bool = False):
    """
    Make a real, parity-correct DF17 frame carrying the given payload.

    The parity bytes are computed rather than filled in, so `crc_ok` is
    genuinely true and the table is being tested on frames it would accept
    from a radio. break_parity flips one bit afterwards, which is how a
    corrupted frame is simulated -- flipping a bit is exactly what the
    radio channel does.
    """
    body = bytes([0x8D]) + icao.to_bytes(3, "big") + me.to_bytes(7, "big")
    raw = body + crc24(body).to_bytes(3, "big")
    if break_parity:
        raw = raw[:6] + bytes([raw[6] ^ 0x01]) + raw[7:]
    return parse_frame(ts, raw.hex())


def position_me(lat, lon, odd=False, altitude_ft=35000, tc=11):
    """An airborne position message for a real place on the Earth."""
    lat_cpr, lon_cpr = cpr.encode(lat, lon, odd)
    n = (altitude_ft + 1000) // 25
    ac12 = ((n >> 4) << 5) | (1 << 4) | (n & 0x0F)
    return (
        (tc << 51) | (ac12 << 36) | ((1 if odd else 0) << 34)
        | (lat_cpr << 17) | lon_cpr
    )


def velocity_me(ew=201, ns=1, vr=0):
    return (19 << 51) | (1 << 48) | (ew << 32) | (ns << 21) | (vr << 10)


def identification_me(callsign="ACA123"):
    from air_traffic_radar.decode import CHARSET
    padded = callsign.ljust(8)
    me = (4 << 51) | (3 << 48)
    for i, ch in enumerate(padded):
        me |= CHARSET.index(ch) << (42 - i * 6)
    return me


# ---------------------------------------------------------------------------
# WHAT GETS IN, AND WHAT DOES NOT
# ---------------------------------------------------------------------------

def test_a_frame_that_failed_its_parity_check_creates_no_aircraft():
    """
    The single most important filter in the file, and the reason is
    counter-intuitive: a corrupted DF17 still HAS an ICAO address field, it
    is just that the field is often the part that got corrupted.

    On the sample, counting addresses from every DF17 regardless of parity
    gives 555 aircraft. Counting only clean ones gives 308. The other 247
    are not aircraft. They are bit errors in the address bytes, and every
    one of them would have appeared on the radar as a real aeroplane.
    """
    table = AircraftTable()
    frame = build(0.0, identification_me(), break_parity=True)
    assert frame.crc_ok is False
    assert table.update(frame) is None
    assert len(table) == 0


def test_a_clean_frame_creates_exactly_one_aircraft():
    table = AircraftTable()
    table.update(build(0.0, identification_me()))
    table.update(build(0.5, velocity_me()))
    assert len(table) == 1
    assert table.get(ICAO).messages == 2


def test_identification_sets_the_callsign():
    table = AircraftTable()
    table.update(build(0.0, identification_me("ACA123")))
    assert table.get(ICAO).callsign == "ACA123"


# ---------------------------------------------------------------------------
# ACQUIRING AND TRACKING
# ---------------------------------------------------------------------------

def test_one_position_message_alone_produces_nothing():
    """
    Half a position is not a position. An implementation that produces a
    fix from a single message with no reference is decoding against a
    guessed cell, and will be wrong by a few hundred miles somewhere.
    """
    table = AircraftTable()
    table.update(build(0.0, position_me(51.5, -0.5, odd=False)))
    assert table.get(ICAO).lat is None


def test_a_matched_pair_acquires_the_aircraft():
    table = AircraftTable()
    table.update(build(0.0, position_me(51.5, -0.5, odd=False)))
    table.update(build(1.0, position_me(51.5, -0.5, odd=True)))

    record = table.get(ICAO)
    assert record.position_source == "global"
    assert haversine_nm(record.lat, record.lon, 51.5, -0.5) * 1852 < 10.0
    assert table.global_fixes == 1


def test_a_stale_pair_is_not_combined():
    """
    The two-grid trick assumes both messages came from the same latitude
    band. Ten seconds is the standard's limit and it is there for a reason:
    let the pair age and eventually the aircraft has moved bands, and the
    arithmetic still returns an answer.
    """
    table = AircraftTable()
    table.update(build(0.0, position_me(51.5, -0.5, odd=False)))
    table.update(build(60.0, position_me(51.6, -0.4, odd=True)))
    assert table.get(ICAO).lat is None


def test_once_acquired_every_single_message_produces_a_fix():
    """
    The point of local decoding, stated as a test: after acquisition the
    update rate doubles, because a fix no longer needs a matched pair.
    """
    table = AircraftTable()
    table.update(build(0.0, position_me(51.50, -0.50, odd=False)))
    table.update(build(1.0, position_me(51.50, -0.50, odd=True)))
    assert table.global_fixes == 1

    # Roughly 430 knots, which is what the aircraft in the sample actually
    # do. Writing this test with 0.01 degree steps -- which looks just as
    # innocent -- moves the aircraft at 2,700 knots, and the plausibility
    # guard correctly threw every one of them out. Worth keeping the note:
    # the first version of this test was wrong, not the code.
    for i in range(4):
        lat = 51.50 + 0.002 * (i + 1)
        table.update(build(2.0 + i, position_me(lat, -0.50, odd=bool(i % 2))))

    assert table.local_fixes == 4
    record = table.get(ICAO)
    assert record.position_source == "local"
    assert haversine_nm(record.lat, record.lon, 51.508, -0.50) * 1852 < 10.0


# ---------------------------------------------------------------------------
# THE PLAUSIBILITY GUARD, AND PROOF THAT IT WORKS
# ---------------------------------------------------------------------------

def test_a_cpr_cell_error_is_caught():
    """
    THE POSITIVE CONTROL. Over the whole sample this guard now fires zero
    times, which is either excellent news or a guard that does nothing. The
    only way to tell them apart is to hand it the failure it exists for.

    A local decode that picks the wrong longitude cell lands the aircraft
    one full cell away, which at this latitude is around 350 nautical
    miles. Nothing about the resulting position looks wrong. It is a valid
    latitude, a valid longitude, over land, at a sensible altitude. The
    only thing that gives it away is the speed it implies.
    """
    table = AircraftTable()
    table.update(build(0.0, position_me(51.50, -0.50, odd=False)))
    table.update(build(1.0, position_me(51.50, -0.50, odd=True)))
    good = (table.get(ICAO).lat, table.get(ICAO).lon)

    # An aircraft that is really at 56 N, tracked against a reference at
    # 51.5 N. Latitude cells are 6 degrees tall, so "the cell nearest the
    # reference" is the wrong one, and local decoding returns 50.0 N --
    # confidently, with no error of any kind.
    #
    # This is the failure mode, reproduced exactly. The fix is a valid
    # latitude, a valid longitude, over the North Sea, at a sensible
    # altitude, and it is 360 nautical miles from where the aircraft is.
    # The range check does not catch it, because the answer is close to the
    # REFERENCE -- that is what "nearest cell" means. Nothing catches it
    # except the speed it implies.
    table.update(build(2.0, position_me(56.00, -0.50, odd=False)))

    record = table.get(ICAO)
    assert table.rejected_implausible == 1
    assert record.rejected_positions == 1
    assert (record.lat, record.lon) == good, "the bad fix was accepted"


def test_a_fix_too_far_from_its_reference_is_refused_before_the_speed_check():
    """
    The other guard on the local path, tested with a deliberately tight
    limit so the case can be built at all.

    In normal use the limit is 180 nautical miles, half a longitude cell,
    and a fix cannot land further than that from its reference by
    construction -- "nearest cell" guarantees it. The check is there for
    the polar bands, where longitude cells grow to 180 degrees wide and
    half a cell stops being a comfortable margin.
    """
    table = AircraftTable(local_range_nm=20.0)
    table.update(build(0.0, position_me(51.50, -0.50, odd=False)))
    table.update(build(1.0, position_me(51.50, -0.50, odd=True)))

    # 60 NM north, well inside the same CPR cell, so local decoding
    # resolves it correctly -- and the tightened range limit refuses it.
    # The reference is still fresh, which matters: a reference older than
    # the aircraft's own time-to-live is discarded before the range check
    # ever runs, and this test would then pass for the wrong reason.
    table.update(build(30.0, position_me(52.50, -0.50, odd=False)))
    assert table.rejected_out_of_range == 1


def test_the_plausibility_budget_scales_with_the_gap():
    """
    The guard on its own, without the rest of the table in the way.

    Same jump, two different intervals. Over a second and a half it is
    impossible. Over twenty minutes of silence it is an ordinary flight,
    and refusing it would mean an aircraft that goes quiet crossing the
    Channel can never be picked up again.
    """
    table = AircraftTable()
    table.update(build(0.0, position_me(51.50, -0.50, odd=False)))
    table.update(build(1.0, position_me(51.50, -0.50, odd=True)))
    record = table.get(ICAO)

    far = (56.0, -0.5)      # about 270 NM north
    assert table._plausible(record, far, ts=2.5) is False
    assert table._plausible(record, far, ts=60.0 * 20) is True


def test_ordinary_movement_between_two_messages_is_not_rejected():
    """
    The other half of the same guard. An airliner covers about an eighth of
    a mile between position messages, and a check tight enough to reject
    that is worse than no check at all -- it deletes good data and the
    aircraft flickers.
    """
    table = AircraftTable()
    table.update(build(0.0, position_me(51.500, -0.500, odd=False)))
    table.update(build(0.5, position_me(51.500, -0.500, odd=True)))

    lat = 51.500
    for i in range(40):
        lat += 0.002           # about 0.12 NM per step, roughly 450 knots
        table.update(build(1.0 + i * 0.5, position_me(lat, -0.5, odd=bool(i % 2))))

    assert table.rejected_implausible == 0
    assert table.local_fixes == 40


def test_the_guard_tolerates_the_clock_skew_this_feed_actually_has():
    """
    The sample is merged from many ground stations, each stamping arrival on
    its own clock, so two consecutive messages can be stamped a fifth of a
    second apart when the real gap was over a second.

    A pure speed check reads that as thousands of knots. Measured on the
    sample it threw out 119 good positions across 47 aircraft, every one a
    jump of well under a mile. This pins the fix.
    """
    table = AircraftTable()
    table.update(build(0.0, position_me(51.500, -0.500, odd=False)))
    table.update(build(0.5, position_me(51.500, -0.500, odd=True)))

    # A quarter of a mile in a fifth of a second: 4,500 knots on paper,
    # an ordinary aircraft with a badly stamped message in reality.
    table.update(build(0.7, position_me(51.5060, -0.500, odd=False)))
    assert table.rejected_implausible == 0


# ---------------------------------------------------------------------------
# FORGETTING
# ---------------------------------------------------------------------------

def test_aircraft_that_go_quiet_are_dropped():
    table = AircraftTable(ttl=60.0)
    table.update(build(0.0, identification_me(), icao=0xAAAAAA))
    table.update(build(0.0, identification_me(), icao=0xBBBBBB))
    table.update(build(50.0, identification_me(), icao=0xBBBBBB))

    assert table.prune(now=100.0) == 1
    assert len(table) == 1
    assert table.get(0xBBBBBB) is not None


def test_pruning_uses_feed_time_not_wall_clock():
    """
    Replaying five minutes of recording takes two seconds of wall clock. If
    ageing ran on the wall clock nothing would ever expire and the report
    would be a fiction, so prune() takes the time explicitly.
    """
    table = AircraftTable(ttl=60.0)
    table.update(build(1429617600.0, identification_me()))
    assert table.prune(now=1429617601.0) == 0
    assert table.prune(now=1429617700.0) == 1


# ---------------------------------------------------------------------------
# DEDUPLICATION
# ---------------------------------------------------------------------------

def test_the_same_transmission_from_two_receivers_is_counted_once():
    dedupe = Deduplicator(window=0.5)
    raw = b"\x8d\x40\x62\x1d" + b"\x00" * 10
    assert dedupe.accept(0.000, raw) is True
    assert dedupe.accept(0.017, raw) is False
    assert dedupe.suppressed == 1


def test_a_genuine_repeat_much_later_is_kept():
    """
    Aircraft do re-send identical messages. One message in the sample
    appears 377 times over three minutes. A deduplicator with no time limit
    would throw those away and the aircraft would appear to stop
    transmitting.
    """
    dedupe = Deduplicator(window=0.5)
    raw = b"\x8d\x40\x62\x1d" + b"\x00" * 10
    assert dedupe.accept(0.0, raw) is True
    assert dedupe.accept(30.0, raw) is True


def test_the_dedupe_table_does_not_grow_without_bound():
    """
    This runs for weeks on a machine with 512 MB of RAM. A set of every
    message ever seen is a slow leak that only shows up in the field.
    """
    dedupe = Deduplicator(window=0.5)
    for i in range(20000):
        dedupe.accept(i * 0.01, i.to_bytes(14, "big"))
    assert len(dedupe._seen) < 200


# ---------------------------------------------------------------------------
# THE SNAPSHOT
# ---------------------------------------------------------------------------

def populated_table():
    table = AircraftTable()
    table.update(build(0.0, identification_me("ACA123")))
    table.update(build(0.5, position_me(51.5, -0.5, odd=False)))
    table.update(build(1.0, position_me(51.5, -0.5, odd=True)))
    table.update(build(1.5, velocity_me(ew=301, ns=201, vr=6)))
    table.update(build(2.0, identification_me("BAW9"), icao=0x400123))
    return table


def test_snapshot_survives_a_json_round_trip():
    """
    The boundary is defined as "plain data". This is what that means in
    practice, and json is a stricter judge of it than any assertion about
    types -- it refuses dataclasses, sets, tuples-as-keys and anything
    holding a reference to a live object.
    """
    snap = populated_table().snapshot(now=3.0)
    assert json.loads(json.dumps(snap)) == snap


def test_snapshot_contains_only_plain_values():
    for record in populated_table().snapshot(now=3.0):
        for key, value in record.items():
            assert isinstance(key, str)
            assert value is None or isinstance(value, (str, int, float, bool)), key


def test_snapshot_order_is_stable():
    """
    Two snapshots of an unchanged table must be identical. Dictionary
    ordering is insertion order, so without an explicit sort the output
    would reshuffle as aircraft come and go -- which makes diffing two
    snapshots useless, and diffing two snapshots is how the boundary
    acceptance test works.
    """
    table = populated_table()
    assert table.snapshot(now=3.0) == table.snapshot(now=3.0)
    assert [r["icao"] for r in table.snapshot(now=3.0)] == ["400123", "4CA2D6"]


def test_snapshot_carries_what_a_display_needs_and_nothing_more():
    snap = {r["icao"]: r for r in populated_table().snapshot(now=3.0)}
    aircraft = snap["4CA2D6"]

    assert aircraft["callsign"] == "ACA123"
    assert aircraft["altitude_ft"] == 35000
    assert aircraft["lat"] is not None and aircraft["lon"] is not None
    assert aircraft["ground_speed_kt"] is not None
    assert aircraft["track_deg"] is not None

    # Deliberately absent: all three are lookups against static tables that
    # have nothing to do with decoding, and one of them is 150 MB in memory.
    # The sink does them, for the handful of aircraft it is about to draw.
    for absent in ("registration", "model", "operator", "airline"):
        assert absent not in aircraft


def test_an_aircraft_with_no_position_still_appears():
    """
    A confirmed aircraft with no fix is not nothing. It is a real aeroplane
    within range, and the stats strip should count it even though the radar
    cannot place a blip for it.
    """
    snap = {r["icao"]: r for r in populated_table().snapshot(now=3.0)}
    assert snap["400123"]["lat"] is None
    assert snap["400123"]["callsign"] == "BAW9"
