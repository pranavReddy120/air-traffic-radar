"""
test_repair.py -- putting broken messages back together, and refusing to.

Run with:
    pytest

Two separate mechanisms live here and it matters that they stay separate.

ERROR CORRECTION undoes a single flipped bit, using the fact that a CRC's
syndrome depends only on which bits changed and not on what the message
said. It is arithmetic, it is exact, and it either works or refuses.

CORROBORATION admits a message whose checksum was never transmitted, on the
evidence that its address belongs to an aircraft already confirmed by a
message that did carry one. It is not arithmetic and it can be wrong. The
gate is what keeps it honest, so most of the tests here are about the gate.
"""

import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_aircraft import build, identification_me, position_me, velocity_me
from air_traffic_radar.aircraft import AircraftTable
from air_traffic_radar.crc import ERROR_SIGNATURES, locate_error, repair, syndrome
from air_traffic_radar.frame import parse_frame


# A real DF17 from the sample, checksum intact.
GOOD = bytes.fromhex("8d4008f95855a1fce9b573f44570")
# A real DF17 whose forwarding receiver blanked the checksum.
BLANKED = bytes.fromhex("8d4b7fabb8982b52197953000000")


def flip(frame: bytes, *bits: int) -> bytes:
    out = bytearray(frame)
    for bit in bits:
        out[bit // 8] ^= 0x80 >> (bit % 8)
    return bytes(out)


# ---------------------------------------------------------------------------
# THE SIGNATURE TABLE
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("n_bytes,n_bits", [(7, 56), (14, 112)])
def test_every_bit_has_its_own_signature(n_bytes, n_bits):
    """
    If two bit positions produced the same syndrome, a repair would be a coin
    flip between them. They do not, because the Mode S generator polynomial
    is primitive of degree 24, so x^i modulo it does not repeat until i
    reaches 2^24 - 1.

    Asserted at import too, but stated here as the property rather than as a
    side effect of building a dictionary.
    """
    table = ERROR_SIGNATURES[n_bytes]
    assert len(table) == n_bits
    assert sorted(table.values()) == list(range(n_bits))
    assert 0 not in table, "a nonzero error cannot have a zero syndrome"


def test_the_signature_of_a_bit_does_not_depend_on_the_message():
    """
    The whole method rests on this: a CRC is linear over GF(2), so the
    syndrome of a damaged message is the syndrome of the DAMAGE, whatever
    the message underneath happened to say.

    Checked directly rather than trusted, because it is the one assumption
    that would silently break the moment anyone gave the CRC a nonzero
    starting register or a final XOR -- as CRC-32 has, which is why this
    trick does not transfer to it.
    """
    other = bytes.fromhex("8d4008f9205894b2dd882005adf4")
    assert syndrome(GOOD) == 0 and syndrome(other) == 0

    for bit in (0, 7, 33, 64, 90, 111):
        assert syndrome(flip(GOOD, bit)) == syndrome(flip(other, bit))


# ---------------------------------------------------------------------------
# REPAIRING
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bit", range(112))
def test_a_single_flip_is_found_and_undone_at_every_position(bit):
    """
    Every position, including inside the parity field itself. A bit error in
    the checksum is just as correctable as one in the payload -- the maths
    does not distinguish them, and an implementation that special-cased the
    last three bytes would be wrong.
    """
    damaged = flip(GOOD, bit)
    assert syndrome(damaged) != 0

    fixed, found = repair(damaged)
    assert found == bit
    assert fixed == GOOD


def test_an_undamaged_message_is_returned_untouched():
    """
    Three outcomes, all distinguishable: clean, repaired, hopeless. Returning
    a frame with no way to tell whether it was touched would let repaired
    messages sit anonymously beside pristine ones, and the entire point is
    being able to count them separately.
    """
    fixed, bit = repair(GOOD)
    assert fixed is GOOD
    assert bit is None


def test_two_or_more_flips_are_refused_rather_than_guessed_at():
    rng = random.Random(1090)
    for _ in range(2000):
        bits = rng.sample(range(112), rng.choice([2, 3, 5, 8]))
        fixed, bit = repair(flip(GOOD, *bits))
        assert fixed is None and bit is None


def test_the_false_repair_rate_is_where_the_arithmetic_says():
    """
    A guard that never fires is indistinguishable from one that is not there,
    and a guard that fires wrongly is worse than nothing. This measures the
    second.

    There are 2^24 syndromes and 112 of them mean "one bit flipped here", so
    a badly mangled message should land on one about once in 150,000. Over
    30,000 five-bit corruptions that predicts well under one false claim.
    Allowing three keeps the test from flapping on a bad draw while still
    failing loudly if the refusal logic ever breaks.
    """
    rng = random.Random(7)
    claims = 0
    for _ in range(30000):
        damaged = flip(GOOD, *rng.sample(range(112), 5))
        if repair(damaged)[0] is not None:
            claims += 1
    assert claims <= 3, f"{claims} false repairs, expected ~0"


def test_locate_error_names_the_bit_without_rewriting_the_message():
    assert locate_error(flip(GOOD, 42)) == 42
    assert locate_error(flip(GOOD, 3, 77)) is None


def test_parse_frame_only_repairs_when_asked():
    damaged = flip(GOOD, 42).hex()
    assert parse_frame(0.0, damaged).crc_ok is False
    assert parse_frame(0.0, damaged).repaired is None

    frame = parse_frame(0.0, damaged, repair=True)
    assert frame.crc_ok is True
    assert frame.repaired == 42
    assert frame.raw == GOOD


def test_a_repair_that_produces_a_non_df17_is_refused():
    """
    Every Mode S format other than DF17 and DF18 XORs the aircraft's address
    into its parity field, so a syndrome of zero is precisely what those
    should NOT produce. A flip that turns a message into a DF20 with a
    perfect checksum has not repaired anything, it has invented something.
    """
    # A DF20 (Comm-B) whose parity carries an address, so its syndrome is
    # nonzero by design rather than by damage.
    comm_b = bytes.fromhex("a0001838ca3800318000007ac2b1")
    assert comm_b[0] >> 3 == 20
    frame = parse_frame(0.0, comm_b.hex(), repair=True)
    assert frame.repaired is None
    assert frame.df == 20


# ---------------------------------------------------------------------------
# THE OTHER KIND OF FAILURE
# ---------------------------------------------------------------------------

def test_a_blanked_checksum_is_told_apart_from_damage():
    """
    Both fail the parity check and they need opposite treatment, so the
    difference has to survive as far as the aircraft table.
    """
    blanked = parse_frame(0.0, BLANKED.hex())
    assert blanked.crc_ok is False
    assert blanked.parity_stripped is True
    assert blanked.icao is not None      # the body is still readable

    damaged = parse_frame(0.0, flip(GOOD, 42).hex())
    assert damaged.crc_ok is False
    assert damaged.parity_stripped is False


def test_a_blanked_message_is_never_repaired():
    """
    There is nothing to repair towards. Three zero bytes are not a corrupted
    checksum, they are the absence of one, and any bit the table named would
    be arithmetic performed on a value that was never transmitted.
    """
    frame = parse_frame(0.0, BLANKED.hex(), repair=True)
    assert frame.repaired is None
    assert frame.crc_ok is False


# ---------------------------------------------------------------------------
# THE GATE
# ---------------------------------------------------------------------------

def strip_parity(frame_bytes: bytes) -> str:
    return (frame_bytes[:11] + b"\x00\x00\x00").hex()


ICAO = 0x4CA2D6


def test_an_unverifiable_message_is_refused_from_a_stranger():
    """
    The conservative failure, and the right one. An aircraft heard only
    through receivers that blank the checksum never reaches the scope,
    because nothing has ever vouched for its address.
    """
    table = AircraftTable()
    good = build(0.0, identification_me("ACA123"), icao=ICAO)
    frame = parse_frame(0.5, strip_parity(good.raw))

    assert table.update(frame) is None
    assert len(table) == 0
    assert table.stripped_refused == 1


def test_it_is_accepted_once_the_address_has_been_confirmed():
    table = AircraftTable()
    table.update(build(0.0, identification_me("ACA123"), icao=ICAO))

    good = build(1.0, velocity_me(ew=301, ns=201), icao=ICAO)
    assert table.update(parse_frame(1.0, strip_parity(good.raw))) is not None
    assert table.stripped_accepted == 1
    assert table.get(ICAO).ground_speed_kt is not None


def test_confirmation_does_not_outlive_the_aircraft():
    """
    A permanent set of every address ever confirmed grows without bound on a
    receiver left running for weeks, and keeps vouching for an aircraft long
    after it has left the area -- which is exactly when a corrupted address
    colliding with it does the most damage. Confirmation lives on the record
    and dies with it.
    """
    table = AircraftTable(ttl=60.0)
    table.update(build(0.0, identification_me("ACA123"), icao=ICAO))
    assert table.prune(now=200.0) == 1

    good = build(201.0, velocity_me(), icao=ICAO)
    assert table.update(parse_frame(201.0, strip_parity(good.raw))) is None
    assert table.stripped_refused == 1


def test_a_damaged_message_is_never_admitted_by_the_gate():
    """
    The gate is for messages that arrived without a checksum, not for ones
    that failed it. A corrupted DF17 still has an address field and that
    field is often what got corrupted -- counting those invents 247 phantom
    aircraft out of 555 on the sample.
    """
    table = AircraftTable()
    table.update(build(0.0, identification_me("ACA123"), icao=ICAO))

    good = build(1.0, velocity_me(), icao=ICAO)
    damaged = flip(good.raw, 60).hex()
    frame = parse_frame(1.0, damaged)
    assert frame.parity_stripped is False

    before = table.get(ICAO).messages
    assert table.update(frame) is None
    assert table.get(ICAO).messages == before
    assert table.stripped_refused == 0


def test_the_policy_can_be_turned_off():
    table = AircraftTable(accept_stripped=False)
    table.update(build(0.0, identification_me("ACA123"), icao=ICAO))

    good = build(1.0, velocity_me(), icao=ICAO)
    assert table.update(parse_frame(1.0, strip_parity(good.raw))) is None
    assert table.stripped_accepted == 0


def test_an_unverifiable_position_still_faces_every_other_guard():
    """
    Admitting a message on weaker evidence must not weaken anything
    downstream. A position from a blanked-parity message goes through the
    same CPR pairing, range check and plausibility budget as any other.
    """
    table = AircraftTable()
    table.update(build(0.0, identification_me("ACA123"), icao=ICAO))
    table.update(build(0.4, position_me(51.50, -0.50), icao=ICAO))
    table.update(build(0.8, position_me(51.50, -0.50, odd=True), icao=ICAO))
    good = (table.get(ICAO).lat, table.get(ICAO).lon)
    assert good[0] is not None

    # 4.5 degrees north in one second, via a message with no checksum.
    jump = build(1.8, position_me(56.00, -0.50), icao=ICAO)
    table.update(parse_frame(1.8, strip_parity(jump.raw)))

    assert table.stripped_accepted == 1
    assert table.rejected_implausible == 1
    assert (table.get(ICAO).lat, table.get(ICAO).lon) == good
