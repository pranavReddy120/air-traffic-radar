"""
server.py -- the decoder, running live, with a JSON hole punched in the side.

WHAT THIS IS
------------
Two things, and keeping them separate is the point:

  a FEED       a background thread that pulls frames from a source and folds
               them into the aircraft table, forever
  a VIEW       three read-only endpoints that answer "what is the sky doing
               right now" without touching the decoder at all

The whole web layer is about eighty lines of actual code, and that is
deliberate. Everything hard was finished before this file existed. The
browser gets snapshot() with the lookups joined on, which is the same thing
the microcontroller will get over a UART in phase 4.

WHY THERE IS NO REACT, NO NPM, AND NO BUILD STEP
------------------------------------------------
The deliverable is the decoder. If the first thing someone sees when they
open the repository is package.json and src/components/, they file it under
"web project" and never scroll to the benchmarks.

A build step also breaks the three-commands-to-reproduce rule, which matters
more than polish. Flask serves one static page and one JSON endpoint. The
page is vanilla JavaScript and inline SVG. Clone, install, run.

THREADING
---------
One writer thread and however many reader threads Flask spawns, sharing one
aircraft table. Every touch of the table is under a lock. That is heavier
than it needs to be -- a snapshot is a read and Python's GIL makes each
individual dict access atomic -- but "mostly atomic" is how you get a
snapshot with half an aircraft in it, once a week, unreproducibly.
"""

import os
import threading
import time

from flask import Flask, jsonify, request, send_file, send_from_directory

from . import source
from .aircraft import AircraftTable
from .art import paint
from .enrich import Enricher
from .sightings import SightingLog

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "web")


class Feed:
    """
    A source, an aircraft table, and a thread that joins them.

    The clock is the FEED's clock, never the wall clock. Ageing aircraft out
    after 60 seconds has to mean 60 seconds of recording, or a replay running
    faster than real time would never expire anything and one run at 16x
    would show a five-minute pile-up of every aircraft at once.

    Live is the exception that proves it: there the feed's clock IS the wall
    clock. And a live feed can go quiet, which a recording cannot, so live
    readers age the table on their own clock too -- otherwise the last plane
    heard before a lull would sit on the scope until the next message came.

    live=(host, port) reads a receiver instead of `path`. One receiver means
    no cross-station copies, so dedupe is off, and a feed that never ends
    has no laps.
    """

    def __init__(self, path=None, speed=1.0, loop=True, dedupe=True,
                 accept_stripped=True, repair=True, live=None, log=None):
        if (path is None) == (live is None):
            raise ValueError("a Feed reads a path or a live receiver, not both")
        self.path = path
        self.live = live
        # A SightingLog, or None. Fed once a second and told about every
        # aircraft the table drops; see sightings.py.
        self.log = log
        self.speed = speed
        self.loop = loop
        self.dedupe = dedupe
        self.accept_stripped = accept_stripped
        self.repair = repair

        self.table = AircraftTable(accept_stripped=accept_stripped)
        self.lock = threading.Lock()

        self.deduper = None
        self.messages = 0
        # Totals across laps. The deduplicator is rebuilt each time the
        # recording restarts -- its window is half a second of FEED time and
        # a restart moves that clock backwards -- so its own counters reset
        # with it. These do not, which is what the stats strip wants.
        self.frames_read = 0
        self.duplicates_dropped = 0
        self.feed_time = 0.0
        self.started_at = 0.0
        self.elapsed = 0.0
        self.laps = 0
        self._stop = threading.Event()

    # -- the writer ---------------------------------------------------------

    def start(self):
        thread = threading.Thread(target=self._run, daemon=True)
        thread.start()
        return thread

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            self.started_at = time.monotonic()
            last_prune = 0.0

            if self.live:
                self.deduper = None
                frames = source.live(*self.live, repair=self.repair)
            else:
                self.deduper = source.Deduplicator() if self.dedupe else None
                frames = source.replay(self.path, speed=self.speed,
                                       deduper=self.deduper,
                                       repair=self.repair)

            for frame in frames:
                if self._stop.is_set():
                    return

                with self.lock:
                    self.messages += 1
                    self.feed_time = frame.ts
                    self.table.update(frame)

                    # Once a second of FEED time, not once a message.
                    if frame.ts - last_prune >= 1.0:
                        self._prune(frame.ts)
                        last_prune = frame.ts

                self.elapsed = time.monotonic() - self.started_at

            self._bank_dedupe_counters()
            if not self.loop:
                return

            # Starting the recording over would leave every aircraft from the
            # last lap frozen on the scope until they aged out, five minutes
            # of ghosts. Emptying the table is the honest reset.
            self.laps += 1
            with self.lock:
                self.table = AircraftTable(accept_stripped=self.accept_stripped)

    def _prune(self, now):
        """Age the table, logging each visit as it ends. Caller holds the lock."""
        if self.log is None:
            self.table.prune(now)
            return
        self.log.observe(self.table)
        self.table.prune(now, on_drop=self.log.drop)

    def _bank_dedupe_counters(self):
        if self.deduper is None:
            return
        self.frames_read += self.deduper.passed + self.deduper.suppressed
        self.duplicates_dropped += self.deduper.suppressed

    # -- the readers --------------------------------------------------------

    def snapshot(self):
        with self.lock:
            if self.live:
                now = time.time()
                self._prune(now)
            else:
                now = self.feed_time
            return self.table.snapshot(now), self._stats()

    def _stats(self):
        table = self.table
        lap = self.deduper
        return {
            "frames_read": self.frames_read + (lap.passed + lap.suppressed if lap else 0),
            "duplicates_dropped": self.duplicates_dropped + (lap.suppressed if lap else 0),
            "messages": self.messages,
            "tracked": len(table),
            "aged_out": table.aged_out,
            "fixes_global": table.global_fixes,
            "fixes_local": table.local_fixes,
            "rejected": table.rejected_implausible + table.rejected_out_of_range,
            "unverified_admitted": table.stripped_accepted,
            "unverified_refused": table.stripped_refused,
            "laps": self.laps,
            "feed_seconds": round(self.elapsed, 1),
        }


def create_app(sample, lat, lon, range_nm=300.0, speed=1.0, loop=True,
               registry=True, demo_repaint=True, live=None, log_dir=None):
    """
    sample   a capture file to replay, or None when live=(host, port).
    log_dir  live only: write a sightings CSV per day here (sightings.py).
    """
    app = Flask(__name__, static_folder=None)

    enrich = Enricher(lat, lon, registry=registry, demo_repaint=demo_repaint)

    if live:
        log = SightingLog(log_dir, enrich) if log_dir else None
        feed = Feed(live=live, log=log)
        speed = 1.0
        label = f"{live[0]}:{live[1]}"
    else:
        feed = Feed(sample, speed=speed, loop=loop)
        label = os.path.basename(sample)
    app.feed = feed

    # The badge the page shows, and it matters. Being upfront about which
    # path is doing the work reads as judgement; blurring it reads as
    # padding, and the first thing anyone will ask about a demo GIF is
    # whether the decoder is actually running in it. Here it is.
    mode = "LIVE (own decoder)" if live else "REPLAY (own decoder)"

    @app.route("/")
    def index():
        return send_from_directory(WEB_DIR, "index.html")

    @app.route("/api/state")
    def state():
        snap, stats = feed.snapshot()
        aircraft = enrich.all(snap)
        aircraft.sort(key=lambda a: (a["distance_nm"] is None, a["distance_nm"] or 0))
        return jsonify({
            "mode": mode,
            "source": label,
            "speed": speed,
            "receiver": {"lat": lat, "lon": lon, "range_nm": range_nm},
            "stats": stats,
            "aircraft": aircraft,
        })

    @app.route("/api/art/<asset_id>.png")
    def art(asset_id):
        """
        A photograph of this airline's actual aeroplane, when we have one.

        404 is a normal answer, not an error. The catalogue covers Air
        Canada, United and WestJet -- the carriers that will fly over the
        finished receiver -- and the replay sample is European traffic from
        2015, so most aircraft fall through to the painted schematic below.
        """
        if enrich.catalogue is None:
            return "", 404
        path = enrich.catalogue._file_for(asset_id)
        if not path:
            return "", 404
        return send_file(path, mimetype="image/png", max_age=3600)

    @app.route("/api/livery/<designator>.svg")
    def livery(designator):
        """
        The schematic fallback: one measured outline, thirty-one paints.

        ?mirror=1 turns the aircraft round to face right, matching its actual
        heading, with the titles laid out after the flip so they stay
        readable. Same design decision the firmware implements, done the
        cheap way because here the picture is still geometry when it is drawn
        rather than a bitmap.
        """
        mirror = request.args.get("mirror") == "1"
        svg = paint.svg_for(designator, mirror=mirror)
        return svg, 200, {"Content-Type": "image/svg+xml",
                          "Cache-Control": "max-age=3600"}

    @app.route("/<path:filename>")
    def static_files(filename):
        return send_from_directory(WEB_DIR, filename)

    feed.start()
    return app


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It runs the decoder in the background and lets a web page ask it, once a
# second, what is in the sky.
#
# The interesting thing about this file is how little is in it. All the work
# happens on the other side of snapshot(), and this side only ever reads
# plain data -- which is what makes the same picture drawable in a browser
# today and on a 240x240 screen over SPI later, without reopening anything.
#
#     python scripts/serve.py
#     open http://127.0.0.1:5000
#
# HOW IT FITS IN
#
#   source.py     frames, from a file today and a radio later
#   aircraft.py   the decoded picture of the sky
#   snapshot()    the boundary
#   enrich.py     registration, model, operator, artwork -- sink side
#   server.py     THIS FILE: hand it to a browser
#   web/          the page, vanilla, no build step
# ===========================================================================
