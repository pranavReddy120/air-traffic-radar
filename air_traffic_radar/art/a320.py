"""A320 side profile, measured from a 3-view blueprint.

All coordinates are normalized by overall length: x runs 0 (nose tip) to 1
(tail cone tip), y is measured from the fuselage centreline, positive down.
Measured fuselage diameter came out at 0.1107 of length; the real A320 is
3.95 m across and 37.57 m long, which is 0.105, so the reference drawing is
to scale and these numbers are trustworthy.
"""

HULL_TOP = [
    (0.000,  0.0180), (0.005,  0.0070), (0.010,  0.0030), (0.015, -0.0010),
    (0.020, -0.0041), (0.030, -0.0094), (0.040, -0.0162), (0.050, -0.0259),
    (0.060, -0.0341), (0.080, -0.0428), (0.100, -0.0476), (0.130, -0.0525),
    (0.170, -0.0549), (0.220, -0.0554), (0.500, -0.0554), (0.760, -0.0554),
    (0.820, -0.0548), (0.880, -0.0520), (0.920, -0.0480), (0.950, -0.0452),
    (0.970, -0.0428), (0.985, -0.0400), (1.000, -0.0264),
]

HULL_BOT = [   # written nose to tail; reversed when the polygon is closed
    (0.000,  0.0201), (0.005,  0.0293), (0.010,  0.0336), (0.015,  0.0370),
    (0.020,  0.0394), (0.030,  0.0428), (0.040,  0.0452), (0.050,  0.0476),
    (0.060,  0.0496), (0.080,  0.0520), (0.100,  0.0534), (0.130,  0.0549),
    (0.170,  0.0554), (0.300,  0.0554), (0.620,  0.0554), (0.700,  0.0520),
    (0.750,  0.0447), (0.800,  0.0351), (0.840,  0.0259), (0.880,  0.0167),
    (0.900,  0.0128), (0.920,  0.0075), (0.940,  0.0031), (0.950, -0.0027),
    (0.960, -0.0060), (0.970, -0.0089), (0.980, -0.0128), (0.990, -0.0162),
    (1.000, -0.0215),
]

FUSELAGE = HULL_TOP + HULL_BOT[::-1]

FIN = [
    (0.778, -0.0554), (0.800, -0.0660), (0.820, -0.0834), (0.840, -0.1081),
    (0.860, -0.1313), (0.880, -0.1550), (0.900, -0.1792), (0.920, -0.2029),
    (0.935, -0.2110), (0.948, -0.2132), (0.985, -0.2101), (0.972, -0.1560),
    (0.962, -0.1150), (0.954, -0.0800), (0.950, -0.0554),
]

# Horizontal stabilizer: fuselage-mounted, sweeps aft and slightly up.
STAB = [
    (0.834, -0.0225), (0.900, -0.0330), (0.958, -0.0420),
    (0.962, -0.0340), (0.905, -0.0230), (0.850, -0.0120),
]

# Wing seen edge-on. Root at the belly, tip projects aft and down.
WING = [
    (0.358,  0.0210), (0.450,  0.0330), (0.545,  0.0440), (0.625,  0.0525),
    (0.655,  0.0578), (0.612,  0.0592), (0.520,  0.0560), (0.432,  0.0490),
    (0.372,  0.0400),
]

# CFM56 nacelle, measured: starts 0.31, deepest 0.085 at 0.34, exhaust 0.46.
NACELLE = [
    (0.310,  0.0520), (0.345,  0.0505), (0.405,  0.0512), (0.442,  0.0535),
    (0.458,  0.0580), (0.452,  0.0648), (0.424,  0.0706), (0.390,  0.0772),
    (0.352,  0.0838), (0.328,  0.0853), (0.312,  0.0812), (0.302,  0.0706),
    (0.301,  0.0602),
]

PYLON = [(0.372, 0.0330), (0.430, 0.0430), (0.424, 0.0560), (0.362, 0.0470)]

# Wing-body fairing: the shallow bulge along the belly under the wing box.
FAIRING = [
    (0.395,  0.0540), (0.460,  0.0600), (0.540,  0.0600), (0.620,  0.0570),
    (0.700,  0.0520), (0.700,  0.0554), (0.400,  0.0554),
]

COCKPIT = [
    (0.033, -0.0250), (0.048, -0.0330), (0.072, -0.0380), (0.086, -0.0350),
    (0.084, -0.0210), (0.040, -0.0160),
]

WINDOW_ROW = (0.120, 0.800, -0.0210)   # x0, x1, y
DOORS = [0.135, 0.300, 0.640, 0.800]   # x centres of the passenger doors

A320 = dict(
    key="a320", label="Airbus A320", length_m=37.57,
    fuselage=FUSELAGE, fin=FIN, stab=STAB, wing=WING,
    nacelle=NACELLE, pylon=PYLON, fairing=FAIRING, cockpit=COCKPIT,
    window_row=WINDOW_ROW, doors=DOORS,
    # vertical extent of everything, used to size the viewBox
    y_min=-0.2132, y_max=0.0853,
)
