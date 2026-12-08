"""
test_live.py -- the live receiver source, without a receiver.

Run with:
    pytest

A real readsb is not needed to test the part that is ours: parsing its raw
text, surviving the lines that are not frames, and coming back after the
connection drops. A socket on localhost that says a few lines and hangs up
stands in for the Pi.
"""

import os
import socket
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar import source

# KLM1023's identification message: the worked example in every ADS-B
# reference, with a valid checksum.
KLM = "8D4840D6202CC371C32CE0576098"


# ---------------------------------------------------------------------------
# THE TEXT FORMAT
# ---------------------------------------------------------------------------

def test_a_plain_frame_is_unwrapped():
    assert source.parse_avr(f"*{KLM};\r\n") == KLM


def test_a_timestamped_frame_loses_its_timestamp():
    assert source.parse_avr(f"@0000A1B2C3D4{KLM};") == KLM


def test_a_short_frame_comes_through():
    assert source.parse_avr("*5DC061BBB165A0;") == "5DC061BBB165A0"


@pytest.mark.parametrize("line", ["", ";", "*;", "hello", f"*{KLM}", f"<{KLM};"])
def test_anything_else_is_not_a_frame(line):
    assert not source.parse_avr(line)


@pytest.mark.parametrize("spec, expected", [
    ("skybox.local", ("skybox.local", 30002)),
    ("skybox.local:30005", ("skybox.local", 30005)),
    ("localhost:1", ("localhost", 1)),
])
def test_host_and_port(spec, expected):
    assert source.parse_hostport(spec) == expected


# ---------------------------------------------------------------------------
# THE SOCKET
# ---------------------------------------------------------------------------

def _fake_readsb(lines_per_connection):
    """
    A one-port server that sends each batch of lines on its own connection
    and then hangs up, the way readsb does when it restarts.
    """
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]

    def run():
        for batch in lines_per_connection:
            conn, _ = server.accept()
            with conn:
                conn.sendall("".join(batch).encode("ascii"))
        server.close()

    threading.Thread(target=run, daemon=True).start()
    return port


def test_frames_arrive_and_junk_is_skipped():
    port = _fake_readsb([[f"*{KLM};\n", "garbage\n", "*5DC061BBB165A0;\n"]])
    frames = source.live("127.0.0.1", port)
    first, second = next(frames), next(frames)
    assert first.icao_hex() == "4840D6"
    assert first.df == 17
    assert second.df == 11


def test_a_dropped_connection_is_retried():
    port = _fake_readsb([[f"*{KLM};\n"], [f"*{KLM};\n"]])
    frames = source.live("127.0.0.1", port, retry=0.05)
    assert next(frames).icao_hex() == "4840D6"
    # The server hung up after one line. Getting a second frame means live()
    # noticed, waited, reconnected and carried on.
    assert next(frames).icao_hex() == "4840D6"


def test_nothing_listening_is_not_fatal(caplog):
    """A Pi that is still booting: keep trying, don't raise."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()   # now nothing listens there

    frames = source.live("127.0.0.1", port, retry=0.01)
    result = {}

    def pull():
        try:
            next(frames)
        except Exception as exc:   # pragma: no cover - the failure we test for
            result["error"] = exc

    t = threading.Thread(target=pull, daemon=True)
    t.start()
    t.join(0.3)
    assert t.is_alive(), "live() gave up instead of retrying"
    assert "error" not in result


# ---------------------------------------------------------------------------
# THE SERVER, LIVE
# ---------------------------------------------------------------------------

def test_the_server_says_live_and_shows_the_aircraft():
    pytest.importorskip("flask")
    import time
    from air_traffic_radar.server import create_app

    port = _fake_readsb([[f"*{KLM};\n"]])
    app = create_app(None, 43.47, -80.54, registry=False,
                     live=("127.0.0.1", port))
    client = app.test_client()

    for _ in range(50):
        payload = client.get("/api/state").get_json()
        if payload["aircraft"]:
            break
        time.sleep(0.02)

    assert payload["mode"] == "LIVE (own decoder)"
    assert payload["source"] == f"127.0.0.1:{port}"
    assert payload["aircraft"][0]["callsign"] == "KLM1023"
    app.feed.stop()


# ---------------------------------------------------------------------------
# THE SIGHTINGS LOG
# ---------------------------------------------------------------------------

def test_a_visit_is_written_once_when_the_aircraft_ages_out(tmp_path):
    import csv
    from air_traffic_radar.aircraft import AircraftTable
    from air_traffic_radar.enrich import Enricher
    from air_traffic_radar.frame import parse_frame
    from air_traffic_radar.sightings import SightingLog

    log = SightingLog(str(tmp_path), Enricher(43.47, -80.54, registry=False, artwork=False))
    table = AircraftTable()
    table.update(parse_frame(1000.0, KLM))
    log.observe(table)

    table.prune(1030.0, on_drop=log.drop)   # still live: nothing written
    assert log.written == 0
    table.prune(1100.0, on_drop=log.drop)   # 100 s of silence: gone
    assert log.written == 1

    (path,) = tmp_path.iterdir()
    (row,) = csv.DictReader(open(path))
    assert row["icao"] == "4840D6"
    assert row["callsign"] == "KLM1023"
    assert row["operator"] == "KLM Royal Dutch Airlines" or row["operator_icao"] == "KLM"
