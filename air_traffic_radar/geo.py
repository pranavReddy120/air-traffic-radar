"""
geo.py -- distance, bearing, and where to put a blip on a round screen.

WHY THIS IS ITS OWN FILE, AND WHY IT IS PYTHON
----------------------------------------------
Three separate things need it, and two of them do not exist yet:

  * the aircraft table, to sanity-check a decoded position against the
    previous one -- if the aircraft apparently moved 400 miles in two
    seconds, the position is wrong
  * the browser radar, to place a dot
  * the hardware radar, to place the same dot on a 240x240 LCD

The plan calls for writing this in Python rather than JavaScript
specifically so the third one can reuse it instead of reimplementing it.
Two copies of the same trigonometry drift apart, and the version that
drifts is always the one you are not looking at.

Everything here is pure. Numbers in, numbers out.
"""

import math

# The Earth is not a sphere, but for a radar scope with a range of a few
# hundred miles it is close enough that the difference is smaller than the
# dot you are about to draw. Mean radius, in nautical miles.
#
# Nautical miles rather than kilometres because aviation is in nautical
# miles throughout -- speeds are knots, which are nautical miles per hour,
# so using anything else means a conversion at every boundary.
EARTH_RADIUS_NM = 3440.065


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Great-circle distance between two points, in nautical miles.

    The obvious formula -- the spherical law of cosines -- is one line
    shorter and loses all its precision at short distances, because it
    feeds a number very close to 1 into arccos, where the derivative is
    infinite. Two aircraft positions a second apart are exactly that case.

    The haversine form works with half-angles and sines instead, which
    stays well conditioned right down to zero separation. That is the whole
    reason it has a name.
    """
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)

    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_NM * math.asin(math.sqrt(a))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Initial bearing from point 1 to point 2, degrees clockwise from north.

    "Initial" because a great-circle track changes bearing as you fly it.
    Over radar ranges the change is negligible; over an ocean it is not,
    which is why long-haul routes look bent on a flat map.
    """
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dl = math.radians(lon2 - lon1)

    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360.0


def to_radar_xy(
    lat: float, lon: float,
    ref_lat: float, ref_lon: float,
    range_nm: float, radius_px: float,
):
    """
    Where does this aircraft go on a round radar scope centred on us?

    Returns (x, y) in pixels relative to the centre, with y increasing
    DOWNWARD because that is how every screen coordinate system on Earth
    works, and (True/False) for whether it is inside the scope at all.

    The whole function is: work out distance and bearing, scale the
    distance to pixels, convert polar to cartesian. About ten lines, and it
    is the only real geometry the display needs.

    THE ONE THING TO GET RIGHT
    --------------------------
    Bearing is clockwise from north. Screen angles are anticlockwise from
    the positive x axis, which points right. So north is "up", which is
    negative y, and the conversion is sin for x and MINUS cos for y --
    not the cos/sin you would write from habit.

    Getting this wrong produces a scope that looks completely plausible and
    is mirrored, or rotated 90 degrees. It is worth drawing two known
    points to check rather than trusting the algebra.
    """
    distance = haversine_nm(ref_lat, ref_lon, lat, lon)
    bearing = math.radians(bearing_deg(ref_lat, ref_lon, lat, lon))

    scale = radius_px / range_nm
    x = distance * scale * math.sin(bearing)
    y = -distance * scale * math.cos(bearing)

    return x, y, distance <= range_nm


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# Given two points on the Earth it tells you how far apart they are and
# which way you would set off. Given an aircraft and your own position it
# tells you which pixel to light up on a round screen.
#
# The distance function is doing double duty. Its obvious job is drawing.
# Its less obvious job is catching bad decodes: if a decoded position
# implies an aircraft moved 400 nautical miles in two seconds, the position
# is wrong, and this is how the aircraft table notices.
#
# WHAT YOU SHOULD SEE
#
#     $ python -m air_traffic_radar.geo
#     Waterloo to Toronto Pearson: 41.9 NM, bearing 073 degrees
#     on a 240 px scope at 250 NM range: x = +19.2, y = -6.0, on screen
# ===========================================================================


if __name__ == "__main__":
    # University of Waterloo, and Toronto Pearson.
    wat_lat, wat_lon = 43.4723, -80.5449
    yyz_lat, yyz_lon = 43.6777, -79.6248

    d = haversine_nm(wat_lat, wat_lon, yyz_lat, yyz_lon)
    b = bearing_deg(wat_lat, wat_lon, yyz_lat, yyz_lon)
    print(f"Waterloo to Toronto Pearson: {d:.1f} NM, bearing {b:03.0f} degrees")

    x, y, on = to_radar_xy(yyz_lat, yyz_lon, wat_lat, wat_lon, 250.0, 120.0)
    print(
        f"on a 240 px scope at 250 NM range: "
        f"x = {x:+.1f}, y = {y:+.1f}, {'on screen' if on else 'off screen'}"
    )
