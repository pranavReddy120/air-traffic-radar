"""
air_traffic_radar -- an ADS-B receiver and radar display.

ADS-B (Automatic Dependent Surveillance, Broadcast) is the system by which
aircraft continuously announce their own position, altitude, speed and flight
number over the radio, unencrypted, for anyone to hear.

This package turns those raw radio messages into a live picture of the sky.

Marking this directory as a Python package is the only job of this file. It
is intentionally almost empty. Python treats a folder containing __init__.py
as importable, which is what lets `from air_traffic_radar.crc import syndrome` work.
"""
