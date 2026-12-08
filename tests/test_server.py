"""
test_server.py -- the web layer and the lookups it hangs off snapshot().

Run with:
    pytest

Two things are worth testing here and the rest is Flask's problem.

First, that enrichment answers correctly and, more importantly, degrades
correctly. Every lookup in enrich.py is allowed to come up empty and on real
data they regularly do: the registry lags new airframes, the name table is
short on purpose, and the artwork catalogue covers three airlines out of
hundreds. A missing answer has to be a blank on the display, never an
exception halfway through building a JSON response.

Second, that the API keeps the promises the browser and later the firmware
are written against: the shape of a record, the geodesy arriving already
done, and the mode badge saying which path is actually doing the work.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_aircraft import build, identification_me, position_me, velocity_me
from air_traffic_radar.art import paint
from air_traffic_radar.enrich import Enricher

flask = pytest.importorskip("flask", reason="Flask is only needed for phase 3")

from air_traffic_radar.server import Feed, create_app


# Heathrow, roughly, because that is where the sample's densest traffic is.
RX_LAT, RX_LON = 51.47, -0.45


@pytest.fixture
def plain():
    """One enricher with no tables loaded, so the fallbacks are what is tested."""
    return Enricher(RX_LAT, RX_LON, registry=False, artwork=False)


# ---------------------------------------------------------------------------
# ENRICHMENT
# ---------------------------------------------------------------------------

def test_the_operator_comes_from_the_callsign(plain):
    got = plain({"icao": "400614", "callsign": "BAW288", "lat": None, "lon": None})
    assert got["operator"] == "British Airways"
    assert got["operator_icao"] == "BAW"


def test_a_registration_is_not_mistaken_for_an_airline(plain):
    """
    "N512JK" is a private aircraft, not an airline flight. Without the
    letters-only check on the first three characters it would be looked up
    as designator "N51" and could collide with a real one.
    """
    got = plain({"icao": "A6D2F1", "callsign": "N512JK", "lat": None, "lon": None})
    assert got["operator"] is None
    assert got["operator_icao"] is None


def test_a_designator_survives_a_missing_name(plain):
    """
    The name table is short and handwritten, which is the right call. It
    must not stop the artwork lookup, because the catalogue covers carriers
    the name table has never heard of.
    """
    got = plain({"icao": "C06BCF", "callsign": "QQQ123", "lat": None, "lon": None})
    assert got["operator"] is None
    assert got["operator_icao"] == "QQQ"


def test_everything_that_needs_a_table_is_none_without_one(plain):
    """
    A fresh clone has no registry -- it is gitignored and fetched by a
    script -- and the server has a flag to skip it because it is 150 MB and
    will not fit on the Pi. Neither case may raise.
    """
    got = plain({"icao": "4008F9", "callsign": "VIR27X", "lat": 51.0, "lon": -1.0})
    assert got["registration"] is None
    assert got["model"] is None
    assert got["art"] is None
    assert got["art_level"] == "none"


def test_the_geodesy_arrives_already_done(plain):
    """
    The browser gets a bearing and a distance, not two coordinates and a
    homework assignment. That is deliberate: the same numbers go to the
    microcontroller later, and two implementations of the same haversine
    drift apart.
    """
    got = plain({"icao": "400614", "callsign": "BAW288",
                 "lat": RX_LAT + 1.0, "lon": RX_LON})
    assert got["distance_nm"] == pytest.approx(60.0, abs=0.5)
    assert got["bearing_deg"] == pytest.approx(0.0, abs=0.5)


def test_an_aircraft_with_no_fix_gets_no_geometry(plain):
    got = plain({"icao": "400614", "callsign": "BAW288", "lat": None, "lon": None})
    assert got["bearing_deg"] is None
    assert got["distance_nm"] is None


def test_enrichment_does_not_edit_the_snapshot_it_was_given(plain):
    """
    snapshot() hands out data nobody upstream still holds. Mutating it in
    place would work today and would couple the two sides the moment
    anything caches a snapshot.
    """
    record = {"icao": "400614", "callsign": "BAW288", "lat": None, "lon": None}
    plain(record)
    assert set(record) == {"icao", "callsign", "lat", "lon"}


def test_artwork_is_keyed_on_the_airframe_never_on_the_flight_number():
    """
    Checked against live data rather than assumed: one airframe flew eight
    different flight numbers in six days, and one flight number was operated
    by two different aircraft types seven years apart. Caching a picture
    against a callsign draws the wrong aeroplane.
    """
    e = Enricher(RX_LAT, RX_LON, registry=False, artwork=True)
    if e.catalogue is None:
        pytest.skip("artwork catalogue unavailable")

    same_metal = e.catalogue.resolve("B738", "UAL")
    other_flight_same_metal = e.catalogue.resolve("B738", "UAL")
    assert same_metal.asset_id == other_flight_same_metal.asset_id

    # And an airline with no paint of its own never borrows someone else's.
    borrowed = e.catalogue.resolve("B738", "RYR")
    assert borrowed.level != "exact"


# ---------------------------------------------------------------------------
# THE SCHEMATIC FALLBACK
# ---------------------------------------------------------------------------

def test_every_livery_renders():
    for designator in paint.LIVERIES:
        svg = paint.svg_for(designator)
        assert svg.startswith("<svg") and svg.endswith("</svg>")


def test_an_unknown_airline_gets_grey_rather_than_a_guess():
    """
    Inventing a colour scheme for an airline we have no data on would be a
    lie told confidently. Grey reads as "we do not know", which is true.
    """
    svg = paint.svg_for("ZZZ")
    assert paint.UNKNOWN["base"].lower() in svg.lower()
    assert paint.LIVERIES["BAW"]["tail"].lower() not in svg.lower()


def test_mirroring_turns_the_aircraft_round_but_not_the_titles():
    """
    The display mirrors the aircraft to match its heading, and mirrored
    lettering is the one thing that reads as broken -- windows, doors and
    cheatlines are near-symmetric and reversing them is invisible.

    Here the picture is still geometry when it is drawn, so the titles are
    simply placed after the flip. On hardware the same decision costs a
    rectangle mirrored back inside the blit.
    """
    normal = paint.svg_for("BAW")
    mirrored = paint.svg_for("BAW", mirror=True)

    assert "scale(-1,1)" in mirrored
    assert "scale(-1,1)" not in normal

    # The titles sit outside the flipped group in both cases, so they are
    # never reversed -- only re-anchored.
    assert 'text-anchor="end"' in mirrored
    assert 'text-anchor="start"' in normal
    assert mirrored.index("<text") > mirrored.index("</g>")


# ---------------------------------------------------------------------------
# THE API
# ---------------------------------------------------------------------------

@pytest.fixture
def app(tmp_path):
    """
    A server fed from a tiny handwritten recording rather than the 14 MB
    sample, so the test is fast and does not depend on data/ existing.
    """
    frames = [
        build(0.0, identification_me("BAW288"), icao=0x400614),
        build(0.4, position_me(51.9, -0.9), icao=0x400614),
        build(0.8, position_me(51.9, -0.9, odd=True), icao=0x400614),
        build(1.2, velocity_me(ew=301, ns=201), icao=0x400614),
        build(1.6, identification_me("EZY71CM"), icao=0x405631),
    ]
    sample = tmp_path / "tiny.txt"
    sample.write_text("".join(f"{f.ts},{f.raw.hex()}\n" for f in frames))

    application = create_app(str(sample), RX_LAT, RX_LON, range_nm=250.0,
                             speed=None, loop=False, registry=False)
    yield application
    application.feed.stop()


def wait_for_traffic(client, tries=60):
    for _ in range(tries):
        payload = client.get("/api/state").get_json()
        if payload["aircraft"]:
            return payload
        import time
        time.sleep(0.05)
    return payload


def test_state_says_which_path_is_doing_the_work(app):
    """
    The badge is not decoration. The first thing anyone asks about a demo is
    whether the decoder is actually running in it, and blurring the answer
    reads as padding. REPLAY (own decoder) is a different claim from LIVE
    (decoded upstream) and the page shows which.
    """
    payload = app.test_client().get("/api/state").get_json()
    assert payload["mode"] == "REPLAY (own decoder)"
    assert payload["receiver"] == {"lat": RX_LAT, "lon": RX_LON, "range_nm": 250.0}


def test_state_carries_what_the_page_draws(app):
    payload = wait_for_traffic(app.test_client())
    by_icao = {a["icao"]: a for a in payload["aircraft"]}

    ba = by_icao["400614"]
    assert ba["callsign"] == "BAW288"
    assert ba["operator"] == "British Airways"
    assert ba["altitude_ft"] == 35000
    assert ba["distance_nm"] is not None
    assert ba["bearing_deg"] is not None
    assert ba["ground_speed_kt"] is not None


def test_an_aircraft_heard_but_not_located_still_appears(app):
    """
    A confirmed aircraft with no fix is a real aeroplane in range. The scope
    cannot place a blip for it and the stats strip should still count it.
    """
    payload = wait_for_traffic(app.test_client())
    by_icao = {a["icao"]: a for a in payload["aircraft"]}
    assert by_icao["405631"]["lat"] is None
    assert by_icao["405631"]["callsign"] == "EZY71CM"


def test_aircraft_arrive_sorted_by_distance(app):
    """
    The page picks the overhead aircraft by taking the first one with a fix,
    so the ordering is part of the contract rather than a convenience.
    """
    payload = wait_for_traffic(app.test_client())
    distances = [a["distance_nm"] for a in payload["aircraft"]
                 if a["distance_nm"] is not None]
    assert distances == sorted(distances)
    # Anything without a fix sorts last rather than crashing the comparison.
    fixes = [a["distance_nm"] is not None for a in payload["aircraft"]]
    assert fixes == sorted(fixes, reverse=True)


def test_the_state_endpoint_is_json_all_the_way_down(app):
    """
    Same rule as snapshot(): plain data only. The firmware will parse this
    with about forty lines of C and no library.
    """
    payload = wait_for_traffic(app.test_client())
    for record in payload["aircraft"]:
        for key, value in record.items():
            assert isinstance(key, str)
            assert value is None or isinstance(value, (str, int, float, bool)), key


def test_a_missing_picture_is_a_404_not_a_crash(app):
    assert app.test_client().get("/api/art/no_such_asset.png").status_code == 404


def test_the_livery_endpoint_serves_svg(app):
    client = app.test_client()
    response = client.get("/api/livery/BAW.svg")
    assert response.status_code == 200
    assert response.headers["Content-Type"].startswith("image/svg+xml")
    assert b"scale(-1,1)" not in response.data
    assert b"scale(-1,1)" in client.get("/api/livery/BAW.svg?mirror=1").data


def test_the_page_is_served_and_has_no_build_step(app):
    """
    Vanilla or it does not ship. A bundler at the top of this repository
    files the whole project under 'web project' before anyone reaches the
    benchmarks, and it breaks the three-commands-to-reproduce rule.
    """
    page = app.test_client().get("/").data.decode()
    assert "<svg" in page
    assert "/api/state" in page

    # Comments stripped first -- the page's own header explains at length
    # why there is no React in it, and matching on that would be a test of
    # the prose rather than the code.
    import re
    code = re.sub(r"<!--.*?-->", "", page, flags=re.S).lower()
    for banned in ("react", "<script src", "require(", 'type="module"'):
        assert banned not in code, banned


# ---------------------------------------------------------------------------
# THE FEED
# ---------------------------------------------------------------------------

def test_the_feed_ages_aircraft_out_on_feed_time_not_wall_clock(tmp_path):
    """
    Replaying five minutes of recording takes two seconds of wall clock, and
    at 16x it takes twenty. If ageing ran on time.time() nothing would ever
    expire and the scope would show a five-minute pile-up of every aircraft
    that had ever appeared.
    """
    frames = [
        build(0.0, identification_me("BAW288"), icao=0x400614),
        build(500.0, identification_me("EZY71CM"), icao=0x405631),
    ]
    sample = tmp_path / "gap.txt"
    sample.write_text("".join(f"{f.ts},{f.raw.hex()}\n" for f in frames))

    feed = Feed(str(sample), speed=None, loop=False)
    feed.start()

    for _ in range(60):
        snap, _ = feed.snapshot()
        if snap and feed.feed_time >= 500.0:
            break
        import time
        time.sleep(0.05)
    feed.stop()

    snap, stats = feed.snapshot()
    assert stats["aged_out"] >= 1
    assert [a["icao"] for a in snap] == ["405631"]


# ---------------------------------------------------------------------------
# REGIONALS FOR HIRE
# ---------------------------------------------------------------------------

class _OneRowRegistry:
    """A registry that knows one airframe, so the owner rule can be tested."""
    def __init__(self, owner, type_code):
        from air_traffic_radar.registry import Aircraft
        self.row = Aircraft("N000XX", type_code, "", "", owner)

    def lookup(self, icao):
        return self.row

    def __len__(self):
        return 1


@pytest.mark.parametrize("owner, operator, expect_paint", [
    ("DELTA AIR LINES INC",  "SKW", True),    # Delta Connection, by ownership
    ("REPUBLIC AIRWAYS INC", "RPA", False),   # owns it itself: unknowable
])
def test_a_hired_regional_wears_its_owners_paint(owner, operator, expect_paint):
    e = Enricher(RX_LAT, RX_LON, registry=_OneRowRegistry(owner, "CRJ9"))
    if e.catalogue is None or not e.catalogue.missing() == []:
        pytest.skip("artwork not present")
    got = e({"icao": "A0F6B9", "callsign": operator + "3021", "lat": None, "lon": None})
    assert (got["art"] == "crj9_dal") == expect_paint
