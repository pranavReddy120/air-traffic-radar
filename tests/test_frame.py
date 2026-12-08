"""
test_frame.py -- automated checks for message parsing.

Verifies that a known message gets pulled apart into the right pieces, and
that malformed input is rejected rather than crashing.

Run with:
    pytest
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.frame import parse_frame


# Virgin Atlantic flight VIR27X, heard over southern England at 12:00:02 UTC
# on 21 April 2015. An airborne position report.
VIR27X_POSITION = "8d4008f95855a1fce9b573f44570"


def test_parses_downlink_format():
    """First byte 0x8D, top 5 bits are 10001, which is 17."""
    frame = parse_frame(1429617602.050, VIR27X_POSITION)
    assert frame.df == 17


def test_parses_aircraft_id():
    """Bytes 1 to 3 are 40 08 f9, a UK-registered aircraft."""
    frame = parse_frame(1429617602.050, VIR27X_POSITION)
    assert frame.icao == 0x4008F9
    assert frame.icao_hex() == "4008F9"


def test_parses_type_code():
    """Byte 4 is 0x58, top 5 bits are 01011, which is 11: airborne position."""
    frame = parse_frame(1429617602.050, VIR27X_POSITION)
    assert frame.tc == 11


def test_clean_message_passes_parity():
    frame = parse_frame(1429617602.050, VIR27X_POSITION)
    assert frame.crc_ok is True


def test_timestamp_is_kept_verbatim():
    """We store the time we were given. No rounding, no reinterpreting."""
    frame = parse_frame(1429617602.050, VIR27X_POSITION)
    assert frame.ts == 1429617602.050


def test_wrong_length_is_rejected_not_crashed():
    """
    A feed handler that dies on one malformed line is useless. Bad input is
    normal traffic, not an exceptional event. parse_frame returns None and
    the caller decides what to do.
    """
    assert parse_frame(0.0, "") is None
    assert parse_frame(0.0, "8d40") is None
    assert parse_frame(0.0, "8d4008f95855a1fce9b573f4457") is None    # 27 chars
    assert parse_frame(0.0, "8d4008f95855a1fce9b573f445700") is None  # 29 chars


def test_corrupted_message_is_flagged():
    """
    Flip one bit and the frame should come back with crc_ok False. It still
    parses -- we still get a DF and an apparent ID -- but the flag says do
    not trust any of it.
    """
    corrupted = bytearray(bytes.fromhex(VIR27X_POSITION))
    corrupted[7] ^= 0x01
    frame = parse_frame(0.0, corrupted.hex())
    assert frame.crc_ok is False


def test_non_df17_leaves_payload_fields_empty():
    """
    We only decode DF17 so far. Everything else gets its kind recorded and
    nothing more. The None values are honest: we did not look, rather than
    we looked and found nothing.
    """
    comm_b = "a0001838ca380031440000f24e7a"   # a DF20 from the sample
    frame = parse_frame(0.0, comm_b)
    assert frame.df == 20
    assert frame.icao is None
    assert frame.tc is None
    assert frame.crc_ok is False


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It takes one message whose contents we know by hand, and checks that the
# parser pulls out the right four pieces: what kind, who from, what payload,
# and whether it survived. Then it checks the parser handles junk input
# gracefully instead of falling over.
#
# HOW TO RUN IT
#
#     $ pytest
#
# WHAT YOU SHOULD SEE
#
#     8 passed
#
# WHAT THAT MEANS
#
# Your bit extraction is correct, and confirmed against a message you can
# decode by hand on paper. Every shift and every byte offset is right. Once
# these pass, you can start trusting the parser and stop double-checking it,
# which is the whole point of having tests.
# ===========================================================================
