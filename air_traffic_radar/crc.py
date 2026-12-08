"""
crc.py -- checking whether a message arrived intact.

WHAT PROBLEM THIS SOLVES
------------------------
Planes broadcast over the radio. Radio is messy. Sometimes a message gets
scrambled on the way to the receiver: a bit that was sent as a 1 arrives as
a 0. If we do not notice, we end up drawing a plane in the wrong place, or
inventing a plane that does not exist.

So every message carries a little "proof number" at the end, worked out from
its own contents. The plane computes the proof and attaches it. We compute
the proof ourselves from what we received, and compare. If they disagree,
the message got mangled and we bin it.

That proof number is called a CRC (Cyclic Redundancy Check). Mode S, the
protocol planes use, uses a 24-bit one, so we call it CRC-24.
"""


# ---------------------------------------------------------------------------
# THE MAGIC NUMBER, AND WHY IT IS NOT MAGIC
# ---------------------------------------------------------------------------
#
# A CRC is not really a software algorithm. It is a CIRCUIT. Specifically an
# LFSR (Linear Feedback Shift Register), which is a row of 24 flip-flops -- 24
# little boxes that each hold one bit -- with some XOR gates wired between
# them.
#
# Here is how the circuit works. Every clock tick:
#
#   1. Every bit shifts one position to the left. The leftmost bit falls off
#      the end.
#   2. A new bit from the message enters on the right.
#   3. IF the bit that fell off the end was a 1, the whole register gets
#      XORed with a fixed pattern. XOR means "flip these positions."
#
# That fixed pattern is the number below. It is a wiring diagram. Written in
# binary, 0xFFF409 is:
#
#      1111 1111 1111 0100 0000 1001
#
# Every 1 in there says "put an XOR gate at this position." Every 0 says
# "no gate here, the bit just passes through." That is all a CRC polynomial
# is. Someone drew a circuit, and this number describes the wiring.
#
# The number was not chosen at random. It was picked so that common radio
# corruption patterns are guaranteed to produce a mismatch. It comes from the
# Mode S specification, and every ADS-B receiver on earth uses this exact one.
GENERATOR = 0xFFF409


# Python integers grow forever. If you shift left enough times you get a
# number with a thousand digits, and no error. Our imaginary circuit only has
# 24 flip-flops, so anything above bit 24 physically fell off the end and must
# be discarded.
#
# ANDing with this mask does the discarding: it keeps the bottom 24 bits and
# zeroes everything above. In C++ you would get this for free by using a
# uint32_t and letting it wrap. In Python you have to say it out loud.
#
# 0xFFFFFF is 24 ones in binary.
MASK24 = 0xFFFFFF


def _build_table():
    """
    Precompute the circuit's response to every possible byte, ahead of time.

    WHY BOTHER
    ----------
    The circuit above processes ONE BIT per clock tick. A message is 112 bits.
    So a direct simulation would loop 112 times per message, times 304,131
    messages, which is 34 million loop iterations. Python is slow. That hurts.

    But notice: the circuit has no memory of the message beyond what is in the
    register right now. So the effect of feeding in one byte (8 bits) depends
    only on those 8 bits and the current register contents. And it turns out
    the two can be separated: we can precompute "what does byte value N do to
    an empty register" for all 256 possible byte values, store the answers,
    and then look them up instead of recomputing.

    256 answers. Computed once when this file is imported. After that, we
    process a whole byte in one array lookup instead of 8 loop iterations.
    That is 14 lookups per message instead of 112 iterations.

    This is a classic space-for-time trade. The table is 256 integers, about
    2 KB, which comfortably fits in the CPU's fastest cache. Reading from it
    is nearly free. This same trick shows up everywhere in performance work.

    The leading underscore in the name is a Python convention meaning "this is
    internal, do not call it from outside this file." Nothing enforces it. It
    is a note to the reader, like a private member you did not bother to
    actually mark private.
    """
    table = []

    for byte_value in range(256):
        # Line the byte up at the TOP of the 24-bit register.
        #
        # Why the top? Because this CRC is "MSB-first" (Most Significant Bit
        # first), meaning bits enter the circuit starting with the highest one.
        # Shifting left by 16 moves our 8-bit value from the bottom byte to
        # the top byte of a 24-bit space:
        #
        #   before:  0000 0000  0000 0000  1010 1010
        #   after:   1010 1010  0000 0000  0000 0000
        crc = byte_value << 16

        # Now run the circuit for 8 ticks, one per bit of the byte.
        for _ in range(8):

            # 0x800000 is a single 1 in the top position of 24 bits:
            #   1000 0000  0000 0000  0000 0000
            # ANDing with it asks one question: "is the top bit set?"
            # That is the bit about to fall off the end.
            if crc & 0x800000:
                # It fell off as a 1, so the feedback fires.
                # Shift left, then XOR in the wiring pattern.
                crc = ((crc << 1) ^ GENERATOR) & MASK24
            else:
                # It fell off as a 0. No feedback. Just shift.
                crc = (crc << 1) & MASK24

        table.append(crc)

    return table


# Built once, at import time. Every function below just reads from it.
#
# Capitalised because it is a module-level constant, which is the Python
# convention -- the equivalent of `static const` at the top of a .cpp file.
TABLE = _build_table()


def crc24(data: bytes) -> int:
    """
    Feed `data` through the circuit and return the 24-bit result.

    This is the table-driven version of the bit loop above. Same answer,
    fourteen times less work.
    """
    # The register starts empty. (Some CRC variants start with all ones.
    # Mode S starts at zero.)
    crc = 0

    for byte in data:
        # STEP 1: figure out which table entry to use.
        #
        # `crc >> 16` pulls out the top byte of the register -- the 8 bits
        # that are about to fall off the end over the next 8 ticks.
        #
        # We XOR that with the incoming byte because the circuit XORs the
        # incoming data against the feedback. Doing it here, before the
        # lookup, is what lets one lookup stand in for 8 ticks.
        #
        # `& 0xFF` trims to 8 bits so it is a valid index into a 256-entry
        # list. Defensive, since >> 16 on a masked 24-bit value already
        # gives at most 8 bits, but it costs nothing and documents intent.
        index = ((crc >> 16) ^ byte) & 0xFF

        # STEP 2: advance the register by a whole byte, and fold in the
        # precomputed answer.
        #
        # `crc << 8` is the eight shifts. `^ TABLE[index]` is all the
        # feedback that would have happened during those eight shifts.
        # `& MASK24` throws away what fell off the end.
        crc = ((crc << 8) ^ TABLE[index]) & MASK24

    return crc


def syndrome(frame: bytes) -> int:
    """
    Run the checksum over an ENTIRE message, including its own proof bytes.
    Returns 0 if the message is clean.

    THE TRICK, AND IT IS A GOOD ONE
    -------------------------------
    The obvious way to check a message is:
        computed = crc24(first 11 bytes)
        received = last 3 bytes
        ok = (computed == received)

    That works. But there is a shortcut. CRC math is "linear", which here
    means the checksum of (message + its own checksum) always comes out to
    exactly zero. The proof bytes were constructed precisely to cancel
    themselves out.

    So we can just run the whole 14 bytes through and ask "is it zero?"
    One pass, no slicing, no comparison. Cleaner and faster.

    WHY IT IS CALLED A SYNDROME
    ---------------------------
    Medical borrowing. A syndrome is a pattern of symptoms that tells a
    doctor which disease you have. Here, a nonzero result is a pattern that
    tells you WHICH BITS got corrupted -- not just that something went wrong.
    Every possible single-bit error produces its own distinctive nonzero
    value, which is exactly what repair() further down this file exploits to
    put damaged messages back together instead of discarding them.

    NOTE FOR LATER: a nonzero syndrome does not always mean corruption. Some
    Mode S message types deliberately XOR the aircraft's ID into the proof
    bytes before sending. For those, a perfectly clean message gives a
    syndrome equal to the aircraft's ID. See frame.py for more. Our sample
    file has none of those, so it does not affect us yet.
    """
    return crc24(frame)



# ---------------------------------------------------------------------------
# REPAIRING A BROKEN MESSAGE
# ---------------------------------------------------------------------------
#
# So far a failed parity check means the message goes in the bin. On this
# recording that is 175,016 messages out of 282,179 -- 62% of everything the
# receiver heard, thrown away.
#
# Some of them are recoverable, and the reason is the second half of the word
# "syndrome". A nonzero result does not just say SOMETHING is wrong. It says
# WHAT is wrong, and often precisely enough to undo it.
#
# THE PROPERTY THAT MAKES THIS WORK
# ---------------------------------
# CRC arithmetic is LINEAR over GF(2), which is a formal way of saying that
# XOR passes straight through it:
#
#     syndrome(a XOR b) == syndrome(a) XOR syndrome(b)
#
# That holds here because Mode S starts its register at zero and applies no
# final XOR. Many other CRCs (CRC-32 among them) do both, and lose this.
#
# A corrupted message IS the original XORed with an error pattern. The
# original has a syndrome of zero by construction, so:
#
#     syndrome(received) == syndrome(error pattern)
#
# The syndrome of a damaged message depends ONLY on which bits flipped, and
# not at all on what the message said. So the 112 possible single-bit errors
# have 112 fixed signatures that can be computed once, up front, and looked
# up in a dictionary forever after.
#
# Precompute those, and repairing a message is: take its syndrome, look it up,
# flip the bit it names. One hash lookup and one XOR.
#
# WHY THIS IS NOT TOO GOOD TO BE TRUE
# -----------------------------------
# It only works when exactly one bit flipped. A message with two or more
# errors has some other syndrome, which is almost always in none of the 112
# slots, so it is correctly refused.
#
# "Almost always" is the interesting part, and it is measurable rather than a
# matter of opinion. There are 2^24 possible syndromes and 112 of them mean
# "one bit flipped here". A badly mangled message lands on one by chance with
# probability 112 / 2^24, about one in 150,000. Across all 175,016 broken
# messages in the sample that predicts roughly one false repair in total.
#
# tests/test_repair.py measures it rather than trusting that arithmetic, by
# corrupting known-good messages with five random flips -- burst damage, which
# is what overlapping transmissions actually produce -- and counting how often
# a repair is claimed.


def _error_signatures(n_bytes: int) -> dict:
    """
    Map "syndrome" -> "which bit flipped", for every single-bit error.

    Built by running the checksum over a message that is ALL ZEROS except for
    one set bit. That works because of the linearity above: an all-zero
    message has a zero syndrome, so the syndrome of a message with only bit i
    set is exactly the signature that bit i contributes -- no matter what the
    real message underneath it says.

    Two message lengths exist in Mode S, 7 bytes and 14, so there are two
    tables. They cannot be shared: the same bit position counted from the
    front of a short message is a different distance from the parity field,
    and distance from the parity field is the whole of what a signature is.
    """
    n_bits = n_bytes * 8
    table = {}

    for bit in range(n_bits):
        probe = bytearray(n_bytes)
        probe[bit // 8] |= 0x80 >> (bit % 8)
        table[crc24(bytes(probe))] = bit

    # Every signature must be distinct, or a syndrome would name two possible
    # bits and repairing would be a coin flip. This holds because the Mode S
    # generator polynomial is primitive of degree 24, so x^i modulo it does
    # not repeat until i reaches 2^24 - 1, which is far beyond 112.
    #
    # Asserted rather than assumed. It is a property of a specific constant,
    # and if GENERATOR is ever mistyped this is the line that catches it,
    # loudly, at import, instead of silently repairing the wrong bit.
    assert len(table) == n_bits, (
        f"{n_bits - len(table)} colliding error signatures at {n_bytes} bytes; "
        f"check GENERATOR")
    return table


# Built once at import. 168 entries total, a few microseconds.
ERROR_SIGNATURES = {
    7: _error_signatures(7),
    14: _error_signatures(14),
}


def locate_error(frame: bytes):
    """
    Which single bit would have to flip to make this message check out?

    Returns the bit index counted from the front of the message, or None --
    which means either that nothing is wrong, or that more than one bit is,
    and those two are told apart by checking the syndrome first.
    """
    return ERROR_SIGNATURES.get(len(frame), {}).get(crc24(frame))


def repair(frame: bytes):
    """
    Undo a single-bit error. Returns (repaired_bytes, bit_index).

    Returns (frame, None) when the message was already clean, and
    (None, None) when it is damaged beyond what one flip explains.

    Those three outcomes are deliberately distinguishable. Handing back a
    frame with no way to tell whether it was touched would let repaired
    messages sit anonymously alongside pristine ones, and the whole point of
    doing this is being able to report how many were repaired and to check
    they were repaired correctly.

    ONLY VALID FOR DF17 AND DF18. Every other Mode S format XORs the
    aircraft's own address into the parity field, so a perfectly clean
    message has a nonzero syndrome and "repairing" it would corrupt it. The
    caller is responsible for that check; see frame.py.
    """
    if crc24(frame) == 0:
        return frame, None

    bit = locate_error(frame)
    if bit is None:
        return None, None

    fixed = bytearray(frame)
    fixed[bit // 8] ^= 0x80 >> (bit % 8)
    return bytes(fixed), bit


# ---------------------------------------------------------------------------
# Self-test. Runs only if you execute this file directly:
#     python air_traffic_radar/crc.py
# It does not run when another file imports this one, because then
# __name__ is "air_traffic_radar.crc" rather than "__main__".
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # A real, known-good message from the sample file. Virgin Atlantic
    # flight VIR27X, heard over southern England at noon on 21 April 2015.
    known_good = bytes.fromhex("8d4008f95855a1fce9b573f44570")

    result = syndrome(known_good)
    print(f"syndrome of known-good message = 0x{result:06X}")
    print("PASS" if result == 0 else "FAIL -- the table or the loop is wrong")

    # Break it on purpose, then put it back, to show the repair path working
    # end to end on a real message.
    print()
    broken = bytearray(known_good)
    broken[5] ^= 0x20                       # flip bit 42
    fixed, bit = repair(bytes(broken))
    print(f"flipped bit 42, syndrome now  = 0x{syndrome(bytes(broken)):06X}")
    print(f"repair() says the error is at bit {bit}")
    print("PASS" if fixed == known_good else "FAIL -- repaired to the wrong bytes")

    # And show it refusing, which matters just as much.
    print()
    hopeless = bytearray(known_good)
    for i in (3, 17, 40, 61, 88):
        hopeless[i // 8] ^= 0x80 >> (i % 8)
    fixed, bit = repair(bytes(hopeless))
    print("five bits flipped: " +
          ("refused, correctly" if fixed is None else f"claimed bit {bit}, WRONG"))


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It answers one question: "did this message arrive in one piece?"
#
# Every message a plane sends ends with 24 bits of proof, worked out from the
# rest of the message. This file works out that same proof from what we
# actually received. Match means clean. Mismatch means the radio garbled it
# and we throw it away.
#
# HOW IT FITS IN
#
# It is the very bottom of the stack. It knows nothing about planes,
# positions, or altitudes. It sees a bag of bytes and says yes or no.
# frame.py calls it on every message. Nothing calls anything from here
# except frame.py.
#
# It is also the first thing that has to be right. If this file is wrong,
# every number the project ever produces is wrong, and the failure is
# silent -- you would just quietly reject good messages, or accept broken
# ones, and wonder why your plane positions jump around.
#
# WHAT YOU SHOULD SEE WHEN YOU RUN IT
#
#     $ python air_traffic_radar/crc.py
#     syndrome of known-good message = 0x000000
#     PASS
#
# WHAT THAT MEANS
#
# Zero means the message we hardcoded is intact, and more importantly, that
# your table and your loop faithfully reproduce the circuit the plane used.
# You and a Virgin Atlantic A330 over Southampton in 2015 now agree on the
# answer to a 24-bit arithmetic problem.
#
# If you get any other number, stop. Do not continue to frame.py. Check that
# GENERATOR is 0xFFF409, that every shift is followed by `& MASK24`, and that
# the table loop tests `0x800000` and not `0x80` or `0x800000000`.
# ===========================================================================
