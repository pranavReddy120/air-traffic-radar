"""
frame.py -- turning a pile of bytes into a labelled message.

WHAT PROBLEM THIS SOLVES
------------------------
crc.py told us whether a message survived the trip. This file asks the next
two questions: what KIND of message is it, and WHO sent it?

It does not ask what the message SAYS. That comes later, in a different file.
Keeping "identify the envelope" separate from "read the letter" is the whole
point of this layer.

ANATOMY OF A MESSAGE
--------------------
Every message in our sample is 14 bytes. Here is a real one, split up:

    8d      4008f9     5855a1fce9b573      f44570
    |       |          |                   |
    |       |          |                   +-- proof bytes (crc.py's job)
    |       |          +-- the actual content, 7 bytes
    |       +-- who sent it, 3 bytes
    +-- what kind of message, 1 byte

    byte 0      bytes 1-3    bytes 4-10          bytes 11-13
"""

from dataclasses import dataclass

from air_traffic_radar.crc import repair as crc_repair, syndrome


# ---------------------------------------------------------------------------
# THE FRAME RECORD
# ---------------------------------------------------------------------------
#
# @dataclass is Python's way of saying "this class is just a bag of fields."
# It writes the constructor for you. Without it you would hand-write
# __init__ assigning six attributes, which is pure noise.
#
# slots=True is the interesting part. Normally every Python object carries a
# hidden dictionary mapping attribute names to values, so you can bolt new
# attributes on at runtime. Flexible, and expensive: a hash table per object.
#
# We are about to make 304,131 of these. slots=True tells Python to lay the
# fields out in a fixed slot per field, like a C++ struct, with no dictionary.
# Roughly half the memory and noticeably faster attribute access. The cost is
# that you can no longer invent new attributes on the fly, which we do not
# want to do anyway.
#
# This is the same instinct as choosing a struct over a hashmap in C++. It
# does not matter for 10 objects. It matters a lot for 300,000.
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class Frame:
    ts: float           # unix timestamp: seconds since 1 Jan 1970
    raw: bytes          # the whole 14-byte message, kept for later decoding
    df: int             # DF (Downlink Format): what kind of message this is
    icao: int | None    # the aircraft's permanent ID, or None if unknown
    tc: int | None      # TC (Type Code): what the content is, DF17 only
    crc_ok: bool        # did the proof bytes check out
    repaired: int | None = None   # which bit was flipped back, if any
    parity_stripped: bool = False # the sender's receiver blanked the checksum

    def icao_hex(self) -> str:
        """
        The aircraft ID as the 6-digit hex string humans actually use.

        We store the ID as a plain integer because that is cheap to compare
        and cheap to use as a dictionary key. But nobody says "aircraft
        4196601", they say "aircraft 4008F9". So we convert on the way out.

        The format spec `06X` means: hexadecimal, uppercase, at least 6
        digits, pad with leading zeros. Without the 0 and the 6 you would
        print aircraft 0x00ABCD as "ABCD" and quietly lose two digits.
        """
        if self.icao is None:
            return "------"
        return f"{self.icao:06X}"


def parse_frame(ts: float, hex_str: str, repair: bool = False) -> Frame | None:
    """
    Build a Frame from one line of the flattened sample file.
    Returns None if the input is not a plausible message.

    repair=True attempts to undo a single-bit error before giving up on a
    message that failed its parity check. See crc.py for how that is
    possible; the two rules it needs are enforced here.

    RULE ONE: a repaired message must still be a DF17. If putting a bit back
    turns the message into some other format, the "repair" was a coincidence
    -- every other Mode S format XORs the aircraft's address into its parity
    field, so a syndrome of zero is exactly what those should NOT produce.

    RULE TWO: everything is re-read from the repaired bytes, not from the
    damaged ones. The flipped bit can be anywhere, including inside the DF
    field or the aircraft address, so the message has to be parsed again
    from scratch rather than patched up in place.

    The `-> Frame | None` is a type hint. It documents that this function
    hands back either a Frame or nothing. Python does not enforce it at
    runtime; it is for you, your editor, and anyone reading the code.
    """

    # -----------------------------------------------------------------------
    # STEP 1: sanity-check the length before touching anything.
    # -----------------------------------------------------------------------
    #
    # Mode S has exactly two message sizes: 56 bits and 112 bits. In hex,
    # where each character stands for 4 bits, that is 14 and 28 characters.
    #
    # Anything else is not a Mode S message, it is a truncated line or a
    # logging glitch. Reject it now rather than letting a malformed slice
    # produce nonsense three functions downstream.
    #
    # Our particular sample file is all 28s. The 14 is here so the code
    # stays correct when we plug in a real radio later.
    if len(hex_str) not in (14, 28):
        return None

    # -----------------------------------------------------------------------
    # STEP 2: hex text to actual bytes.
    # -----------------------------------------------------------------------
    #
    # The file stores "8d4008f9..." as characters. Two characters make one
    # byte: "8d" is the single byte 0x8D, which is 141 in decimal.
    #
    # We need real bytes because everything below is bit manipulation, and
    # you cannot shift a string.
    raw = bytes.fromhex(hex_str)

    # -----------------------------------------------------------------------
    # STEP 3: read the DF (Downlink Format) -- what kind of message is this.
    # -----------------------------------------------------------------------
    #
    # The DF lives in the top 5 bits of the very first byte. To get them, we
    # shift right by 3, which throws away the bottom 3 bits and slides the
    # top 5 down into place.
    #
    # Worked example with our real message, whose first byte is 0x8D:
    #
    #     0x8D in binary:   1 0 0 0 1 1 0 1
    #                       \_______/ \___/
    #                        top 5     bottom 3
    #                        = DF      = other stuff
    #
    #     shift right 3:    0 0 0 1 0 0 0 1
    #                                \_____/
    #                                 10001 = 17
    #
    # So DF = 17. Why 3 and not 4? Because the field is 5 bits wide and a
    # byte is 8, so there are 8 - 5 = 3 bits underneath it to discard.
    #
    # DF 17 means ADS-B extended squitter -- a plane volunteering its own
    # position and identity, unprompted. That is the one we want. Other DF
    # values are other Mode S conversations: replies to radar interrogations,
    # ground station rebroadcasts, and so on. We count them and move on.
    df = raw[0] >> 3

    # Defaults. We only fill these in for message types we understand.
    icao = None
    tc = None
    crc_ok = False
    repaired = None
    parity_stripped = False

    # -----------------------------------------------------------------------
    # STEP 3b: optionally, put a broken message back together.
    # -----------------------------------------------------------------------
    #
    # Attempted on every long frame rather than only on the ones that already
    # read as DF17, because the flipped bit is sometimes IN the DF field. A
    # damaged DF17 can arrive looking like a DF16 or a DF21, and skipping
    # those would quietly leave the most interesting repairs on the floor.
    #
    # The cost of casting that wide is one dictionary lookup on messages that
    # were never DF17 to begin with, and the DF check below throws out
    # anything that repairs into a format it should not.
    if repair and len(raw) == 14 and syndrome(raw) != 0:
        fixed, bit = crc_repair(raw)
        if fixed is not None and (fixed[0] >> 3) == 17:
            raw = fixed
            df = raw[0] >> 3
            repaired = bit

    # -----------------------------------------------------------------------
    # STEP 4: for DF17, pull out everything else.
    # -----------------------------------------------------------------------
    if df == 17:

        # --- 4a: is it intact? ---------------------------------------------
        #
        # For DF17 the proof bytes are a plain checksum, so a clean message
        # gives a syndrome of exactly zero. See crc.py.
        crc_ok = syndrome(raw) == 0

        # --- 4a-ii: or was the checksum never there? -----------------------
        #
        # A failed check does not always mean a damaged message, and on this
        # sample it almost never does.
        #
        # 175,016 of the 282,179 DF17 messages fail, and every single one of
        # them has all three parity bytes set to zero. Reading the Avro that
        # sample.txt was flattened from says why: SBS-3 receivers verify the
        # checksum in hardware and BLANK IT before forwarding, while
        # Radarcape and dump1090 receivers pass the frame through intact.
        # Twelve receivers of the first kind, five of the second, and not one
        # message on the wrong side of the line. Run
        # tools/inspect_avro.py to see it.
        #
        # So these messages are not corrupt, they are UNVERIFIABLE, and those
        # are different problems with different answers. Corruption is
        # sometimes repairable; a missing checksum never is, because there is
        # nothing to check against. What you can do instead is corroborate
        # the sender some other way, which is aircraft.py's job.
        #
        # crc_ok stays False either way. This flag only says which kind of
        # failure it is, so the layer that holds state can decide.
        #
        # A genuinely corrupted message whose parity happens to land on three
        # zero bytes would be misfiled here. That is one message in 2^24.
        if not crc_ok and raw[11:14] == b"\x00\x00\x00":
            parity_stripped = True

        # --- 4b: who sent it? ----------------------------------------------
        #
        # The ICAO address (International Civil Aviation Organization, the UN
        # body that assigns them) is a permanent 24-bit serial number burned
        # into the aircraft's transponder at the factory. It never changes,
        # not even when the plane is repainted or resold. Think of it as a
        # MAC address for an aeroplane.
        #
        # It sits in bytes 1, 2 and 3. In Python, raw[1:4] means "bytes 1 up
        # to but not including 4", so that is exactly those three.
        #
        # from_bytes with "big" means big-endian: the first byte is the most
        # significant. Network protocols are almost always big-endian. Your
        # laptop's CPU is little-endian internally, which is exactly why you
        # have to say which one you mean.
        #
        #   bytes 40 08 f9  ->  0x4008F9  ->  4196601
        #
        # The 0x400000 to 0x43FFFF range is assigned to the United Kingdom,
        # so this is a British-registered aircraft. Every country has a
        # block. That is a free "country of registration" label later, for
        # zero extra work.
        icao = int.from_bytes(raw[1:4], "big")

        # --- 4c: what is the content? ---------------------------------------
        #
        # Bytes 4 through 10 are the ME (Message, Extended squitter): the
        # 56-bit payload. It is a little envelope inside the big envelope,
        # and it has its own type field in ITS top 5 bits.
        #
        # Byte 4 is the first byte of the ME, so the same shift-right-3 trick
        # applies. In our example byte 4 is 0x58:
        #
        #     0x58 in binary:   0 1 0 1 1 0 0 0
        #     shift right 3:              01011 = 11
        #
        # TC (Type Code) 11 means airborne position. The ones we care about:
        #
        #     TC  1-4   the flight number, e.g. "VIR27X"
        #     TC  9-18  where it is, and how high (barometric altitude)
        #     TC 19     how fast, which way, climbing or descending
        #     TC 20-22  where it is, and how high (GPS altitude)
        #
        # We are only recording the number today. Actually opening the
        # payload is the next session's job.
        tc = raw[4] >> 3

    # -----------------------------------------------------------------------
    # NOTE FOR LATER: the other message types are sneakier.
    # -----------------------------------------------------------------------
    #
    # For DF 11, 4, 5, 20 and 21, the aircraft XORs its own ID into the proof
    # bytes before transmitting. So a perfectly clean message does NOT give a
    # syndrome of zero -- the syndrome IS the aircraft's ID.
    #
    # Which means for those messages you recover the sender's identity from
    # what looks like corruption. Genuinely elegant protocol design: it saves
    # 24 bits of airtime on every single message by making the checksum do
    # two jobs at once.
    #
    # The catch is you cannot verify such a message on its own. A corrupted
    # message just looks like a message from a different aircraft. Real
    # decoders handle this by first building a list of aircraft they have
    # confirmed via DF17, then accepting a DF11 only if its syndrome matches
    # someone on that list.
    #
    # Our sample file contains no DF11, so this stays a comment for now. It
    # is worth understanding anyway -- it is the kind of detail that shows
    # you read the specification rather than a blog post.
    # -----------------------------------------------------------------------

    return Frame(ts=ts, raw=raw, df=df, icao=icao, tc=tc, crc_ok=crc_ok,
                 repaired=repaired, parity_stripped=parity_stripped)


if __name__ == "__main__":
    # Same known-good message as crc.py, checked field by field.
    f = parse_frame(1429617602.050, "8d4008f95855a1fce9b573f44570")
    print(f"DF     = {f.df}          (want 17)")
    print(f"ICAO   = {f.icao_hex()}      (want 4008F9)")
    print(f"TC     = {f.tc}          (want 11)")
    print(f"CRC ok = {f.crc_ok}       (want True)")


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It takes a line of hex text and turns it into a labelled object that says:
# this arrived at this time, it is a message of this kind, it came from this
# aircraft, and it did or did not survive the radio trip.
#
# It is the postal sorting office. It reads the outside of the envelope and
# files it in the right pile. It never opens the letter.
#
# HOW IT FITS IN
#
#   crc.py      -> tells us whether the bytes are trustworthy
#   frame.py    -> THIS FILE: labels the message
#   stats.py    -> counts up the labels
#   (next time)  -> opens the 7-byte payload and reads position, speed, name
#
# Every later stage in this project starts by calling parse_frame. Whether
# the input is a recorded file, a live radio dongle, or a network socket, it
# all funnels through here first. That is deliberate: one place that knows
# the message layout, and everything else reads a tidy Frame.
#
# WHAT YOU SHOULD SEE WHEN YOU RUN IT
#
#     $ python -m air_traffic_radar.frame
#     DF     = 17          (want 17)
#     ICAO   = 4008F9      (want 4008F9)
#     TC     = 11          (want 11)
#     CRC ok = True        (want True)
#
# (Use `python -m air_traffic_radar.frame` rather than `python air_traffic_radar/frame.py`, so
# that Python can find the `air_traffic_radar` package for the import at the top.)
#
# WHAT THAT MEANS
#
# You just took 28 characters of hex that looked like line noise and
# established, with no outside help, that it is an aircraft self-report from
# a British-registered plane, that it contains a position, and that not a
# single bit of it was corrupted in flight. Nothing here consulted a library
# or an API. You read the specification and did it yourself.
# ===========================================================================
