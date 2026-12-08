"""
serve.py -- run the browser radar.

    python scripts/serve.py
    python scripts/serve.py --speed 8 --lat 43.4723 --lon -80.5449
    python scripts/serve.py --live skybox.local --lat 43.47 --lon -80.54

--live reads a readsb raw feed (port 30002) instead of the recording. On the
Pi itself that is `--live localhost --bind 0.0.0.0`, so the desk unit and
any browser on the network can reach it.

Then open http://127.0.0.1:5000.

Defaults put the receiver over the English Channel, because that is where
the OpenSky sample's traffic is. --lat and --lon move it; Waterloo is in the
help text because that is where the real aerial will eventually sit.
"""

import argparse
import atexit
import os
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.server import create_app
from air_traffic_radar import source
from air_traffic_radar.source import default_sample_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default=default_sample_path())
    ap.add_argument("--lat", type=float, default=51.0, help="receiver latitude")
    ap.add_argument("--lon", type=float, default=1.0, help="receiver longitude")
    ap.add_argument("--range", type=float, default=300.0, dest="range_nm",
                    help="scope range in nautical miles")
    ap.add_argument("--speed", type=float, default=1.0,
                    help="replay rate. 1 is real time; 8 fills the scope fast")
    ap.add_argument("--once", action="store_true",
                    help="stop at the end of the recording instead of looping")
    ap.add_argument("--no-registry", action="store_true",
                    help="skip the aircraft registry: no registrations or models")
    ap.add_argument("--no-demo-repaint", action="store_true",
                    help="don't repaint the curated demo aircraft as Air Canada; "
                         "show every airline exactly as decoded")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--live", metavar="HOST[:PORT]",
                    help="read a live receiver instead of --sample, "
                         "e.g. skybox.local or localhost:30002")
    ap.add_argument("--log-dir", metavar="DIR",
                    help="with --live: append every aircraft that passes to "
                         "a daily CSV here (see scripts/sightings.py)")
    ap.add_argument("--bind", default="127.0.0.1",
                    help="address to listen on; 0.0.0.0 to serve the "
                         "whole network (what the window box does)")
    args = ap.parse_args()

    live = source.parse_hostport(args.live) if args.live else None

    if not live and not os.path.exists(args.sample):
        print(f"no sample at {args.sample}")
        print("run tools/flatten_avro.py first")
        return 1

    print()
    print("  air_traffic_radar -- browser radar")
    if live:
        print(f"  source    LIVE {live[0]}:{live[1]}")
    else:
        print(f"  source    {args.sample}")
    print(f"  receiver  {args.lat}, {args.lon}   range {args.range_nm:.0f} NM")
    if not live:
        print(f"  replay    {args.speed}x{' (once)' if args.once else ' (looping)'}")

    app = create_app(args.sample, args.lat, args.lon,
                     range_nm=args.range_nm, speed=args.speed,
                     loop=not args.once, registry=not args.no_registry,
                     # Never repaint real traffic: the demo table is keyed
                     # on aircraft from the 2015 sample, and a live sky is
                     # only ever shown as decoded.
                     demo_repaint=not args.no_demo_repaint and not live,
                     live=live, log_dir=args.log_dir if live else None)

    if app.feed.log is not None:
        print(f"  logging   {args.log_dir}/YYYY-MM-DD.csv")

        # systemd stops the service with SIGTERM, which by default ends
        # Python without running anything. Turn it into a normal exit so the
        # aircraft still on the scope get their line in the log.
        def flush():
            with app.feed.lock:
                app.feed.log.close(app.feed.table)
        atexit.register(flush)
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    shown = "127.0.0.1" if args.bind in ("127.0.0.1", "0.0.0.0") else args.bind
    print(f"  open      http://{shown}:{args.port}")
    print()
    app.run(host=args.bind, port=args.port, threaded=True, debug=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
