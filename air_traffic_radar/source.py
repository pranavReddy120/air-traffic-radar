"""
source.py -- where frames come from, and the one thing they need on the way in.

THE INTERFACE
-------------
Everything downstream consumes an iterator of Frames and does not care where
they came from. That is the whole point: swapping a recorded file for a radio
on a USB port is a change in this file and nowhere else.

    replay(path)              recorded frames from disk        phase 1
    replay(path, speed=1.0)   the same, paced as it happened   phase 1
    live(host, port)          a live receiver over TCP         phase 4

All three exist. The third is a socket instead of a file handle and about
twenty lines of actual work, which is exactly why the interface was here from
day one. It speaks readsb's raw text output (port 30002, one `*HEX;` per
line) rather than the binary Beast format: the same hex the sample holds, so
parse_frame does not change at all.

THE THING THEY NEED ON THE WAY IN
---------------------------------
The sample turns out not to be one receiver. It is a merged feed from a
network of them. Of its 304,131 lines, 169,867 carry a distinct message and
134,264 are a repeat -- 44% of the file. Most of those repeats arrive within
a few tens of milliseconds of each other, which is the same broadcast heard
by two ground stations; the rest are genuine re-transmissions minutes apart
and must be kept. Suppressing only the first kind removes 63,846 lines, 21%
of the feed.

That is not a flaw in the data, it is what the data IS -- and it is the same
shape as the A/B line arbitration a market data feed handler does, where the
exchange sends every message down two independent multicast groups and you
take whichever copy arrives first. Worth saying out loud, because it is the
closest structural parallel in the project to the job this is meant to
resemble.

Duplicates matter here for one specific reason. Every receiver stamps
arrival time on its own clock, and those clocks are not synchronised with
each other to better than a few hundred milliseconds. So two copies of one
transmission can be stamped a quarter second apart, and two DIFFERENT
transmissions relayed by two different stations can arrive stamped in the
wrong order. Downstream, anything that divides a distance by a time
difference then sees an aircraft that appears to have jumped.
"""

import logging
import os
import socket
import time

from .frame import parse_frame

log = logging.getLogger(__name__)


# How long two identical messages may be apart and still be treated as the
# same transmission heard twice.
#
# Measured rather than picked. Across the sample's 49,623 clean position
# messages there are 6,045 exact repeats, and the gap between them splits
# cleanly in two:
#
#     within 0.05s   5,541     <- the same broadcast, heard twice
#     within 0.50s   5,932
#     within 2.00s   6,005
#     within 30.0s   6,045     <- genuinely re-sent, much later
#
# The median gap is 17 milliseconds and 90% land inside 47. Everything past
# about half a second is a real repeat transmission, which for a position
# message means an aircraft that has not moved 5 metres -- on the ground, or
# holding. Half a second sits in the flat part of that curve, so the exact
# value does not matter much, which is the sign of a well-chosen threshold.
DEDUPE_WINDOW = 0.5


class Deduplicator:
    """
    Suppress the same transmission reported by more than one receiver.

    Keyed on the raw bytes, which is safe: a Mode S message carries a 24-bit
    CRC, so two different transmissions colliding on all 112 bits is not a
    thing that happens. Identical bytes inside half a second is the same
    broadcast, heard twice.

    WHY NOT JUST KEEP A SET OF EVERYTHING SEEN
    ------------------------------------------
    Because it never stops growing, and this has to run for weeks on a Pi
    Zero. Aircraft legitimately repeat messages -- one message in the sample
    appears 377 times over three minutes -- so a permanent set would also be
    wrong, not just large.

    Instead the table is swept on a timer, dropping anything older than the
    window. Sweeping costs one pass over a table holding half a second of
    traffic, which is a few hundred entries, once a second.
    """

    def __init__(self, window: float = DEDUPE_WINDOW):
        self.window = window
        self._seen: dict[bytes, float] = {}
        self._last_sweep = 0.0
        self.suppressed = 0
        self.passed = 0

    def accept(self, ts: float, raw: bytes) -> bool:
        """True if this is the first sighting. False if it is a repeat."""
        previous = self._seen.get(raw)
        self._seen[raw] = ts

        if ts - self._last_sweep >= self.window:
            self._sweep(ts)

        if previous is not None and ts - previous <= self.window:
            self.suppressed += 1
            return False

        self.passed += 1
        return True

    def _sweep(self, now: float):
        cutoff = now - self.window
        # Rebuilt rather than deleted key by key. At these sizes rebuilding
        # is faster than mutating, and it cannot trip over modifying a dict
        # while iterating it.
        self._seen = {k: v for k, v in self._seen.items() if v > cutoff}
        self._last_sweep = now


def replay(path: str, speed: float | None = None,
           deduper: "Deduplicator | None" = None, repair: bool = False):
    """
    Yield Frames from a flattened sample file.

    speed=None   as fast as the disk allows. What the reports and the
                 benchmarks use, because a benchmark that sleeps is not
                 measuring anything.

    speed=1.0    paced to the timestamps in the file, so the decoder runs
                 in real time with aircraft appearing, moving and ageing
                 out exactly as they did that afternoon. About fifteen
                 lines, and it makes the demo indistinguishable from a live
                 feed while staying perfectly reproducible -- anyone who
                 clones the repo sees the same planes.

    deduper   pass a Deduplicator to suppress the same transmission
              reported by more than one ground station. None means take
              the feed as it is.

              The caller constructs it rather than this function, so the
              caller still holds it afterwards and can read its counters.
              A generator that yields frames cannot also return a tally,
              and stashing one on the function object would break the
              moment two feeds ran at once.

    repair    attempt to undo a single-bit error on messages that fail
              their parity check. Off by default, because a repaired frame
              is a claim rather than an observation and a caller should have
              to ask for it. Frames that were repaired carry the bit index
              in Frame.repaired, so nothing downstream has to take them on
              trust.

    Lines that do not parse are skipped silently. Counting them is the
    caller's job if the caller cares.
    """
    started_wall = None
    started_feed = None

    with open(path) as f:
        for line in f:
            ts_str, _, hex_str = line.strip().partition(",")
            if not hex_str:
                continue

            try:
                ts = float(ts_str)
            except ValueError:
                continue

            frame = parse_frame(ts, hex_str, repair=repair)
            if frame is None:
                continue

            if deduper is not None and not deduper.accept(ts, frame.raw):
                continue

            if speed:
                if started_wall is None:
                    started_wall = time.monotonic()
                    started_feed = ts
                # Where this frame should land on the wall clock, versus
                # where we actually are. Sleeping the difference keeps the
                # replay locked to the recording rather than drifting, which
                # is what sleeping a fixed gap per message would do.
                due = (ts - started_feed) / speed
                behind = due - (time.monotonic() - started_wall)
                if behind > 0:
                    time.sleep(behind)

            yield frame


# How long a live connection may go without a single line before it is
# presumed dead. Not about traffic: a Wi-Fi drop can leave a TCP socket that
# never errors and never delivers, and readline() would wait on it forever.
# Near Pearson the feed never pauses for a second; a 3 a.m. sky over Waterloo
# might go quiet for a minute, and reconnecting then costs nothing. Learned
# the hard way: at 120 s, unplugging the Pi left the radar blank for two
# minutes after it was back, because a pulled plug sends no goodbye.
LIVE_IDLE_TIMEOUT = 30.0
LIVE_RETRY_SECONDS = 2.0


def parse_avr(line: str) -> str | None:
    """
    The hex out of one line of readsb's raw output, or None.

        *8D4840D6202CC371C32CE0576098;      a frame
        @0000A1B2C3D48D4840D6...;           the same, with a 12-hex-digit
                                            receiver timestamp in front

    The timestamp is the receiver's 12 MHz sample clock, not time of day,
    so it is dropped rather than converted: arrival time on our own clock
    is what the ageing logic wants anyway.
    """
    line = line.strip()
    if len(line) < 3 or not line.endswith(";"):
        return None
    if line[0] == "*":
        return line[1:-1]
    if line[0] == "@":
        return line[13:-1]
    return None


def live(host: str, port: int = 30002, deduper: "Deduplicator | None" = None,
         repair: bool = False, idle_timeout: float = LIVE_IDLE_TIMEOUT,
         retry: float = LIVE_RETRY_SECONDS):
    """
    Yield Frames from a live receiver, forever.

    host, port   a readsb (or dump1090) raw output port, 30002 by default.

    deduper   None by default, unlike the sample's callers, and on purpose.
              The Deduplicator exists because the sample merges many ground
              stations, so one broadcast arrives several times. One receiver
              has no such copies. What it does have is identical short
              replies -- an aircraft answers each radar interrogation with
              the same bytes, often within half a second -- and those are
              separate transmissions, not echoes. Measured on the first live
              capture: 97% of what the deduper dropped were DF0/4/11 replies.

    repair    readsb has already corrected and filtered everything it
              forwards, so on a live feed this finds nothing to do. Left as
              an option so the call looks like replay()'s.

    Timestamps are arrival time on this machine's clock. There is no other
    clock to use, and it is the one ageing should run on.

    Never returns. A dropped connection, a Pi that reboots, a Wi-Fi blip --
    each is logged and retried every `retry` seconds, because a desk radar
    that dies the first time the router hiccups is not a desk radar.
    """
    while True:
        try:
            with socket.create_connection((host, port), timeout=10) as sock:
                sock.settimeout(idle_timeout)
                log.info("connected to %s:%d", host, port)
                for line in sock.makefile("r", encoding="ascii", errors="replace"):
                    hex_str = parse_avr(line)
                    if hex_str is None:
                        continue
                    ts = time.time()
                    frame = parse_frame(ts, hex_str, repair=repair)
                    if frame is None:
                        continue
                    if deduper is not None and not deduper.accept(ts, frame.raw):
                        continue
                    yield frame
            # A clean EOF: readsb closed the connection, usually a restart.
            log.warning("%s:%d closed the connection", host, port)
        except OSError as exc:
            # Covers refused, unreachable, reset, and the idle timeout above
            # (socket.timeout is an OSError).
            log.warning("%s:%d unavailable (%s); retrying in %.0fs",
                        host, port, exc, retry)
        time.sleep(retry)


def parse_hostport(spec: str, default_port: int = 30002) -> tuple[str, int]:
    """"skybox.local" or "skybox.local:30002" -> (host, port)."""
    host, sep, port = spec.rpartition(":")
    if not sep:
        return spec, default_port
    return host, int(port)


def default_sample_path() -> str:
    """The sample file, relative to the repo, so scripts need no argument."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "data", "sample.txt")


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It hands out messages, one at a time, and hides where they came from: a
# file on disk, or a radio in a window box streaming over Wi-Fi. Nothing
# downstream notices the difference.
#
# It also throws away the copies. The sample is a merged feed from a whole
# network of ground stations, so nearly half of it is the same transmission
# reported by more than one of them. Left in, those copies do no harm to the
# decoding -- the same bytes decode the same way -- but they wreck anything
# that measures TIME between messages, because each station stamps arrival on
# its own unsynchronised clock.
#
# HOW IT FITS IN
#
#   source.py    THIS FILE: where frames come from, and dedup
#   crc.py       is this message intact
#   frame.py     what kind is it, who from
#   decode.py    what does it say
#   cpr.py       two half-positions into one real position
#   aircraft.py  remember all of it, per aircraft
# ===========================================================================
