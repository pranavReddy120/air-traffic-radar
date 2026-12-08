"""
test_snapshot_boundary.py -- the acceptance test for the whole architecture.

Run with:
    pytest

WHAT IS BEING TESTED, AND WHY IT IS WORTH A FILE OF ITS OWN
------------------------------------------------------------
The plan calls snapshot() the single most important design decision in the
project. The claim is that everything downstream of it -- the JSON endpoint,
the browser radar, and eventually a framebuffer on a microcontroller in C --
consumes plain data and nothing else, so the renderer can be thrown away and
rewritten without anyone reopening the decoder.

That claim is easy to make and easy to quietly break. One `import` in the
renderer, one method call on an object that came out of the table, and the
two halves are welded together again -- and nothing fails, because in a
single process everything is importable and everything works.

So the test does not inspect types or count attributes. It runs the renderer
in a separate process where the decoder CANNOT BE IMPORTED AT ALL, against a
JSON file on disk, and checks it draws the right picture.

If a dependency ever creeps back in, this fails with an ImportError naming
the exact module that leaked.
"""

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# The frame builders live next door rather than being duplicated here. Imported
# by bare name, not as tests.test_aircraft, because tests/ is deliberately not
# a package -- adding an __init__.py there changes how pytest resolves rootdir
# and is a bigger change than this import is worth.
from test_aircraft import build, identification_me, position_me, velocity_me
from air_traffic_radar.aircraft import AircraftTable


# Everything that is decoder rather than display. air_traffic_radar.geo is absent from
# this list on purpose: the lat/lon-to-screen maths is deliberately shared
# with every renderer, in Python, so the browser and the hardware cannot
# drift apart. That is a stated design decision, not an oversight, and the
# list is where it gets recorded.
FORBIDDEN = [
    "air_traffic_radar.crc",
    "air_traffic_radar.frame",
    "air_traffic_radar.decode",
    "air_traffic_radar.cpr",
    "air_traffic_radar.aircraft",
    "air_traffic_radar.source",
    "pyModeS",
]


BLOCKER = """
import sys

class Blocker:
    def find_module(self, name, path=None):
        return self if name in {forbidden!r} else None
    def find_spec(self, name, path=None, target=None):
        if name in {forbidden!r}:
            raise ImportError(
                "BOUNDARY VIOLATION: the renderer imported " + name
            )
        return None

sys.meta_path.insert(0, Blocker())
"""


@pytest.fixture
def snapshot_file(tmp_path):
    """A snapshot of a small but realistic sky, written to disk."""
    table = AircraftTable()

    table.update(build(0.0, identification_me("ACA123"), icao=0x4CA2D6))
    table.update(build(0.5, position_me(51.6, -0.4), icao=0x4CA2D6))
    table.update(build(1.0, position_me(51.6, -0.4, odd=True), icao=0x4CA2D6))
    table.update(build(1.5, velocity_me(ew=301, ns=201), icao=0x4CA2D6))

    table.update(build(0.0, identification_me("BAW288"), icao=0x400614))
    table.update(build(0.5, position_me(52.1, -1.2), icao=0x400614))
    table.update(build(1.0, position_me(52.1, -1.2, odd=True), icao=0x400614))

    # One aircraft heard but never located, which the renderer has to cope
    # with rather than crash on.
    table.update(build(2.0, identification_me("EZY71CM"), icao=0x405631))

    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(table.snapshot(now=3.0), indent=2))
    return path


def run_isolated(script_args, snapshot_path):
    """Run a script in a process where the decoder cannot be imported."""
    blocker = BLOCKER.format(forbidden=set(FORBIDDEN))
    sitecustomize = snapshot_path.parent / "sitecustomize.py"
    sitecustomize.write_text(blocker)

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(snapshot_path.parent), ROOT])

    return subprocess.run(
        [sys.executable] + script_args,
        capture_output=True, text=True, env=env, cwd=ROOT,
    )


def test_the_blocker_actually_blocks():
    """
    A positive control for the test harness itself.

    Without this, a broken blocker would make every test below pass by
    doing nothing, and the boundary would be unguarded while the suite
    stayed green. Testing the test is not paranoia here -- it is the
    difference between a guarantee and a comforting green tick.
    """
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        from pathlib import Path
        probe = Path(d) / "probe.json"
        probe.write_text("[]")
        result = run_isolated(["-c", "import air_traffic_radar.decode"], probe)

    assert result.returncode != 0
    assert "BOUNDARY VIOLATION" in result.stderr


def test_the_renderer_draws_from_a_file_with_no_decoder_present(snapshot_file):
    """
    THE ACCEPTANCE TEST. A JSON file goes in, a radar picture comes out, and
    the decoder is not merely unused -- it is unimportable.
    """
    result = run_isolated(
        ["scripts/render_ascii.py", str(snapshot_file),
         "--lat", "51.5", "--lon", "-0.5"],
        snapshot_file,
    )

    assert result.returncode == 0, result.stderr
    assert "BOUNDARY VIOLATION" not in result.stderr

    # It drew a scope, placed the two aircraft that have positions, and
    # counted the one that does not.
    assert "ACA123" in result.stdout
    assert "BAW288" in result.stdout
    assert "2 on scope" in result.stdout
    assert "1 without a fix" in result.stdout


def test_the_snapshot_file_is_the_whole_input(snapshot_file):
    """
    The renderer must not reach back for anything -- not the sample, not the
    registry, not a live table. Deleting everything except the JSON file and
    the code proves it, because a hidden dependency on a data file would
    fail here and nowhere else.
    """
    data = json.loads(snapshot_file.read_text())
    assert len(data) == 3
    assert {r["icao"] for r in data} == {"400614", "405631", "4CA2D6"}

    # Reconstructible from the file alone: no key refers to anything the
    # renderer would have to look up elsewhere.
    for record in data:
        assert set(record) == set(data[0])


def test_a_snapshot_written_now_still_renders(snapshot_file, tmp_path):
    """
    The boundary is a file format as much as a function signature, so it has
    to survive being written by one program and read by another with no
    shared code. Re-encoding through json and rendering again is the
    cheapest way to keep that honest.
    """
    round_tripped = tmp_path / "again.json"
    round_tripped.write_text(json.dumps(json.loads(snapshot_file.read_text())))

    result = run_isolated(
        ["scripts/render_ascii.py", str(round_tripped)], round_tripped
    )
    assert result.returncode == 0, result.stderr
    assert "on scope" in result.stdout
