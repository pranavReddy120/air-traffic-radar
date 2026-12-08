"""
test_decode.py -- automated checks for reading the message payload.

Run with:
    pytest
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.decode import CHARSET, decode_identification


# Real identification messages from the OpenSky sample.
VIR27X = "8d4008f9205894b2dd882005adf4"       # Virgin Atlantic
POSITION_MSG = "8d4008f95855a1fce9b573f44570"  # not an ident message


def test_charset_is_exactly_64_characters():
    """
    Six bits gives 64 possible values, so the alphabet must have exactly 64
    entries. One too few and a valid code crashes with an index error. One
    too many and some code silently maps to the wrong letter.
    """
    assert len(CHARSET) == 64


def test_charset_letters_land_where_they_should():
    """A is code 1, Z is code 26, space is 32, zero is 48."""
    assert CHARSET[1] == "A"
    assert CHARSET[26] == "Z"
    assert CHARSET[32] == " "
    assert CHARSET[48] == "0"
    assert CHARSET[57] == "9"


def test_decodes_a_known_callsign():
    """The one we worked out by hand: V-I-R-2-7-X."""
    callsign, _ = decode_identification(bytes.fromhex(VIR27X))
    assert callsign == "VIR27X"


def test_trailing_padding_is_stripped():
    """
    Callsigns are always 8 slots, padded on the right with spaces.
    "VIR27X" occupies six of them, so two spaces come along and must go.
    """
    callsign, _ = decode_identification(bytes.fromhex(VIR27X))
    assert len(callsign) == 6
    assert not callsign.endswith(" ")


def test_non_identification_message_returns_nothing():
    """
    Hand it a position message and it should decline, not produce garbage.
    A decoder that happily "decodes" the wrong message type is how you end
    up with a plane called '#3@X1' and no idea why.
    """
    callsign, category = decode_identification(bytes.fromhex(POSITION_MSG))
    assert callsign is None
    assert category is None


def test_category_is_reported():
    """
    Category 0 means the aircraft is not saying, which is legitimate and
    common. It should come back as readable text, not as None or a crash.
    """
    _, category = decode_identification(bytes.fromhex(VIR27X))
    assert category == "no category given"


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# Six checks on the callsign decoder:
#
#   1. the 6-bit alphabet has exactly 64 entries
#   2. the letters and digits sit at the right positions in it
#   3. a real message decodes to the flight number we worked out by hand
#   4. the trailing padding spaces are removed
#   5. handing it the wrong message type returns nothing rather than garbage
#   6. the size class comes back as readable text
#
# Number 5 is the one that earns its keep. A decoder that produces
# confident nonsense when given the wrong input is far more dangerous than
# one that crashes, because nothing downstream can tell the difference.
# ===========================================================================
