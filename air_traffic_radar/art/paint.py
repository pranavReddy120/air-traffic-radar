"""Paint a measured aircraft profile in an airline's colours.

The shape file carries geometry only. This file carries no geometry at all.
Everything an airline needs is a handful of colours and one split height,
which is what makes adding a carrier one line of data instead of new art.
"""

from air_traffic_radar.art.a320 import A320


def _shade(hexcol, f):
    h = hexcol.lstrip("#")
    rgb = [int(h[i:i+2], 16) for i in (0, 2, 4)]
    out = [max(0, min(255, int(c*f if f <= 1 else c + (255-c)*(f-1)))) for c in rgb]
    return "#%02X%02X%02X" % tuple(out)


def render(shape, livery, width=1000, pad=0.012, mirror=False):
    """
    Draw the shape in the airline's colours. SVG markup out.

    mirror=True turns the aircraft round to face right, which is what the
    display does to match the aircraft's actual heading. The titles are laid
    out AFTER the flip rather than being caught by it, because mirrored
    lettering is the one thing on an aircraft that reads as broken -- windows,
    doors and cheatlines are near-symmetric and reversing them is invisible.

    On the hardware this is the same problem solved a different way: a sprite
    is a bitmap, so the firmware mirrors the whole thing and then mirrors one
    small rectangle back. Here the picture is still geometry when it is drawn,
    so the titles can simply be placed correctly the first time.
    """
    L = width
    y0, y1 = shape["y_min"] - pad, shape["y_max"] + pad
    H = (y1 - y0) * L
    CY = -y0 * L
    X0 = pad * L
    W = L * (1 + 2*pad)

    def pts(poly):
        return " ".join(f"{X0+x*L:.2f},{CY+y*L:.2f}" for x, y in poly)

    base   = livery["base"]
    belly  = livery["belly"]
    tail   = livery["tail"]
    eng    = livery["engine"]
    stripe = livery.get("stripe")
    split  = livery.get("split", 0.62)

    edge     = _shade(base, 0.62)
    wing_top = _shade(base, 0.90)
    wing_lo  = _shade(base, 0.74)
    eng_dark = _shade(eng, 0.72)

    o = []
    a = o.append
    a(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.0f} {H:.0f}" '
      f'width="{W:.0f}" height="{H:.0f}">')
    a('<defs>')
    a(f'<clipPath id="hull"><polygon points="{pts(shape["fuselage"])}"/></clipPath>')
    a(f'<linearGradient id="hullshade" x1="0" y1="0" x2="0" y2="1">'
      f'<stop offset="0" stop-color="#FFFFFF" stop-opacity="0.30"/>'
      f'<stop offset="0.45" stop-color="#FFFFFF" stop-opacity="0"/>'
      f'<stop offset="1" stop-color="#000000" stop-opacity="0.16"/></linearGradient>')
    a('</defs>')

    # Everything from here to the wordmark is the aeroplane, and it is the
    # only part that gets turned round.
    if mirror:
        a(f'<g transform="translate({W:.0f},0) scale(-1,1)">')

    # ---- far-side wing, ghosted behind the hull ----
    far = [(x, y - 0.028) for x, y in shape["wing"]]
    a(f'<polygon points="{pts(far)}" fill="{_shade(base,0.66)}" opacity="0.85"/>')

    # ---- tail surfaces ----
    a(f'<polygon points="{pts(shape["fin"])}" fill="{tail}" '
      f'stroke="{_shade(tail,0.72)}" stroke-width="1"/>')

    # ---- hull ----
    a(f'<polygon points="{pts(shape["fuselage"])}" fill="{base}"/>')
    ys = [y for _, y in shape["fuselage"]]
    top, bot = min(ys), max(ys)
    sy = CY + (top + (bot - top) * split) * L
    a('<g clip-path="url(#hull)">')
    a(f'<rect x="0" y="{sy:.1f}" width="{W}" height="{H}" fill="{belly}"/>')
    if stripe:
        a(f'<rect x="0" y="{sy-0.0075*L:.1f}" width="{W}" height="{0.0075*L:.1f}" fill="{stripe}"/>')
    # window row
    x0, x1, wy = shape["window_row"]
    n = int((x1 - x0) * 118)
    for i in range(n):
        wx = X0 + (x0 + (x1-x0)*i/n) * L
        a(f'<rect x="{wx:.1f}" y="{CY+wy*L:.1f}" width="{0.0032*L:.1f}" '
          f'height="{0.0052*L:.1f}" rx="{0.0014*L:.1f}" fill="{_shade(base,0.30)}"/>')
    # doors
    for dx in shape["doors"]:
        a(f'<rect x="{X0+(dx-0.008)*L:.1f}" y="{CY-0.0330*L:.1f}" '
          f'width="{0.016*L:.1f}" height="{0.0290*L:.1f}" rx="{0.006*L:.1f}" '
          f'fill="none" stroke="{_shade(base,0.72)}" stroke-width="1.1"/>')
    a(f'<polygon points="{pts(shape["cockpit"])}" fill="{_shade(base,0.22)}"/>')
    a(f'<rect x="0" y="0" width="{W}" height="{H}" fill="url(#hullshade)"/>')
    a('</g>')
    a(f'<polygon points="{pts(shape["fuselage"])}" fill="none" stroke="{edge}" '
      f'stroke-width="1.2" stroke-linejoin="round"/>')

    # ---- wing-body fairing, engine, near wing ----
    a(f'<polygon points="{pts(shape["fairing"])}" fill="{belly}" '
      f'stroke="{_shade(belly,0.8)}" stroke-width="0.9"/>')
    a(f'<polygon points="{pts(shape["stab"])}" fill="{_shade(tail,1.18)}" '
      f'stroke="{_shade(tail,0.66)}" stroke-width="1.1"/>')
    a(f'<polygon points="{pts(shape["wing"])}" fill="{wing_top}" '
      f'stroke="{edge}" stroke-width="1.2"/>')
    a(f'<polygon points="{pts(shape["pylon"])}" fill="{wing_lo}" '
      f'stroke="{edge}" stroke-width="1"/>')
    a(f'<polygon points="{pts(shape["nacelle"])}" fill="{eng}" '
      f'stroke="{eng_dark}" stroke-width="1"/>')
    # intake lip
    nx = [x for x, _ in shape["nacelle"]]
    a(f'<ellipse cx="{X0+0.306*L:.1f}" cy="{CY+0.0680*L:.1f}" '
      f'rx="{0.0055*L:.1f}" ry="{0.0155*L:.1f}" fill="{eng_dark}"/>')

    if mirror:
        a('</g>')

    # ---- wordmark ----
    #
    # Placed after the flip closes, so it is never reversed. When the
    # aircraft faces right the nose is at the right-hand edge, so the titles
    # are anchored by their END at the same distance from the nose they
    # would have had facing left.
    if livery.get("name"):
        fs = 0.0250 * L
        tx = (W - X0 - 0.190 * L) if mirror else (X0 + 0.190 * L)
        a(f'<text x="{tx:.1f}" y="{CY-0.0295*L:.1f}" '
          f'text-anchor="{"end" if mirror else "start"}" '
          f'font-family="{livery.get("font","Helvetica, Arial, sans-serif")}" '
          f'font-weight="700" font-size="{fs:.1f}" '
          f'fill="{livery.get("text", belly)}">{livery["name"]}</text>')

    a('</svg>')
    return "".join(o)


# ---------------------------------------------------------------------------
# THE LIVERY TABLE
# ---------------------------------------------------------------------------
#
# This is the file's whole argument, made concrete. A livery is ten fields,
# so adding a carrier is one line rather than a new drawing, and the same line
# works for every airframe in the shape table.
#
#   base    the main fuselage colour
#   belly   below the split
#   split   where the two meet, as a fraction of fuselage depth
#   stripe  an optional cheatline sitting on the split
#   tail    fin and horizontal stabiliser
#   engine  nacelle
#   text    the titles
#
# Colours are approximations taken by eye, close enough to be recognised at
# panel size and not close enough to be a trademark reproduction. Ordered by
# how often the carrier shows up in the OpenSky sample, so the common ones are
# easy to find.

def _livery(name, base, belly, tail, engine, text, split=0.74, stripe=None,
            font="Helvetica, Arial, sans-serif"):
    return dict(name=name, base=base, belly=belly, tail=tail, engine=engine,
                text=text, split=split, stripe=stripe, font=font)


LIVERIES = {
    # -- most common in the sample ------------------------------------------
    "EZY": _livery("easyJet",    "#FFFFFF", "#FF6600", "#FF6600", "#FF6600", "#FF6600", .82),
    "BAW": _livery("BRITISH AIRWAYS", "#FFFFFF", "#1D2A56", "#1D2A56", "#1D2A56", "#1D2A56", .70, "#C8102E"),
    "RYR": _livery("RYANAIR",    "#FFFFFF", "#073590", "#F1C400", "#FFFFFF", "#073590", .72),
    "AFR": _livery("AIRFRANCE",  "#FFFFFF", "#002157", "#002157", "#FFFFFF", "#002157", .80, "#E1000F"),
    "DLH": _livery("Lufthansa",  "#F2F2F0", "#D6D6D4", "#05164D", "#D6D6D4", "#05164D", .66),
    "SWR": _livery("SWISS",      "#FFFFFF", "#D8D8D6", "#E1001A", "#FFFFFF", "#E1001A", .78),
    "VIR": _livery("virgin atlantic", "#FFFFFF", "#E10A0A", "#E10A0A", "#E10A0A", "#E10A0A", .70),
    "GWI": _livery("germanwings","#FFFFFF", "#E2E2E0", "#6B1F3B", "#6B1F3B", "#6B1F3B", .80),
    "KLM": _livery("KLM",        "#00A1DE", "#003E7E", "#00A1DE", "#E8E8E8", "#FFFFFF", .78),
    "NAX": _livery("norwegian",  "#FFFFFF", "#E4E7EA", "#D81939", "#FFFFFF", "#D81939", .80),
    "MON": _livery("monarch",    "#FFFFFF", "#002B5C", "#FFC72C", "#FFFFFF", "#002B5C", .74),
    "EIN": _livery("Aer Lingus", "#FFFFFF", "#E2E2E0", "#008A5B", "#008A5B", "#008A5B", .75),
    "THY": _livery("TURKISH",    "#FFFFFF", "#E2E2E0", "#C8102E", "#FFFFFF", "#C8102E", .76),
    "TRA": _livery("transavia",  "#FFFFFF", "#00B04F", "#00B04F", "#00B04F", "#00B04F", .78),
    "AAL": _livery("AmericanAirlines", "#E4E7EA", "#D2D6DA", "#0B3D91", "#D2D6DA", "#0B3D91", .68, "#C8102E"),
    "UAL": _livery("UNITED",     "#FFFFFF", "#005DAA", "#005DAA", "#005DAA", "#005DAA", .70),
    "TOM": _livery("TUI",        "#FFFFFF", "#003D7D", "#E30613", "#FFFFFF", "#003D7D", .72),
    "VLG": _livery("vueling",    "#FFFFFF", "#F1C400", "#F1C400", "#FFFFFF", "#575756", .82),
    "BEL": _livery("brussels airlines", "#FFFFFF", "#003E7E", "#003E7E", "#FFFFFF", "#003E7E", .78),
    "CFG": _livery("Condor",     "#FFFFFF", "#FFD900", "#FFD900", "#FFFFFF", "#003E7E", .76),
    "AUA": _livery("Austrian",   "#FFFFFF", "#E2E2E0", "#C8102E", "#C8102E", "#C8102E", .78),
    "AFL": _livery("Aeroflot",   "#FFFFFF", "#00308F", "#00308F", "#FFFFFF", "#00308F", .74, "#EF3340"),
    "IBE": _livery("IBERIA",     "#FFFFFF", "#E2E2E0", "#D7192D", "#FFFFFF", "#D7192D", .78, "#F5B335"),
    "TAP": _livery("tap",        "#FFFFFF", "#E2E2E0", "#00805F", "#00805F", "#00805F", .78, "#E30613"),
    "SAS": _livery("SAS",        "#FFFFFF", "#003D7D", "#003D7D", "#003D7D", "#003D7D", .72),
    "WZZ": _livery("wizzair",    "#FFFFFF", "#C6007E", "#C6007E", "#C6007E", "#C6007E", .78),
    "CPA": _livery("CATHAY",     "#F4F4F2", "#E2E2DE", "#006564", "#006564", "#006564", .72),

    # -- the carriers phase 4 will actually see over Waterloo ---------------
    "ACA": _livery("AIR CANADA", "#FFFFFF", "#E2E2E0", "#1A1A1A", "#1A1A1A", "#1A1A1A", .78, "#D32F2F"),
    "WJA": _livery("WestJet",    "#FFFFFF", "#0F4C81", "#0F4C81", "#0F4C81", "#0F4C81", .72),
    "TSC": _livery("Air Transat","#FFFFFF", "#0033A0", "#0033A0", "#FFFFFF", "#0033A0", .76),
    "POE": _livery("PORTER",     "#FFFFFF", "#1A1A1A", "#1A1A1A", "#FFFFFF", "#1A1A1A", .78),
}

# An airline we have no colours for. Grey, and obviously grey, so it reads as
# "we do not know" rather than as a real scheme.
UNKNOWN = _livery(None, "#B8BDC2", "#9AA0A6", "#7C838A", "#9AA0A6", "#5F666C", .72)


def livery_for(designator):
    """Colours for an airline designator, falling back to plain grey."""
    return LIVERIES.get((designator or "").upper(), UNKNOWN)


def svg_for(designator, width=1000, mirror=False):
    """The whole thing in one call: designator in, SVG markup out."""
    return render(A320, livery_for(designator), width=width, mirror=mirror)


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It colours in an outline. a320.py says where the fuselage, wings, fin and
# engine are; this file says what colour each of them is for a given airline,
# and writes out an SVG.
#
# The split is the point. Storing finished pictures means 12 shapes times 30
# airlines is 360 drawings, and adding one carrier is twelve more. Storing
# geometry and colour separately means adding a carrier is the one line you
# can see in LIVERIES above.
#
# WHERE IT IS USED
#
# The browser radar's overhead panel, for any aircraft the artwork catalogue
# has no photograph for -- which on European traffic is most of them, since
# the catalogue covers Air Canada, United and WestJet. It is a schematic and
# it looks like one. When assets.py does have a picture, that wins.
# ===========================================================================


if __name__ == "__main__":
    import sys
    who = sys.argv[1].upper() if len(sys.argv) > 1 else "BAW"
    print(svg_for(who))
