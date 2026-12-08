"""
test_position_velocity.py -- altitude, position fields and velocity.

Run with:
    pytest

Real messages from the OpenSky sample wherever the sample contains the case.
Where it does not -- GNSS altitude and airspeed subtypes never appear in
those five minutes -- the message is built by hand from the layout in the
specification, and the test says so.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.decode import (
    decode_altitude, decode_position, decode_velocity,
)


def message_carrying(me: int) -> bytes:
    """
    Build a 14-byte frame around a 56-bit payload.

    The header and parity bytes are filler. Every function under test reads
    only bytes 4 through 10, so this is enough for a unit test and it keeps
    hand-built cases honest about being hand-built -- nothing here pretends
    to be a real capture.
    """
    return b"\x8d\x00\x00\x00" + me.to_bytes(7, "big") + b"\x00\x00\x00"


# ---------------------------------------------------------------------------
# ALTITUDE
# ---------------------------------------------------------------------------

def test_the_common_25_foot_encoding():
    """
    Q bit set. Delete it, read the rest as a plain number, multiply by 25,
    subtract 1000. The offset exists so the field can express altitudes
    below sea level, which matters at Schiphol and the Dead Sea.
    """
    # 38,000 ft: (38000 + 1000) / 25 = 1560, and 1560 with a Q bit put back
    # in at position 4.
    n = (38000 + 1000) // 25
    ac12 = ((n >> 4) << 5) | (1 << 4) | (n & 0x0F)
    assert decode_altitude(ac12) == 38000


@pytest.mark.parametrize("feet", [-1000, -25, 0, 25, 1000, 12345 // 25 * 25,
                                  38000, 50175])
def test_the_25_foot_encoding_round_trips(feet):
    n = (feet + 1000) // 25
    ac12 = ((n >> 4) << 5) | (1 << 4) | (n & 0x0F)
    assert decode_altitude(ac12) == feet


def test_zero_means_the_aircraft_is_not_saying():
    """
    An all-zero field is not an altitude of -1000 ft. It is the aircraft
    declining to answer, which happens and is not an error. Reporting it as
    a number would put aircraft underground on the display.
    """
    assert decode_altitude(0) is None


def test_the_gillham_encoding_from_a_real_message():
    """
    Q bit clear: the 1950s Mode C encoding, Gray coded with its digits
    interleaved.

    The textbook says this form is for altitudes above 50,175 ft, which
    suggests it can be skipped -- airliners do not fly there. The sample
    says otherwise. Aircraft 405B78 transmits it at 1,500 feet, because its
    transponder simply does not set the Q bit. Five messages in five
    minutes, from an aircraft that would have been decoded as nonsense.

    That is the argument for implementing the whole field rather than the
    part the summary says you need.
    """
    real = bytes.fromhex("8e405b788122a62cc9dd71b380e5")
    assert decode_position(real).altitude_ft == 1500

    real = bytes.fromhex("8e405b78812aa62d83dd1ccc9159")
    assert decode_position(real).altitude_ft == 1600


def test_gillham_rejects_impossible_digit_combinations():
    """
    The 100-foot counter has three legal values out of eight. Seeing one of
    the illegal ones means the message is damaged, and None is the honest
    answer.
    """
    # C bits all zero gives n100 = 0, which is not a legal value.
    ac12 = 0b000000_1_0_1010
    assert decode_altitude(ac12) is None


def test_gnss_altitude_is_metres_and_gets_converted():
    """
    TC 20-22 carries height above the ellipsoid in metres, plain binary, no
    Q bit and no Gray code. Converted to feet on the way out so nothing
    downstream has to carry a unit around.

    Hand-built: the sample contains no TC 20-22 messages at all, which is
    itself worth knowing. GNSS-altitude position reports are rare in
    practice, and a decoder that only ever ran on this sample would never
    find out whether this branch works.
    """
    me = (20 << 51) | (1000 << 36)     # 1000 metres
    got = decode_position(message_carrying(me))
    assert got.altitude_source == "gnss"
    assert got.altitude_ft == round(1000 * 3.28084)


# ---------------------------------------------------------------------------
# POSITION FIELDS
# ---------------------------------------------------------------------------

def test_position_fields_from_the_published_worked_example():
    """
    The even half of the mode-s.org example pair. The CPR fractions are the
    numbers cpr.py is tested against, so pulling them out correctly is the
    join between the two files.
    """
    got = decode_position(bytes.fromhex("8D40621D58C382D690C8AC2863A7"))
    assert got.lat_cpr == 93000
    assert got.lon_cpr == 51372
    assert got.odd is False
    assert got.altitude_ft == 38000
    assert got.altitude_source == "baro"


def test_the_odd_half_of_the_same_pair_is_flagged_odd():
    """
    One bit, and the whole two-grid scheme hangs off it. Reading it wrong
    means every position is decoded against the wrong grid.
    """
    got = decode_position(bytes.fromhex("8D40621D58C386435CC412692AD6"))
    assert got.odd is True
    assert got.lat_cpr == 74158
    assert got.lon_cpr == 50194


def test_cpr_fractions_always_fit_in_seventeen_bits():
    """A mask off by one bit would double or halve every position."""
    for raw_hex in ("8D40621D58C382D690C8AC2863A7",
                    "8D40621D58C386435CC412692AD6",
                    "8e405b788122a62cc9dd71b380e5"):
        got = decode_position(bytes.fromhex(raw_hex))
        assert 0 <= got.lat_cpr < (1 << 17)
        assert 0 <= got.lon_cpr < (1 << 17)


@pytest.mark.parametrize("tc", [0, 1, 4, 5, 8, 19, 23, 28, 31])
def test_position_declines_anything_that_is_not_a_position(tc):
    """
    Including TC 5-8, surface position, which is deliberately not
    implemented. Silently decoding it with the airborne layout would
    produce plausible nonsense for every aircraft taxiing.
    """
    assert decode_position(message_carrying(tc << 51)) is None


# ---------------------------------------------------------------------------
# VELOCITY
# ---------------------------------------------------------------------------

def test_ground_speed_from_the_published_worked_example():
    """
    The mode-s.org example: 159 knots, track 182.88 degrees, descending at
    832 feet per minute.
    """
    got = decode_velocity(bytes.fromhex("8D485020994409940838175B284F"))
    assert got.subtype == 1
    assert abs(got.ground_speed_kt - 159.20) < 0.01
    assert abs(got.track_deg - 182.88) < 0.01
    assert got.vertical_rate_fpm == -832
    assert got.gnss_baro_diff_ft == 550


@pytest.mark.parametrize("ew_sign,ns_sign,expected_track", [
    (0, 0, 45.0),     # east and north      -> north-east
    (0, 1, 135.0),    # east and south      -> south-east
    (1, 1, 225.0),    # west and south      -> south-west
    (1, 0, 315.0),    # west and north      -> north-west
])
def test_track_lands_in_the_right_quadrant(ew_sign, ns_sign, expected_track):
    """
    The conversion from velocity components to a compass bearing is one
    atan2 with its arguments swapped, and swapping them the other way
    produces a track that is mirrored about the north-east diagonal.

    That mistake survives casual inspection -- the numbers are all in range
    and change when the aircraft turns -- so it gets four explicit cases
    with equal components, where the answer has to be a diagonal.
    """
    speed = 101      # transmitted as value + 1, so 100 knots each way
    me = (
        (19 << 51) | (1 << 48)
        | (ew_sign << 42) | (speed << 32)
        | (ns_sign << 31) | (speed << 21)
    )
    got = decode_velocity(message_carrying(me))
    assert abs(got.ground_speed_kt - (100 * 2 ** 0.5)) < 0.01
    assert abs(got.track_deg - expected_track) < 0.01


def test_a_speed_field_of_zero_means_unavailable_not_stationary():
    """
    Every speed is transmitted as value plus one so that zero can mean "no
    data". Treating a zero as a real reading puts a stationary aircraft at
    cruise altitude.
    """
    me = (19 << 51) | (1 << 48) | (0 << 32) | (0 << 21)
    got = decode_velocity(message_carrying(me))
    assert got.ground_speed_kt is None
    assert got.track_deg is None


def test_vertical_rate_sign_and_the_off_by_one():
    """(value - 1) * 64, with a separate sign bit. Both halves, both ways."""
    def vertical(raw, sign):
        me = (19 << 51) | (1 << 48) | (sign << 19) | (raw << 10)
        return decode_velocity(message_carrying(me)).vertical_rate_fpm

    assert vertical(0, 0) is None      # no data
    assert vertical(1, 0) == 0         # level
    assert vertical(2, 0) == 64        # climbing
    assert vertical(2, 1) == -64       # descending
    assert vertical(15, 1) == -896


def test_supersonic_subtypes_scale_by_four():
    """
    Subtypes 2 and 4 reuse the same bit widths with every value multiplied
    by four, trading precision for range. Nothing civil transmits them
    today, which is exactly why the branch would rot unnoticed.
    """
    me_sub1 = (19 << 51) | (1 << 48) | (101 << 32) | (1 << 21)
    me_sub2 = (19 << 51) | (2 << 48) | (101 << 32) | (1 << 21)

    subsonic = decode_velocity(message_carrying(me_sub1))
    supersonic = decode_velocity(message_carrying(me_sub2))

    assert supersonic.supersonic is True
    assert abs(supersonic.ground_speed_kt - 4 * subsonic.ground_speed_kt) < 1e-9


def test_airspeed_subtypes_report_heading_not_track():
    """
    Subtypes 3 and 4 give airspeed and heading -- where the nose points --
    rather than ground speed and track, which is where the aircraft is
    actually going. In wind those differ, sometimes by tens of degrees.

    Hand-built: the sample is 49,337 velocity messages and every one of
    them is subtype 1. Worth stating rather than glossing over, because it
    means real data gives this branch no coverage whatsoever.
    """
    me = (
        (19 << 51) | (3 << 48)
        | (1 << 42) | (512 << 32)        # heading valid, 512/1024 of 360
        | (1 << 31) | (251 << 21)        # TAS, 250 knots
    )
    got = decode_velocity(message_carrying(me))
    assert got.ground_speed_kt is None
    assert got.track_deg is None
    assert abs(got.heading_deg - 180.0) < 0.01
    assert got.airspeed_kt == 250
    assert got.airspeed_type == "TAS"


def test_an_invalid_heading_bit_suppresses_the_heading():
    """An aircraft can know its airspeed without knowing where it points."""
    me = (19 << 51) | (3 << 48) | (0 << 42) | (512 << 32) | (251 << 21)
    got = decode_velocity(message_carrying(me))
    assert got.heading_deg is None
    assert got.airspeed_kt == 250
    assert got.airspeed_type == "IAS"


@pytest.mark.parametrize("tc", [0, 4, 11, 18, 20, 31])
def test_velocity_declines_anything_that_is_not_velocity(tc):
    assert decode_velocity(message_carrying(tc << 51)) is None


def test_velocity_declines_reserved_subtypes():
    """Subtypes 0 and 5-7 are not defined. Guessing at them invents data."""
    for subtype in (0, 5, 6, 7):
        me = (19 << 51) | (subtype << 48)
        assert decode_velocity(message_carrying(me)) is None
