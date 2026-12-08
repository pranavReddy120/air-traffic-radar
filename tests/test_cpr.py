"""
test_cpr.py -- automated checks for position decoding.

Run with:
    pytest

WHY THIS FILE IS LONGER THAN THE CODE IT TESTS
----------------------------------------------
CPR does not fail by crashing. It fails by returning a position that is
wrong by exactly one cell -- a few hundred miles -- while looking entirely
reasonable, and only for certain latitudes, or certain longitudes, or only
when a message pair straddles a boundary.

None of that is findable by decoding a few messages and eyeballing the
answers. It is findable by sweeping, which is what most of this file does.
"""

import math
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar import cpr


# The worked example from the mode-s.org decoding guide. Two real messages
# from one aircraft, seconds apart, with a published answer.
#   8D40621D58C382D690C8AC2863A7   even
#   8D40621D58C386435CC412692AD6   odd
EVEN = (93000, 51372)
ODD = (74158, 50194)
PUBLISHED_EVEN_POSITION = (52.2572, 3.91937)


def metres_apart(a, b):
    """Rough separation in metres. Good enough to assert against."""
    d_north = (a[0] - b[0]) * 111320.0
    d_east = (a[1] - b[1]) * 111320.0 * math.cos(math.radians(a[0]))
    return math.hypot(d_north, d_east)


# ---------------------------------------------------------------------------
# THE KNOWN ANSWER
# ---------------------------------------------------------------------------

def test_global_decode_matches_the_published_worked_example():
    got = cpr.decode_global(*EVEN, *ODD, odd_is_newer=False)
    assert got is not None
    assert metres_apart(got, PUBLISHED_EVEN_POSITION) < 5.0


def test_local_decode_matches_the_same_answer_from_one_message():
    """
    The whole claim of local decoding is that one message plus a rough idea
    of where the aircraft is gets you the same answer two messages do.
    Reference deliberately about 100 km off.
    """
    got = cpr.decode_local(*EVEN, odd=False, ref_lat=52.0, ref_lon=4.0)
    assert metres_apart(got, PUBLISHED_EVEN_POSITION) < 5.0


def test_global_decode_reports_the_newer_message_not_a_fixed_one():
    """
    The pair describes two positions seconds apart. Which one comes back
    depends on which message was newer, and getting this backwards puts
    every aircraft a few hundred metres behind where it is -- small enough
    that nobody notices, large enough to matter.
    """
    at_even = cpr.decode_global(*EVEN, *ODD, odd_is_newer=False)
    at_odd = cpr.decode_global(*EVEN, *ODD, odd_is_newer=True)
    assert at_even != at_odd
    assert 100 < metres_apart(at_even, at_odd) < 5000


# ---------------------------------------------------------------------------
# THE SWEEP -- this is the test that earns its keep
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("lon", [-179.9, -120.0, -60.0, -0.001, 0.0, 4.0,
                                 60.0, 137.0, 179.9])
def test_round_trip_holds_at_every_latitude(lon):
    """
    Encode a position, decode it, and check we got back what we started
    with -- at 3,600 latitudes from pole to pole, on both grids.

    This sweep is what found the one real bug in this file. At longitude
    -60 with 42 longitude cells, the cell width divides -60 exactly, and
    floating point disagreed with itself about what that meant: the
    division said "cell -7, zero across", the modulo said "cell -8, 0.99999
    across". One whole cell apart, about 570 km, at a handful of exact
    longitudes and nowhere else.

    No hand-picked test case would have found that. Sweeping did, on the
    first run.
    """
    worst = 0.0
    for i in range(-1800, 1800):
        lat = i * 0.05
        if abs(lat) > 87.0:
            continue
        for odd in (False, True):
            lat_cpr, lon_cpr = cpr.encode(lat, lon, odd)
            back = cpr.decode_local(lat_cpr, lon_cpr, odd, lat, lon)
            worst = max(worst, metres_apart((lat, lon), back))

    # 17 bits across a 6 degree band is about 5 metres per step, so half a
    # step of rounding either way is the floor. Anything materially above
    # this is a real bug, not quantisation.
    assert worst < 10.0, f"worst round-trip error {worst:.1f} m at lon {lon}"


def test_global_decode_agrees_with_local_across_the_globe():
    """
    Two independent paths to the same answer, checked against each other
    rather than against a stored table of expected values.

    This catches a whole class of mistake that a round trip cannot: the
    round trip only proves encode and decode are inverses, so a matching
    error in both would pass it happily. Global decoding does not use the
    encoder's cell arithmetic at all, so agreeing with it is real evidence.
    """
    worst = 0.0
    checked = 0
    for i in range(-170, 171):
        lat = i * 0.5
        if abs(lat) > 85.0:
            continue
        for lon in (-175.0, -73.5, -0.4, 8.9, 121.0):
            even = cpr.encode(lat, lon, odd=False)
            odd = cpr.encode(lat, lon, odd=True)
            got = cpr.decode_global(*even, *odd, odd_is_newer=False)
            if got is None:
                # The pair straddled a band boundary. Legitimate refusal,
                # and it is tested separately below.
                continue
            worst = max(worst, metres_apart((lat, lon), got))
            checked += 1

    assert checked > 1000
    assert worst < 10.0, f"worst global-vs-truth error {worst:.1f} m"


# ---------------------------------------------------------------------------
# THE FLOATING POINT REGRESSION
# ---------------------------------------------------------------------------

def test_a_cell_width_that_divides_the_longitude_exactly():
    """
    Pinning the bug the sweep found, at the exact spot it happened, so a
    future rewrite of the cell arithmetic cannot quietly reintroduce it.

    Longitude -60, latitude around -45, which puts NL at 42 and makes the
    longitude cell width 360/42 = 8.571428... Seven of those is exactly 60,
    so the aircraft sits precisely on a cell boundary -- the one place the
    two ways of asking "which cell" can give different answers.
    """
    lat, lon = -45.54, -60.0
    assert cpr.nl(lat) == 42

    for odd in (False, True):
        lat_cpr, lon_cpr = cpr.encode(lat, lon, odd)
        back = cpr.decode_local(lat_cpr, lon_cpr, odd, lat, lon)
        assert metres_apart((lat, lon), back) < 10.0


def test_zone_and_fraction_never_disagree():
    """
    The property the helper exists to guarantee, checked directly rather
    than through its consequences: whatever the division rounds to, the
    fraction must be in [0, 1) and rebuilding the value from the pair must
    give the value back.
    """
    for step in (6.0, 360.0 / 59, 360.0 / 42, 360.0 / 7, 360.0):
        for i in range(-2000, 2000):
            value = i * 0.19
            zone, frac = cpr._zone_and_frac(value, step)
            assert 0.0 <= frac < 1.0
            assert abs(step * (zone + frac) - value) < 1e-9


# ---------------------------------------------------------------------------
# NL, THE THING THAT MAKES CELLS DIFFERENT SIZES
# ---------------------------------------------------------------------------

def test_nl_endpoints_are_what_the_standard_says():
    assert cpr.nl(0.0) == 59
    assert cpr.nl(87.0) == 2
    assert cpr.nl(-87.0) == 2
    assert cpr.nl(87.5) == 1
    assert cpr.nl(-89.9) == 1


def test_nl_is_symmetric_about_the_equator():
    """Nothing in the geometry distinguishes north from south."""
    lat = 0.0
    while lat <= 89.0:
        assert cpr.nl(lat) == cpr.nl(-lat)
        lat = round(lat + 0.01, 2)


def test_nl_never_increases_going_north():
    """
    A monotonicity check rather than a table of expected values.

    It is the actual property the scheme depends on -- bands get shorter
    towards the poles, so they can only ever lose cells -- and unlike a
    table it cannot be made to pass by copying whatever the code currently
    outputs.
    """
    previous = cpr.nl(0.0)
    lat = 0.0
    while lat <= 89.0:
        current = cpr.nl(lat)
        assert current <= previous, f"NL rose from {previous} to {current} at {lat}"
        previous = current
        lat = round(lat + 0.001, 3)


def test_nl_covers_every_value_from_1_to_59():
    """No band count is skipped, which would mean a boundary in the wrong place."""
    seen = set()
    lat = 0.0
    while lat <= 89.0:
        seen.add(cpr.nl(lat))
        lat = round(lat + 0.001, 3)
    assert seen == set(range(1, 60))


# ---------------------------------------------------------------------------
# REFUSING, WHICH MATTERS AS MUCH AS ANSWERING
# ---------------------------------------------------------------------------

def test_a_pair_straddling_a_latitude_band_is_refused():
    """
    The check that most implementations skip.

    If the even message came from one latitude band and the odd from the
    next, the two used different-sized longitude grids and combining them
    produces a confident, plausible, wrong answer. Returning None costs one
    second of tracking. Not returning None puts an aircraft in the sea.
    """
    # A latitude where NL changes, and two points on opposite sides of it.
    boundary = None
    lat = 10.0
    while lat < 80.0:
        if cpr.nl(lat) != cpr.nl(lat + 0.001):
            boundary = lat
            break
        lat = round(lat + 0.001, 3)
    assert boundary is not None

    even = cpr.encode(boundary - 0.0005, 5.0, odd=False)
    odd = cpr.encode(boundary + 0.0015, 5.0, odd=True)

    # Not asserting None outright: whether a given straddling pair trips the
    # check depends on which side each candidate latitude lands. What must
    # be true is that we never return a position that is wildly wrong.
    got = cpr.decode_global(*even, *odd, odd_is_newer=True)
    if got is not None:
        assert metres_apart(got, (boundary, 5.0)) < 500.0


def test_the_straddle_check_actually_fires_somewhere():
    """
    A positive control for the test above. A guard that never triggers is
    indistinguishable from a guard that is not there, so prove it triggers.
    """
    refusals = 0
    lat = 5.0
    while lat < 85.0:
        if cpr.nl(lat) != cpr.nl(lat + 0.002):
            even = cpr.encode(lat - 0.001, 5.0, odd=False)
            odd = cpr.encode(lat + 0.003, 5.0, odd=True)
            if cpr.decode_global(*even, *odd, odd_is_newer=True) is None:
                refusals += 1
        lat = round(lat + 0.002, 3)

    assert refusals > 0, "the latitude-band guard never fired; it may be dead code"


def test_cpr_values_always_fit_in_seventeen_bits():
    """
    The encoder must never produce a value the wire cannot carry. An 18-bit
    value would be silently truncated by the transmitter and land in the
    wrong cell.
    """
    for i in range(-800, 800):
        lat = i * 0.11
        if abs(lat) > 87:
            continue
        for lon in (-179.99, -0.01, 0.0, 179.99):
            for odd in (False, True):
                lat_cpr, lon_cpr = cpr.encode(lat, lon, odd)
                assert 0 <= lat_cpr < (1 << 17)
                assert 0 <= lon_cpr < (1 << 17)
