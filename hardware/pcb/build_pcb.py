#!/usr/bin/env python3
"""Build the sky1090 desk-unit carrier PCB from the schematic netlist, via the
KiCad 9 pcbnew Python API. Run with KiCad's bundled python:

  /Applications/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 build_pcb.py

It: loads each part's footprint, places the mechanically-fixed parts (WS2812 ring,
encoder, status LEDs, USB-C) at their true case coordinates from cad/build_cases.py,
auto-grids the small SMD parts in the area under the round display, puts the tall
through-hole parts around the edges, assigns every net, draws a provisional rounded
outline + 4x M3 mounting holes, and pours GND on both copper layers.

PROVISIONAL: outline + tall-part placement must be reconciled with the Onshape
carrier model (corner-boss clearance, display standoff gap, module M2 holes) before
ordering. This board is for routing + electrical verification.
"""
import math, re, sys, os
import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
NET  = "/tmp/board.net"
OUT  = os.path.join(HERE, "sky1090_carrier.kicad_pcb")
FPB  = "/Applications/KiCad.app/Contents/SharedSupport/footprints"

# case coord system (mm, +Y up, origin = case centre) -> board coords (+Y down)
OX, OY = 150.0, 150.0
def T(x, y):
    return pcbnew.VECTOR2I(pcbnew.FromMM(OX + x), pcbnew.FromMM(OY - y))

# ---------------------------------------------------------------- netlist parse
txt = open(NET).read()
comps = {}   # ref -> (value, libid)
for m in re.finditer(r'\(comp \(ref "([^"]*)"\)\s*\(value "([^"]*)"\)(?:\s*\(footprint "([^"]*)"\))?', txt):
    comps[m.group(1)] = (m.group(2), m.group(3) or "")
pad_net = {}   # (ref, pad) -> net
net_names = set()
for blk in re.split(r'\(net \(code', txt)[1:]:
    nm = re.search(r'\(name "([^"]*)"\)', blk)
    if not nm: continue
    name = nm.group(1); net_names.add(name)
    for r, p in re.findall(r'\(node \(ref "([^"]*)"\) \(pin "([^"]*)"', blk):
        pad_net[(r, p)] = name
print(f"parsed {len(comps)} comps, {len(net_names)} nets")

# ---------------------------------------------------------------- placement map
# GENEROUS board: the case will be resized to fit the board (user's call), so we
# give every part real clearance instead of cramming into the old 92mm case.
OUTLINE = (-45, -56, 45, 65, 9)      # x0,y0,x1,y1,corner-r (~90 x 121 mm)
# top edge at y=65 keeps ALL USB-C pads on-board (front pads sit 3.08mm above J2's
# origin at y=60) while the receptacle shell overhangs -> opening flush at the case wall.
MOUNT = [(-40, -50), (40, -50), (-40, 50), (40, 50)]   # 4-corner M3 standoffs
# fixed (mechanically constrained) positions in case coords, +Y up; (x, y, rot)
place = {}
RINGR, RINGCY = 40.0, 12.0            # ring radius, centre y (display centre)
for i in range(12):
    a = math.radians(i * 30)          # i=0 at top, clockwise; all LEDs upright
    place[f"D{i+1}"] = (RINGR*math.sin(a), RINGCY + RINGR*math.cos(a), 0)
place["RE1"] = (-18, -41, 0)          # encoder (knob through faceplate; pulled in from edge)
place["D13"] = (14, 55, 0)            # RX status LED (panel pos)
place["D14"] = (24, 55, 0)            # TFC status LED (panel pos)
place["J2"]  = (0, 60, 0)            # USB-C on top edge (clear above ring top LED D1)
# central cluster under the display (low-profile SMD + the flat module connector)
place["U1"]  = (-9, 6, 0)             # PCF8575
place["U3"]  = (13, 6, 0)             # 74AHCT125
place["J1"]  = (0, -10, 0)            # module link header (cable up to display)
# top area between ring and top edge
place["F1"]  = (-6, 44, 0)            # PTC fuse (USB-C entry, clear of ring)
place["D15"] = (6, 44, 0)             # TVS (USB-C entry, clear of ring)
# lower strip, spread out with room
place["C5"]  = (-36, -30, 0)          # 1000uF bulk (electrolytic, left side)
place["U2"]  = (24, -38, 0)           # compass breakout (pulled well in from bottom edge)
place["C2"]  = (14, -42, 0)           # compass decoupling
place["J4"]  = (4, -42, 90)           # toggle pigtail
place["J3"]  = (36, -40, 90)          # power-button pigtail

# ---- connectivity-aware placement of the remaining passives ----
# Each R/C is placed next to the parts it actually connects to (its net-mates),
# which shortens the ratsnest and keeps decoupling caps on their IC. Power-only
# caps are anchored to their specific IC.
from collections import defaultdict
POWER = {"GND", "+5V", "+3V3", "VBUS_IN"}
net_refs = defaultdict(set); ref_nets = defaultdict(set)
for (r, p), n in pad_net.items():
    net_refs[n].add(r); ref_nets[r].add(n)
DECOUP = {"C1": "U1", "C3": "U3", "C4": "U1"}   # power-only decoupling caps -> their IC

def radius(ref):
    if ref == "RE1": return 9.0
    if ref in ("U1", "U3", "J1", "U2"): return 7.0
    if ref == "J2": return 7.0
    if ref == "C5": return 6.5
    if ref.startswith("J"): return 6.5
    if ref[0] == "D" and ref[1:].isdigit() and int(ref[1:]) <= 12: return 4.0
    return 3.0   # small R/C, status LEDs, F1, D15

# obstacles = all fixed parts + mounting holes
placed_all = {r: (place[r][0], place[r][1], radius(r)) for r in place}
for i, (mx, my) in enumerate(MOUNT):
    placed_all[f"MH{i}"] = (mx, my, 4.2)

def anchor(ref):
    if ref in DECOUP:
        a = DECOUP[ref]; return place[a][0], place[a][1]
    mates = set()
    for n in ref_nets[ref]:
        if n in POWER: continue
        mates |= net_refs[n]
    pts = [(place[m][0], place[m][1]) for m in mates if m in place]
    if pts:
        return sum(p[0] for p in pts)/len(pts), sum(p[1] for p in pts)/len(pts)
    return 0.0, RINGCY   # fallback: display centre

def snap127(v): return round(v/1.27)*1.27
bx0, by0, bx1, by1, _ = OUTLINE
def clears(x, y, rr):
    if not (bx0+4 < x < bx1-4 and by0+4 < y < by1-4): return False
    for ox, oy, orad in placed_all.values():
        if math.hypot(x-ox, y-oy) < rr + orad + 0.5: return False
    return True

auto = sorted([r for r in comps if r not in place],
              key=lambda r: (r[0] != "C", r))   # place caps first (decoupling priority)
for ref in auto:
    ax, ay = anchor(ref); rr = radius(ref); best = None
    for rad in [i*1.27 for i in range(0, 44)]:       # spiral out from the anchor
        for a in range(0, 360, 15):
            x = snap127(ax + rad*math.cos(math.radians(a)))
            y = snap127(ay + rad*math.sin(math.radians(a)))
            if clears(x, y, rr):
                best = (x, y); break
        if best: break
    if not best:
        print("!! could not place", ref); best = (snap127(ax), snap127(ay))
    place[ref] = (best[0], best[1], 0)
    placed_all[ref] = (best[0], best[1], rr)
missing = [r for r in comps if r not in place]
if missing:
    print("!! no position for:", missing)

# ---------------------------------------------------------------- build board
board = pcbnew.CreateEmptyBoard()
nets = {}
for name in sorted(net_names):
    ni = pcbnew.NETINFO_ITEM(board, name)
    board.Add(ni); nets[name] = ni

def load_fp(libid):
    lib, name = libid.split(":", 1)
    return pcbnew.FootprintLoad(f"{FPB}/{lib}.pretty", name)

placed = 0
for ref, (val, libid) in comps.items():
    if not libid:
        print("  (skip, no footprint)", ref); continue
    fp = load_fp(libid)
    if fp is None:
        print("  !! footprint load failed:", ref, libid); continue
    fp.SetReference(ref); fp.SetValue(val)
    fp.Value().SetVisible(False)          # hide value silk (keeps the board legible)
    x, y, rot = place[ref]
    fp.SetPosition(T(x, y))
    fp.SetOrientationDegrees(rot)
    for pad in fp.Pads():
        key = (ref, pad.GetNumber())
        if key in pad_net:
            pad.SetNet(nets[pad_net[key]])
    board.Add(fp); placed += 1
print("placed footprints:", placed)

# ---- edge-clearance / dangling check: report any footprint whose bounding box
# reaches past the board outline rectangle (minus a small margin) ----
x0, y0, x1, y1, _ = OUTLINE
MARGIN = 0.5
def to_case(bb):
    # board bbox (nm) -> case-coord extents (mm), with Y flip
    L = pcbnew.ToMM(bb.GetLeft())   - OX; R = pcbnew.ToMM(bb.GetRight()) - OX
    T = OY - pcbnew.ToMM(bb.GetTop()); B = OY - pcbnew.ToMM(bb.GetBottom())
    return min(L, R), max(L, R), min(T, B), max(T, B)   # xmin,xmax,ymin,ymax
bad = []
for fp in board.GetFootprints():
    bb = fp.GetBoundingBox(False, False)   # copper+courtyard, no text
    xmn, xmx, ymn, ymx = to_case(bb)
    if xmn < x0 + MARGIN or xmx > x1 - MARGIN or ymn < y0 + MARGIN or ymx > y1 - MARGIN:
        over = max(x0 - xmn, xmx - x1, y0 - ymn, ymx - y1)
        bad.append((fp.GetReference(), round(over, 2)))
if bad:
    print("!! parts past/near edge (ref, mm over margin):", sorted(bad, key=lambda t: -t[1]))
else:
    print("edge check: all parts inside the outline")

# ---- courtyard overlap check: pairwise bounding-box intersection ----
fps = list(board.GetFootprints())
boxes = {fp.GetReference(): fp.GetBoundingBox(False, False) for fp in fps}
ov = []
refs = list(boxes)
for i in range(len(refs)):
    for j in range(i+1, len(refs)):
        a, b = boxes[refs[i]], boxes[refs[j]]
        if a.Intersects(b):
            ov.append((refs[i], refs[j]))
print("!! overlapping parts:", ov if ov else "none")

# mounting holes (M3) at the 4-corner carrier standoff pattern
for i, (mx, my) in enumerate(MOUNT):
    mh = pcbnew.FootprintLoad(f"{FPB}/MountingHole.pretty", "MountingHole_3.2mm_M3_Pad_Via")
    if mh:
        mh.SetReference(f"H{i+1}")          # unique designators (DSN export needs them)
        mh.Reference().SetVisible(False)
        mh.Value().SetVisible(False)
        mh.SetPosition(T(mx, my))
        for pad in mh.Pads(): pad.SetNet(nets["GND"])   # tie holes to GND
        board.Add(mh)

# ---------------------------------------------------------------- outline
# Rounded rectangle as one closed polyline of line SEGMENTS (edges + finely-sampled
# corner arcs). Segments (not ARC shapes) are what the Specctra/DSN exporter can
# stitch into a closed outline, and a simple polyline has no self-overlap.
x0, y0, x1, y1, r = OUTLINE
def corner(cx, cy, a0, a1, n=16):
    return [(cx + r*math.cos(math.radians(a0+(a1-a0)*k/n)),
             cy + r*math.sin(math.radians(a0+(a1-a0)*k/n))) for k in range(n+1)]
pts  = [(x0+r, y0)]                       # bottom-left start of bottom edge
pts += corner(x1-r, y0+r, 270, 360)       # BR
pts += corner(x1-r, y1-r,   0,  90)       # TR
pts += corner(x0+r, y1-r,  90, 180)       # TL
pts += corner(x0+r, y0+r, 180, 270)       # BL
# de-duplicate consecutive coincident points (avoids zero-length segments)
clean = [pts[0]]
for p in pts[1:]:
    if abs(p[0]-clean[-1][0]) > 1e-4 or abs(p[1]-clean[-1][1]) > 1e-4:
        clean.append(p)
# drop a final point equal to the start (loop closes via %len; no zero-length seg)
if abs(clean[-1][0]-clean[0][0]) < 1e-4 and abs(clean[-1][1]-clean[0][1]) < 1e-4:
    clean.pop()
for i in range(len(clean)):
    a = clean[i]; bpt = clean[(i+1) % len(clean)]
    s = pcbnew.PCB_SHAPE(board); s.SetShape(pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(T(*a)); s.SetEnd(T(*bpt)); s.SetLayer(pcbnew.Edge_Cuts)
    s.SetWidth(pcbnew.FromMM(0.15)); board.Add(s)

# NOTE: GND pours are NOT created here -- the pcbnew ZONE/ZONE_FILLER API
# segfaults in a headless interpreter. They are appended to the saved .kicad_pcb
# as plain s-expression text by add_gnd_pours.py (safe, no pcbnew), then filled
# by kicad-cli / the GUI at plot time.
pcbnew.SaveBoard(OUT, board)
print("saved", OUT, "(footprints + outline + mounting holes; pours added separately)")
