"""
test_assets.py -- the picture catalogue resolves correctly.

The behaviour worth pinning down is the generalisation (many type codes,
one picture) and the fallback chain (never fail, degrade instead).
"""

import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from air_traffic_radar.art import assets


def test_manifest_loads():
    c = assets.catalogue()
    assert c.assets and c.families


def test_no_type_code_in_two_families():
    # Catalogue.__init__ raises on a duplicate, so simply constructing it is
    # the test. This caught a real mistake: E75L pasted into the 737 list.
    assets.Catalogue()


# The artwork is gitignored: the sources are used under personal
# non-commercial terms and are not ours to redistribute. So a fresh clone has
# the catalogue and no pictures, and the two tests that check the catalogue
# against the filesystem have to skip rather than fail. They still do their
# real job on a working tree that has the art -- which is where a missing or
# unclaimed file actually gets introduced.
HAVE_ART = any(
    name.endswith(".png")
    for _, _, names in os.walk(assets.IMAGE_DIR) for name in names)

needs_art = pytest.mark.skipif(
    not HAVE_ART, reason="artwork is gitignored; put the pictures in aircraft/")


@needs_art
def test_every_catalogued_png_exists():
    assert assets.catalogue().missing() == []


@needs_art
def test_no_unclaimed_pngs():
    assert assets.catalogue().orphans() == []


@needs_art
def test_variants_share_one_picture():
    # The whole point of families: four 737 codes, one WestJet picture.
    ids = {assets.resolve(t, "WJA").asset_id
           for t in ("B737", "B738", "B739", "B38M")}
    assert ids == {"b738_wja"}


@needs_art
def test_an_airline_with_no_art_for_a_family_gets_nothing_not_someone_elses():
    # WestJet flies no Embraer. It must not borrow United's.
    assert assets.resolve("E75L", "WJA").asset_id != "e75l_ual"


@needs_art
def test_a320_family_generalises():
    """One A319 drawing answers every A320-family code United flies."""
    assert assets.resolve("A320", "UAL").asset_id == "a319_ual"
    assert assets.resolve("A20N", "UAL").asset_id == "a319_ual"


@needs_art
def test_a_specialisation_does_not_break_the_family_fallback():
    """
    Air Canada has separate A320 and A321 art. A321 and A21N go to the long
    one; everything else in the family still falls through to the short one.
    """
    assert assets.resolve("A321", "ACA").asset_id == "a321_aca"
    assert assets.resolve("A21N", "ACA").asset_id == "a321_aca"
    assert assets.resolve("A319", "ACA").asset_id == "a320_aca"
    assert assets.resolve("A320", "ACA").asset_id == "a320_aca"


def test_unknown_airline_does_not_borrow_someone_elses_paint():
    # Ryanair must never be drawn in Southwest colours just because both
    # fly 737s. Without a generic it falls through to nothing.
    m = assets.resolve("B738", "RYR")
    assert m.asset_id != "b738_swa"
    assert m.level in ("family", "shape", "none")


def test_unknown_type_is_safe():
    for typ, op in (("C172", None), (None, None), ("", "ZZZ"), ("B738", None)):
        m = assets.resolve(typ, op)
        assert m.level in ("family", "shape", "none") or m.exact


@needs_art
def test_case_and_whitespace_tolerated():
    assert assets.resolve(" b38m ", "aca").asset_id == "b38m_aca"


def test_every_asset_records_its_licence():
    """
    Runs without the art, deliberately. The manifest is tracked and the licence
    field is the only record of where a picture came from, so it has to be
    checked on a clone that has no pictures at all.
    """
    for asset_id, spec in assets.catalogue().assets.items():
        assert spec.get("source", {}).get("licence"), asset_id


def test_no_two_assets_are_the_default_for_one_airline_and_family():
    """
    Constructing the catalogue raises on a collision, so this is really a
    regression guard for the A320/A321 case: both are family "a320", and
    before assets could claim specific type codes one silently overwrote the
    other and half the Air Canada narrowbodies drew the wrong length.
    """
    assets.Catalogue()


def test_a_claimed_type_beats_the_family_default():
    c = assets.Catalogue()
    if ("A321", "ACA") not in c.by_type_operator:
        pytest.skip("no per-type claim in the manifest to exercise")
    assert c.by_type_operator[("A321", "ACA")] != c.by_family_operator[("a320", "ACA")]


# ---------------------------------------------------------------------------
# REAL TRAFFIC
# ---------------------------------------------------------------------------
#
# Each case is an aircraft heard from the window box on 2026-10-14, with the
# type its ICAO address looks up to in the registry. The picture it gets is
# what the overhead panel showed, checked by eye against Flightradar24.

@needs_art
@pytest.mark.parametrize("flight, type_code, operator, expected", [
    ("ACA711",  "BCS3", "ACA", "AirCanada/AC_A220.png"),
    ("ACA418",  "A321", "ACA", "AirCanada/AC_A321.png"),
    ("ACA821",  "B77W", "ACA", "AirCanada/AC_B777.png"),
    ("JZA260",  "E75S", "JZA", "AirCanada/AC_E75.png"),   # Air Canada Express
    ("WJA2775", "B38M", "WJA", "WestJet/WJ_B737.png"),
    ("PTR2635", "DH8D", "PTR", "Porter/PTR_DH8.png"),
    ("POE120",  "E295", "POE", "Porter/PTR_E195.png"),  # Porter's jets file as POE
    ("EDV4680", "CRJ9", "EDV", "Delta/DAL_CRJ900.png"), # Delta Connection only
    ("DAL2477", "BCS3", "DAL", "Delta/DAL_A220.png"),
    ("ROU1874", "B38M", "ROU", "AirCanada/AC_B737.png"),  # Rouge MAXes wear mainline paint
    ("ROU2055", "A321", "ROU", "AirCanada/ACR_A321.png"),
    ("RPA3509", "E75L", "RPA", None),   # flies for three majors: ambiguous
])
def test_real_flights_get_the_right_picture(flight, type_code, operator, expected):
    cat = assets.catalogue()
    hit = cat.resolve(type_code, operator)
    got = cat.assets[hit.asset_id]["file"] if hit.path else None
    assert got == expected, flight


@needs_art
def test_a_regional_partner_wears_mainline_paint():
    """Jazz and Encore fly as Air Canada Express and WestJet Encore."""
    assert assets.resolve("DH8D", "JZA").asset_id == "dh8d_aca"
    assert assets.resolve("DH8D", "WEN").asset_id == "dh8d_wja"
