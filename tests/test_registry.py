"""
test_registry.py -- checks for the two registry backends.

The in-memory dict (Registry) and the on-disk index (SqliteRegistry) must
give the same answer for every address, because the server picks between
them by what files happen to exist. These tests build both from one tiny
hand-written CSV, so they run on a fresh clone with no download.

Run with:
    pytest
"""

import gzip
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.enrich import Enricher
from air_traffic_radar.registry import Registry, SqliteRegistry, open_registry
from tools.build_registry_db import build


ROWS = [
    "4008F9;G-VROM;B744;00;;;;",
    "A2F948;N291AY;A332;00;AIRBUS A-330-200;2014;BANK OF UTAH TRUSTEE;",
    "not-hex;X;Y;00;;;;",                 # bad address: skipped
    "43C566;ZK035;HAWK",                  # too few fields: skipped
    ";NOICAO;C172;00;;;;",                # blank address: skipped
    "c0ffee;C-GABC;dh8d;00;Dash 8 Q400;;Café Air;",  # lower-case hex, accent
    "4008F9;G-VROM;B744;00;BOEING 747-400;1998;VIRGIN;",  # duplicate: last wins
]


@pytest.fixture
def files(tmp_path):
    csv_path = tmp_path / "aircraft.csv.gz"
    with gzip.open(csv_path, "wt", encoding="utf-8") as f:
        f.write("\n".join(ROWS) + "\n")
    db_path = tmp_path / "aircraft.sqlite"
    build(str(csv_path), str(db_path))
    return str(csv_path), str(db_path)


def test_builder_keeps_only_valid_rows(files):
    _, db_path = files
    assert len(SqliteRegistry(db_path)) == 3


def test_backends_agree_on_every_address(files):
    csv_path, db_path = files
    mem, disk = Registry(csv_path), SqliteRegistry(db_path)
    assert len(mem) == len(disk)
    for icao in list(mem.by_icao) + [0x000001, 0xFFFFFF]:
        assert mem.lookup(icao) == disk.lookup(icao)


def test_lookup_fields(files):
    _, db_path = files
    reg = SqliteRegistry(db_path)

    ac = reg.lookup(0x4008F9)
    assert (ac.registration, ac.type_code, ac.year) == ("G-VROM", "B744", "1998")
    assert ac.label() == "BOEING 747-400"   # the duplicate's later row won

    ac = reg.lookup(0xC0FFEE)
    assert ac.owner == "Café Air"           # UTF-8 survives the round trip


def test_unknown_address_is_none_not_error(files):
    _, db_path = files
    reg = SqliteRegistry(db_path)
    assert reg.lookup(0x123456) is None
    assert reg.lookup(0x123456) is None     # and a cached miss stays a miss


def test_missing_index_raises_instead_of_creating_one(tmp_path):
    """
    sqlite3.connect would quietly create an empty file and every lookup
    would miss. The registry must fail the way a missing CSV does, so the
    Enricher's "registry unavailable" path catches it.
    """
    path = tmp_path / "nope.sqlite"
    with pytest.raises(FileNotFoundError):
        SqliteRegistry(str(path))
    assert not path.exists()


def test_open_registry_prefers_the_index(files, tmp_path):
    csv_path, db_path = files
    assert isinstance(open_registry(db_path, csv_path), SqliteRegistry)
    assert isinstance(open_registry(str(tmp_path / "none.sqlite"), csv_path),
                      Registry)


def test_lookups_from_many_threads(files):
    """Flask serves each request on its own thread; they share one registry."""
    _, db_path = files
    reg = SqliteRegistry(db_path, cache_size=0)   # every call hits SQLite
    errors = []

    def worker():
        try:
            for _ in range(200):
                assert reg.lookup(0xA2F948).registration == "N291AY"
                assert reg.lookup(0x111111) is None
        except Exception as exc:   # surface it in the main thread
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_enricher_uses_the_index(files):
    _, db_path = files
    e = Enricher(51.0, 1.0, registry=SqliteRegistry(db_path), artwork=False)
    out = e({"icao": "A2F948", "callsign": "BAW117", "lat": None, "lon": None})
    assert out["registration"] == "N291AY"
    assert out["type_code"] == "A332"
    assert out["model"] == "AIRBUS A-330-200"
