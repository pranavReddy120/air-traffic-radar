"""
test_airlines.py -- checks for the operator lookup.

Run with:
    pytest
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.airlines import airline_from_callsign


def test_known_airlines_resolve():
    assert airline_from_callsign("BAW117") == "British Airways"
    assert airline_from_callsign("VIR27X") == "Virgin Atlantic"
    assert airline_from_callsign("AAL701") == "American Airlines"


def test_registrations_are_not_airlines():
    """
    A private aircraft flies under its registration, e.g. "N512JK". The
    first three characters contain a digit, so it cannot be a designator.

    Without this check, a registration beginning with three letters could
    collide with a real airline code and paint a Cessna in Lufthansa
    colours.
    """
    assert airline_from_callsign("N512JK") is None
    assert airline_from_callsign("C6ABC") is None


def test_military_callsigns_are_not_airlines():
    """ZK035 is a UK military serial, not a flight number."""
    assert airline_from_callsign("ZK035") is None


def test_unknown_designator_returns_none():
    """
    A real airline we have simply not added yet. Returning None means the
    display falls back to a generic silhouette, which is correct. It must
    not crash and must not guess.
    """
    assert airline_from_callsign("XXX123") is None


def test_empty_and_short_input():
    assert airline_from_callsign("") is None
    assert airline_from_callsign("BAW") is None   # designator with no flight number


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It checks that real airline callsigns resolve, and that things which merely
# look like airline callsigns do not.
#
# The second half matters more than the first. Private and military aircraft
# are everywhere, and a lookup that confidently mislabels them is worse than
# one that admits it does not know.
# ===========================================================================
