"""
stats.py -- the tally sheet.

WHAT PROBLEM THIS SOLVES
------------------------
We are about to push 304,131 messages through the decoder. We need to know
whether it worked. But "it worked" is not something you can eyeball on
304,131 messages, so instead we count things and check whether the counts
look sane.

This file is pure bookkeeping. Show it a Frame, it adds one to some counters.
It knows nothing about radio, bits, or aeroplanes. Deliberately boring.

WHY IT IS ITS OWN FILE
----------------------
Because the alternative is scattering counter variables through the main
loop, and then the main loop is doing two jobs at once. Here the main loop
says "count this" and moves on. If we later want different statistics, or
statistics for a live feed rather than a file, we change one file.
"""

from collections import Counter


# A Counter is a dictionary that starts every key at zero. Without it, every
# increment needs a "have I seen this key before" check first:
#
#     if df in counts: counts[df] += 1
#     else:            counts[df] = 1
#
# With it, `counts[df] += 1` just works. Same idea as a std::map<int,int> in
# C++, where operator[] default-constructs a 0 for a missing key.
#
# Labels for the message types we understand. Anything not in here prints as
# a bare number, which is honest -- it says "we saw this and do not handle it
# yet" rather than pretending we know what it is.
TC_LABELS = {
    0: "no position available",
    1: "identification",
    2: "identification",
    3: "identification",
    4: "identification",
    5: "surface position",
    6: "surface position",
    7: "surface position",
    8: "surface position",
    19: "velocity",
    23: "test message",
    28: "aircraft status / emergency",
    29: "target state and status",
    31: "operational status",
}
for _tc in range(9, 19):
    TC_LABELS[_tc] = "airborne position (barometric alt)"
for _tc in range(20, 23):
    TC_LABELS[_tc] = "airborne position (GPS alt)"

DF_LABELS = {
    4: "altitude reply",
    5: "identity reply",
    11: "all-call reply",
    16: "long air-air surveillance",
    17: "ADS-B extended squitter",
    18: "ground station rebroadcast",
    20: "Comm-B, altitude",
    21: "Comm-B, identity",
}


class FrameStats:
    """
    Counters for one run over the sample file.

    Public fields, like your order book classes. There is nothing to hide
    here and getters would be pure ceremony.
    """

    def __init__(self):
        self.total = 0            # every line we successfully parsed
        self.unparsed = 0         # lines parse_frame rejected outright
        self.by_df = Counter()    # message kind -> how many
        self.by_tc = Counter()    # payload kind -> how many (DF17 only)
        self.df17_pass = 0        # DF17 messages that survived the radio
        self.df17_fail = 0        # DF17 messages that got mangled
        self.aircraft = set()     # every distinct aircraft ID we saw

    def update(self, frame):
        """
        Fold one Frame into the tallies.

        Called once per message, so 304,131 times. Which is why it does
        almost nothing: a few increments and a set insert. Any real work in
        here would be multiplied by 304,131.
        """
        self.total += 1
        self.by_df[frame.df] += 1

        # Everything below this line is DF17-only. Other message types get
        # counted in by_df above and then dropped, because we do not decode
        # them yet.
        if frame.df != 17:
            return

        if frame.crc_ok:
            self.df17_pass += 1
        else:
            # A mangled message is worse than useless -- we cannot even trust
            # the ID bytes, because the corruption could be anywhere. So we
            # count it and discard it entirely. It does not go in the
            # aircraft set and its type code is not tallied.
            self.df17_fail += 1
            return

        self.by_tc[frame.tc] += 1

        # A set, not a list, because we want DISTINCT aircraft. The same
        # plane sends hundreds of messages and we want it counted once.
        # Adding a value that is already present is a no-op.
        #
        # Under the hood a set is a hash table, so `add` is roughly constant
        # time regardless of how many are already in there. A list would make
        # this O(n) per insert and the whole run would crawl.
        self.aircraft.add(frame.icao)

    def print_report(self):
        """Dump everything we counted, in a shape a human can scan."""

        print()
        print("=" * 58)
        print("  air_traffic_radar phase 1 report")
        print("=" * 58)

        print()
        print(f"  messages parsed      {self.total:>10,}")
        print(f"  lines rejected       {self.unparsed:>10,}")
        print(f"  distinct aircraft    {len(self.aircraft):>10,}")

        # --- message kinds -------------------------------------------------
        print()
        print("  BY MESSAGE KIND (DF, Downlink Format)")
        for df, count in self.by_df.most_common():
            label = DF_LABELS.get(df, "unhandled")
            print(f"    DF {df:>2}   {count:>10,}   {label}")

        # --- did they survive the radio ------------------------------------
        print()
        print("  DF17 PARITY (did the message arrive intact)")
        checked = self.df17_pass + self.df17_fail
        if checked:
            # The pass rate is the headline number of this whole phase.
            #
            # Multiply by 100 for a percentage. The `.2f` prints two decimal
            # places, because on 280,000 messages the difference between
            # 99.1% and 99.14% is a few hundred messages and worth seeing.
            rate = 100.0 * self.df17_pass / checked
            print(f"    passed     {self.df17_pass:>10,}")
            print(f"    failed     {self.df17_fail:>10,}")
            print(f"    pass rate  {rate:>9.2f}%")

        # --- what was inside ------------------------------------------------
        print()
        print("  BY PAYLOAD KIND (TC, Type Code -- clean DF17 only)")
        for tc, count in self.by_tc.most_common():
            label = TC_LABELS.get(tc, "unhandled")
            print(f"    TC {tc:>2}   {count:>10,}   {label}")

        print()
        print("=" * 58)
        print()


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It is a clipboard. Every message that comes off the decoder gets a tick in
# a box: what kind was it, did it arrive intact, which plane sent it. At the
# end it reads the clipboard back to you.
#
# HOW IT FITS IN
#
# It is a dead end, and that is on purpose. Nothing depends on it. If you
# deleted this file the decoder would still work, you would just have no way
# to know whether it was working. It exists to make the invisible visible.
#
# Later phases replace it with something that keeps a LIVE picture -- an
# aircraft table where each plane has a current position that gets updated
# and eventually forgotten when the plane flies out of range. This file is
# the practice run for that: same "one update call per message" shape, but
# with counters instead of state.
#
# WHAT YOU SHOULD SEE
#
# Nothing. This file has no main block, because it makes no sense to run on
# its own. It prints when day1_report.py calls it.
#
# WHAT THE NUMBERS WILL MEAN
#
# Three things worth staring at when the report appears:
#
#   distinct aircraft -- expect a few hundred. If you get 3, your ID
#     extraction is broken. If you get 200,000, you are adding corrupted
#     messages to the set.
#
#   pass rate -- expect somewhere in the 90s. A real radio capture always
#     has some junk in it. Exactly 100% is suspicious, not reassuring: it
#     usually means something upstream already filtered the bad ones, so
#     your checker has not actually been tested.
#
#   payload kinds -- expect position and velocity to dominate, with
#     identification much rarer. That is planes behaving sensibly: where you
#     are changes constantly, your name does not.
# ===========================================================================
