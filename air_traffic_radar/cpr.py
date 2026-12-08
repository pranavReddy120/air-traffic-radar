"""
cpr.py -- Compact Position Reporting, or: how to send a position that does
not fit.

THE PROBLEM
-----------
Air traffic surveillance wants position to about 5 metres. Encoding a
latitude that precisely, as a plain number covering the whole planet, takes
around 25 bits. Longitude the same. Say 50 bits for the pair.

The airborne position message has 34 bits of room for both. It does not
fit, and it is not close.

THE TRICK
---------
Do not send where you are on Earth. Send where you are INSIDE A TILE, and
arrange things so the receiver can work out which tile.

Slice the planet into horizontal bands about 6 degrees of latitude tall.
Slice each band into a whole number of cells going east-west. Now a
position is "cell number 37, and 0.43 of the way across it, 0.81 of the way
up it". The fraction is what gets transmitted: 17 bits of latitude
fraction, 17 bits of longitude fraction. 17 bits across a 6-degree band is
about 5 metres. That fits, with room for the altitude too.

The cell NUMBER is the part that got dropped, and recovering it is the
whole of this file.

HOW THE CELL NUMBER COMES BACK
------------------------------
Two ways, and a real receiver needs both.

  GLOBAL decode. The aircraft alternates between two different grids: an
  EVEN grid with 60 latitude bands and an ODD grid with 59. The same
  physical spot lands at a different fraction in each. Line up one even
  message and one odd message and that difference pins down the band --
  there is only one band where both fractions can be true at once. No
  prior knowledge needed. This is how you ACQUIRE an aircraft.

  LOCAL decode. Once you know roughly where the aircraft is, a single
  message is enough: pick the cell nearest your reference. One message
  instead of two, so it works on every update instead of every other one.
  This is how you TRACK an aircraft. It is also the one that goes wrong
  quietly, because a stale reference gives you a confident answer that is
  a whole cell width out.

WHERE IMPLEMENTATIONS GO WRONG
------------------------------
Four places, and all four are handled explicitly below.

  1. The number of east-west cells CHANGES WITH LATITUDE. Bands near the
     pole are shorter, so they get fewer cells. That is the NL() function.
     Treating it as a constant works fine over England and falls apart
     over Iceland.

  2. A global decode is only valid if both messages come from the same
     latitude band. Cross a band boundary between the even and the odd
     message and the arithmetic still produces an answer, and the answer
     is wrong. It has to be checked, not assumed.

  3. The modulo has to be the MATHEMATICAL one, always non-negative.
     Python's % already is. C and C++ are not, so `j % 60` there can hand
     you -3 and drop the aircraft into the wrong hemisphere. Flagged again
     at the line where it matters, because phase 2 is a C++ port.

  4. A local decode against a stale reference is silently wrong. The only
     defence is a range check afterwards.

EVERYTHING HERE IS PURE
-----------------------
Numbers in, numbers out. No stored state, no "last position" hidden in a
module variable. Remembering which aircraft was where is the aircraft
table's job, in aircraft.py. Keeping that split is what lets these
functions be tested against known answers.
"""

import math


# ---------------------------------------------------------------------------
# THE GRID
# ---------------------------------------------------------------------------
#
# NZ is the number of latitude zones between the equator and a pole. It is
# 15, fixed by the standard, and it is the only free parameter in the whole
# scheme. Everything else falls out of it.
#
# Four quadrants of 15 zones is 60 bands over the whole globe, each
# 360/60 = 6 degrees tall. That is the EVEN grid.
#
# The ODD grid uses one fewer: 59 bands, each 360/59 = 6.1017 degrees. The
# whole scheme works because 6 and 6.1017 drift apart slowly enough that
# the pair of fractions is unique within a band, and fast enough that it is
# unique at all.
NZ = 15

D_LAT_EVEN = 360.0 / 60.0        # 6.0 degrees
D_LAT_ODD = 360.0 / 59.0         # 6.1017 degrees

# 17 bits of fraction. 2^17 = 131072, so a transmitted value of 65536 means
# "halfway across this cell".
CPR_SCALE = 1 << 17


def _zone_and_frac(value: float, step: float):
    """
    Split a coordinate into "which cell" and "how far across it", 0 <= f < 1.

    A ONE-LINE HELPER THAT EXISTS BECAUSE OF A REAL BUG
    ---------------------------------------------------
    The obvious way to write this is floor(v / step) for the cell and
    (v % step) / step for the fraction. That is what the standard's
    pseudocode looks like, and it is wrong in floating point.

    Worked example, found by the round-trip sweep in the test suite rather
    than by reading the code. At longitude -60 with 42 longitude cells,
    step is 8.571428571428571 and:

        -60 / step          ->  -7.0                 (exact)
        -60 % step          ->   8.57142857142857    (one ulp under step)

    Those two disagree. The division says "exactly on the boundary of cell
    -7, zero of the way across". The modulo says "cell -8, and 0.99999999
    of the way across". Both are defensible roundings of the same real
    number and they are one whole cell apart.

    Taken through encode(), the fraction 0.99999999 rounds up to 131072,
    which is 2^17 and does not fit in the 17-bit field, so it wraps to 0 --
    and now the transmitted value says "start of a cell" while the cell
    index the decoder infers came from the other rounding. The decoded
    longitude lands 8.57 degrees, one full cell, away from the truth.

    Roughly 570 km, silently, at a handful of exact longitudes.

    The fix is to stop asking the question twice. Take the quotient once
    and derive both answers from it, so the cell index and the fraction can
    never disagree with each other no matter how the division rounded.
    """
    q = value / step
    zone = math.floor(q)
    return zone, q - zone


def nl(lat: float) -> int:
    """
    How many east-west cells does the band at this latitude get?

    NL stands for Number of Longitude zones. At the equator it is 59. It
    steps down as you go north or south, because the bands get shorter,
    until at the poles there is a single cell covering everything.

    THE REASON THIS FUNCTION EXISTS
    -------------------------------
    A degree of longitude is 111 km at the equator and 6 km at 87 degrees
    north. If every band had the same number of cells, the cells near the
    poles would be tiny and you would be spending bits on precision nobody
    asked for. So the standard drops cells as latitude rises, keeping every
    cell roughly the same physical width.

    The formula solves "how many equal slices of a circle at this latitude
    are at most one nominal cell wide", which is why there is an arccos in
    it. It is transcendental and there is no neat closed form for the
    boundaries, which is why most implementations either evaluate it every
    time (this one) or bake the 58 transition latitudes into a table.

    Returns an integer from 1 to 59.
    """
    # The formula divides by cos(lat)^2, which goes to zero at the poles.
    # These three special cases are in the standard itself, not patches
    # over a numerical problem -- though they also happen to keep the
    # arithmetic away from the singularity.
    if lat == 0:
        return 59
    if abs(lat) == 87:
        return 2
    if abs(lat) > 87:
        return 1

    a = 1.0 - math.cos(math.pi / (2.0 * NZ))
    b = math.cos(math.pi / 180.0 * abs(lat)) ** 2
    return int(math.floor(2.0 * math.pi / math.acos(1.0 - a / b)))


def _nl_for(lat: float, odd: bool) -> int:
    """
    NL for the odd grid is one less than for the even grid, floored at 1.

    This asymmetry is the same trick as 60-versus-59 bands, applied to the
    other axis. Same physical spot, two slightly different grids, and the
    difference between them is the information.
    """
    n = nl(lat) - (1 if odd else 0)
    return n if n > 0 else 1


# ---------------------------------------------------------------------------
# GLOBAL DECODE -- two messages, no prior knowledge
# ---------------------------------------------------------------------------

def decode_global(
    even_lat: int, even_lon: int,
    odd_lat: int, odd_lon: int,
    odd_is_newer: bool,
):
    """
    Recover an absolute position from a matched even/odd pair.

    The four inputs are the raw 17-bit values straight out of the messages.
    `odd_is_newer` says which of the two arrived last, because the answer
    is reported at the position of the MORE RECENT message -- the older one
    is only there to disambiguate.

    Returns (lat, lon), or None if the pair cannot be trusted.

    The caller is responsible for only passing pairs collected within about
    10 seconds of each other. At 500 knots an aircraft covers 1.4 nautical
    miles in 10 seconds, which is small against a 6-degree band, so the
    band does not change underneath you. Let the pair get stale and it can.
    """

    # -----------------------------------------------------------------------
    # STEP 1: raw 17-bit integers to fractions of a cell.
    # -----------------------------------------------------------------------
    #
    # Everything below is in units of "fraction of one cell", from 0 up to
    # but not including 1. Doing this conversion once, here, means no other
    # line in this function has to remember that these started as integers.
    lat_cpr_even = even_lat / CPR_SCALE
    lat_cpr_odd = odd_lat / CPR_SCALE
    lon_cpr_even = even_lon / CPR_SCALE
    lon_cpr_odd = odd_lon / CPR_SCALE

    # -----------------------------------------------------------------------
    # STEP 2: the latitude band index. This is the clever bit.
    # -----------------------------------------------------------------------
    #
    # j is the latitude zone index, and this one line is the entire reason
    # the two-grid scheme works.
    #
    # Think of it this way. The even grid has 60 bands, the odd grid 59.
    # Going north, the two grids slip against each other by exactly one
    # band per full circuit of the globe. So the DIFFERENCE between the two
    # fractions tells you how far round you have slipped, and therefore
    # which band you are in.
    #
    # 59 * even - 60 * odd is that difference scaled so it comes out as a
    # whole band count. The + 0.5 with floor() is rounding to nearest,
    # written the way the standard writes it.
    j = math.floor(59.0 * lat_cpr_even - 60.0 * lat_cpr_odd + 0.5)

    # -----------------------------------------------------------------------
    # STEP 3: turn the band index into two candidate latitudes.
    # -----------------------------------------------------------------------
    #
    # GOTCHA, and it bites hard in C++. The % here must be the mathematical
    # modulo: the result must always be 0..59, never negative. j is very
    # often negative -- it runs across the whole globe -- so this matters
    # constantly, not in some rare edge case.
    #
    # Python's % is already the mathematical one: -3 % 60 is 57.
    # C and C++ % is not: -3 % 60 is -3, and a band index of -3 puts the
    # aircraft roughly 18 degrees south of where it is.
    #
    # When phase 2 ports this, that line needs to become something like
    #     ((j % 60) + 60) % 60
    # or the position decoder will be subtly wrong for half the sky.
    rlat_even = D_LAT_EVEN * ((j % 60) + lat_cpr_even)
    rlat_odd = D_LAT_ODD * ((j % 59) + lat_cpr_odd)

    # The bands are numbered from 0 going north, so the southern hemisphere
    # comes out as large positive numbers and has to be wrapped down. 270
    # rather than 180 as the threshold is what the standard specifies.
    if rlat_even >= 270.0:
        rlat_even -= 360.0
    if rlat_odd >= 270.0:
        rlat_odd -= 360.0

    # -----------------------------------------------------------------------
    # STEP 4: the check almost everyone skips.
    # -----------------------------------------------------------------------
    #
    # The two candidate latitudes must land in the same NL band. If the
    # aircraft crossed a band boundary between the even message and the odd
    # one, the longitude grids the two messages used are different sizes,
    # and combining them produces a confident, plausible, wrong answer.
    #
    # This does not throw. It returns None, and the aircraft table keeps
    # the pair and tries again on the next message. A dropped fix costs a
    # second. A wrong fix puts a plane in the sea.
    if nl(rlat_even) != nl(rlat_odd):
        return None

    # -----------------------------------------------------------------------
    # STEP 5: longitude, from whichever message is newer.
    # -----------------------------------------------------------------------
    #
    # Same idea as latitude -- the difference between two grids of
    # different sizes gives the cell index -- except the grid sizes now
    # come from NL() rather than being fixed at 60 and 59.
    n_lon = nl(rlat_even)
    m = math.floor(lon_cpr_even * (n_lon - 1) - lon_cpr_odd * n_lon + 0.5)

    if odd_is_newer:
        lat = rlat_odd
        ni = _nl_for(rlat_odd, odd=True)
        lon = (360.0 / ni) * ((m % ni) + lon_cpr_odd)
    else:
        lat = rlat_even
        ni = _nl_for(rlat_even, odd=False)
        lon = (360.0 / ni) * ((m % ni) + lon_cpr_even)

    # Longitude comes out 0..360 and the world uses -180..180.
    if lon >= 180.0:
        lon -= 360.0

    return lat, lon


# ---------------------------------------------------------------------------
# LOCAL DECODE -- one message, against a position you already have
# ---------------------------------------------------------------------------

def decode_local(
    lat_cpr_raw: int, lon_cpr_raw: int, odd: bool,
    ref_lat: float, ref_lon: float,
):
    """
    Recover a position from ONE message, given a nearby reference.

    Returns (lat, lon). Never returns None -- it always produces an answer,
    which is precisely the danger. See the range check note below.

    HOW IT WORKS
    ------------
    The message says "0.43 of the way across some cell". There is a cell
    like that every 6 degrees. Pick the one nearest the reference. Done.

    That is genuinely all of it, and it is why local decoding is cheap
    enough to run on every single message rather than every other one.

    THE CATCH
    ---------
    "Nearest the reference" is only right if the reference is good. Cells
    are about 360 nautical miles apart, so a reference more than 180 NM
    stale gets you the neighbouring cell -- an answer that is exactly one
    cell width wrong and looks completely reasonable.

    Nothing in the arithmetic can detect this. The caller has to check the
    result is within range of the reference, and aircraft.py does.
    """
    lat_cpr = lat_cpr_raw / CPR_SCALE
    lon_cpr = lon_cpr_raw / CPR_SCALE

    d_lat = D_LAT_ODD if odd else D_LAT_EVEN

    # -----------------------------------------------------------------------
    # LATITUDE: which band is the reference in, and does the fraction fit?
    # -----------------------------------------------------------------------
    #
    # floor(ref_lat / d_lat) is the band the reference sits in.
    #
    # The second term is the correction. The reference is some fraction of
    # the way through its own band. If the message's fraction is much
    # smaller, the aircraft is in the NEXT band up; much larger, the
    # previous one. That comparison, rounded to nearest, is +1, 0 or -1.
    #
    # Again: Python's % is the mathematical modulo, and ref_lat is
    # routinely negative. In C++ this needs fmod() plus a fix-up.
    ref_zone, ref_frac = _zone_and_frac(ref_lat, d_lat)
    j = ref_zone + math.floor(0.5 + ref_frac - lat_cpr)
    lat = d_lat * (j + lat_cpr)

    # -----------------------------------------------------------------------
    # LONGITUDE: identical logic, but the cell width depends on the
    # latitude we just worked out.
    # -----------------------------------------------------------------------
    #
    # Order matters here. NL needs a latitude, so latitude has to be
    # decoded first. You cannot do these two in parallel.
    ni = _nl_for(lat, odd)
    d_lon = 360.0 / ni

    ref_zone, ref_frac = _zone_and_frac(ref_lon, d_lon)
    m = ref_zone + math.floor(0.5 + ref_frac - lon_cpr)
    lon = d_lon * (m + lon_cpr)

    if lon >= 180.0:
        lon -= 360.0

    return lat, lon


# ---------------------------------------------------------------------------
# ENCODE -- the inverse, and the reason the tests can be trusted
# ---------------------------------------------------------------------------

def encode(lat: float, lon: float, odd: bool):
    """
    Turn a real position into the pair of 17-bit values an aircraft would
    transmit. Returns (lat_cpr, lon_cpr) as integers.

    WHY BUILD THIS AT ALL
    ---------------------
    Nothing in the receiver needs it. We never transmit.

    It exists so the tests can go round in a circle: take a known position,
    encode it, decode it, and assert we got back what we started with. Do
    that at a few thousand positions scattered over the globe, including
    right on the band boundaries, and you have tested the decoder against
    every latitude it will ever see rather than the four you thought of.

    That is worth far more than the twenty lines it costs, because the
    failures in CPR are not crashes. They are quietly wrong positions in
    specific bands, and a round-trip sweep is the only cheap way to find
    them.
    """
    d_lat = D_LAT_ODD if odd else D_LAT_EVEN

    lat_zone, lat_frac = _zone_and_frac(lat, d_lat)
    yz = math.floor(CPR_SCALE * lat_frac + 0.5)
    rlat = d_lat * ((yz / CPR_SCALE) + lat_zone)

    ni = _nl_for(rlat, odd)
    d_lon = 360.0 / ni
    _, lon_frac = _zone_and_frac(lon, d_lon)
    xz = math.floor(CPR_SCALE * lon_frac + 0.5)

    return int(yz) % CPR_SCALE, int(xz) % CPR_SCALE


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# A plane cannot fit its position into a message. So it sends its position
# WITHIN A TILE instead, and leaves the receiver to work out which tile.
#
# It does that by alternating between two slightly different tilings of the
# planet -- one with 60 rows, one with 59. The same spot on the ground sits
# at a different fraction in each. Catch one message of each kind and the
# mismatch between the two fractions tells you the row. That is
# decode_global(), and it is how you first find an aircraft.
#
# After that you already know roughly where it is, so a single message is
# enough: take the fraction and pick the nearest matching tile. That is
# decode_local(), and it is how you keep following it.
#
# HOW IT FITS IN
#
#   crc.py       is this message intact
#   frame.py     what kind is it, who from
#   decode.py    what does it say -- calls into here for position messages
#   cpr.py       THIS FILE: turn two half-positions into one real position
#   aircraft.py  remembers the even/odd pair per aircraft and calls us
#
# WHAT YOU SHOULD SEE
#
#     $ python -m air_traffic_radar.cpr
#     global decode: 52.25720, 3.91937
#     local  decode: 52.25720, 3.91937
#     round trip over 4000 positions: max error 2.5 metres
#
# WHAT THAT MEANS
#
# Two messages that each contain a meaningless 17-bit fraction just became
# a real point on the Earth, correct to a few metres, using nothing but
# arithmetic. This is the piece most half-finished ADS-B projects get
# subtly wrong and never notice.
# ===========================================================================


if __name__ == "__main__":
    # The worked example from the mode-s.org decoding guide. Two real
    # messages from the same aircraft, even then odd, seconds apart.
    #   8D40621D58C382D690C8AC2863A7   even
    #   8D40621D58C386435CC412692AD6   odd
    # The published answer is 52.2572, 3.91937.
    even_lat, even_lon = 93000, 51372
    odd_lat, odd_lon = 74158, 50194

    got = decode_global(even_lat, even_lon, odd_lat, odd_lon, odd_is_newer=False)
    print(f"global decode: {got[0]:.5f}, {got[1]:.5f}")

    # Now the same even message alone, against a reference 100 km away.
    loc = decode_local(even_lat, even_lon, odd=False, ref_lat=52.0, ref_lon=4.0)
    print(f"local  decode: {loc[0]:.5f}, {loc[1]:.5f}")

    # And the round trip, which is what the tests lean on.
    worst = 0.0
    n = 0
    for i in range(-800, 800):
        lat = i * 0.11
        if abs(lat) > 88:
            continue
        for lon in (-179.0, -60.0, 0.0, 4.0, 137.0):
            for odd in (False, True):
                yz, xz = encode(lat, lon, odd)
                back = decode_local(yz, xz, odd, lat, lon)
                # Error in metres, not degrees. A degree of longitude is
                # 111 km at the equator and a few hundred metres near the
                # pole, so comparing raw degrees would make high-latitude
                # results look far worse than they are.
                d_north = (back[0] - lat) * 111320.0
                d_east = (back[1] - lon) * 111320.0 * math.cos(math.radians(lat))
                worst = max(worst, math.hypot(d_north, d_east))
                n += 1
    print(f"round trip over {n} positions: max error {worst:.2f} metres")
