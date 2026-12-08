# air-traffic-radar

A home air traffic control radar. It picks up the signals aircraft broadcast, decodes them from the spec with no decoding library, and draws them on an ATC-style radar scope.

Airliners broadcast their position, altitude, speed and callsign at 1090 MHz (ADS-B), unencrypted. A Raspberry Pi with an RTL-SDR dongle receives them, and the decoder turns them into a live picture of the sky over your house.

![The browser radar running on the Pi](docs/screenshot.png)

## How it works

```
RTL-SDR -> readsb (raw frames, port 30002) -> decoder -> snapshot() -> browser radar / desk unit
```

The decoder handles everything after the raw bits: CRC-24 parity, message framing, altitude, velocity, callsign and CPR position decoding, plus single-bit error correction. It's pure Python with no dependencies outside the standard library, so it runs fine on a Pi 3 A+.

Everything downstream reads `AircraftTable.snapshot()`, which returns plain dicts and nothing else. The browser radar, the terminal renderer and the desk unit all sit behind that line. A test enforces it: it renders a snapshot in a separate process where every decoder module raises on import.

## Results

Over the [OpenSky](https://github.com/openskynetwork/osky-sample) raw sample (304,131 messages, 308 aircraft):

- Parity matches [pyModeS](https://github.com/junzis/pyModeS) on 100% of 282,179 DF17 messages
- Around 228,000 messages/sec in Python, file I/O included
- 62% of messages fail parity. They aren't damaged: one receiver model zeroes the checksum before forwarding. Accepting those only for aircraft already confirmed by a clean message adds 55% more position fixes.

A C++ port of the hot path (`cpp/`) is diffed against the Python output frame by frame.

## What you need

- A Raspberry Pi (a 3 A+ is enough)
- An RTL-SDR USB dongle and a 1090 MHz antenna
- [readsb](https://github.com/wiedehopf/readsb) on the Pi, which turns the radio signal into raw frames

No radio? The OpenSky sample below replays a real recording through the same decoder.

## Running it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest

# live, against a readsb feed
python scripts/serve.py --live skybox.local --lat 43.47 --lon -80.54
# then open http://localhost:5000

# or replay the OpenSky sample
python tools/flatten_avro.py path/to/raw20150421_sample.avro data/sample.txt
python scripts/serve.py --speed 8
```

`deploy/deploy_pi.sh` copies everything to the Pi and installs a systemd service.

Optional: `tools/fetch_aircraft_db.sh` downloads the aircraft registry, which adds registration and aircraft type to the display.

## Layout

```
air_traffic_radar/   decoder, aircraft table, enrichment, Flask server
web/                 the radar page (one HTML file, no build step)
scripts/             serve, track, recovery analysis, terminal radar
tools/               Avro conversion, pyModeS and C++ cross-checks
cpp/                 C++ port of CRC, CPR and decode, with benchmarks
tests/               pytest
deploy/              Pi setup and systemd service
hardware/            KiCad carrier PCB for the desk unit
```

## Hardware

The desk unit is a 2.1" round ESP32-S3 display on a custom carrier board, with a rotary encoder for range, a 12-LED ring that points at the nearest aircraft, and a compass. The board is a 2-layer, 90 x 121 mm KiCad design with gerbers in `hardware/pcb/fab/`. See [`hardware/pcb/PCB.md`](hardware/pcb/PCB.md).

## Legal

Receive-only. ADS-B is broadcast in the clear by design and receiving it is legal in Canada and the US.
