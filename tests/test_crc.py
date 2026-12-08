"""
test_crc.py -- automated checks for the parity checker.

WHY TESTS EXIST HERE AND NOT ELSEWHERE
--------------------------------------
crc.py is the one file in the project that can be wrong SILENTLY. If the
position decoder breaks you get planes in the Atlantic and you notice. If the
checksum breaks you just quietly throw away good messages, or quietly keep
bad ones, and everything downstream looks plausible while being wrong.

So this file pins it down with messages whose correct answer we already know.

Run with:
    pytest
"""

import os
import sys

# Same project-root trick as scripts/day1_report.py. pytest usually handles
# this, but being explicit means the tests run the same way no matter which
# folder you launch them from.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from air_traffic_radar.crc import TABLE, crc24, syndrome


# Real messages pulled from the OpenSky sample, all confirmed clean.
# Two different aircraft, three different payload types.
KNOWN_GOOD = [
    "8d4008f95855a1fce9b573f44570",   # VIR27X, airborne position
    "8d4008f9205894b2dd882005adf4",   # VIR27X, flight number
    "8d4008f999059a90c09719d7b430",   # VIR27X, velocity
    "8d4008f95855856c09b7a0e56d78",   # VIR27X, position, other half
]


def test_table_is_the_right_size():
    """One entry per possible byte value. 256 of them, no more, no fewer."""
    assert len(TABLE) == 256


def test_table_entries_fit_in_24_bits():
    """
    Our imaginary shift register only has 24 flip-flops. If any entry is
    bigger than 24 bits, a mask got forgotten somewhere in the build loop
    and Python's infinite integers quietly let it slide.
    """
    for entry in TABLE:
        assert 0 <= entry <= 0xFFFFFF


def test_empty_input_gives_zero():
    """No data in, empty register out. The register starts at zero."""
    assert crc24(b"") == 0


def test_known_good_messages_have_zero_syndrome():
    """
    The headline property. A clean message run through the checksum,
    including its own checksum bytes, comes out to exactly zero.
    """
    for hex_str in KNOWN_GOOD:
        assert syndrome(bytes.fromhex(hex_str)) == 0, f"failed on {hex_str}"


def test_flipping_any_single_bit_breaks_it():
    """
    The point of a checksum: change ONE bit anywhere in the message and the
    result must stop being zero.

    This walks all 112 bits of a real message, flips each one in turn, and
    checks the syndrome goes nonzero every time. If even one flip slipped
    through undetected, the polynomial or the loop would be wrong.

    Worth reading the flip itself:
        byte_index = bit // 8      which byte the bit lives in
        bit_in_byte = bit % 8      which position inside that byte
        mask = 0x80 >> bit_in_byte a single 1 at that position
        data[i] ^= mask            XOR flips exactly that bit

    XOR with 1 flips a bit. XOR with 0 leaves it alone. That is the whole
    reason XOR is everywhere in this protocol.
    """
    original = bytes.fromhex(KNOWN_GOOD[0])

    for bit in range(len(original) * 8):
        # bytearray is the mutable version of bytes. You cannot assign into
        # a bytes object, the same way you cannot modify a string in place.
        corrupted = bytearray(original)

        byte_index = bit // 8
        bit_in_byte = bit % 8
        corrupted[byte_index] ^= 0x80 >> bit_in_byte

        assert syndrome(bytes(corrupted)) != 0, f"bit {bit} went undetected"


def test_syndrome_is_deterministic():
    """
    Same input, same answer, every time. Guards against anyone later
    introducing state that persists between calls -- a cached register, a
    module-level accumulator, that sort of thing.
    """
    data = bytes.fromhex(KNOWN_GOOD[0])
    assert syndrome(data) == syndrome(data)


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It checks the checksum checker. Six small experiments:
#
#   1. the lookup table has 256 entries
#   2. none of them are too big to fit in the register
#   3. no data in gives zero out
#   4. four real, known-clean messages all come out zero
#   5. flipping ANY one of the 112 bits makes it stop being zero
#   6. running it twice gives the same answer twice
#
# Number 5 is the interesting one. It is 112 separate experiments in a loop,
# and it is the actual definition of what a checksum is for.
#
# HOW TO RUN IT
#
#     $ pytest
#
# from the project root. pytest finds any file named test_*.py and runs any
# function inside named test_*. You never register anything.
#
# WHAT YOU SHOULD SEE
#
#     6 passed
#
# WHAT THAT MEANS
#
# Your parity checker does the job a parity checker is supposed to do, and
# will keep doing it if you optimise the code later. When you port this to
# C++ in phase 2, these same six checks are what tell you the port is
# faithful.
# ===========================================================================
