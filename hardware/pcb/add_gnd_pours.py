#!/usr/bin/env python3
"""Append F.Cu + B.Cu GND pour zones to the saved .kicad_pcb as plain
s-expression text. Pure text -- avoids the headless pcbnew ZONE crash.
Zones are left unfilled; kicad-cli / the GUI fill them at plot/DRC time.
Run with system python3."""
import math, re, os, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
PCB  = os.path.join(HERE, "sky1090_carrier.kicad_pcb")
OX, OY = 150.0, 150.0   # same case->board transform as build_pcb.py

def rr(x0, y0, x1, y1, r, seg=8):
    pts = []
    for cx, cy, a0, a1 in [(x1-r,y0+r,270,360),(x1-r,y1-r,0,90),
                           (x0+r,y1-r,90,180),(x0+r,y0+r,180,270)]:
        for k in range(seg+1):
            a = math.radians(a0 + (a1-a0)*k/seg)
            pts.append((cx + r*math.cos(a), cy + r*math.sin(a)))
    return pts

t = open(PCB).read()
m = re.search(r'\(net (\d+) "GND"\)', t)
if not m:
    raise SystemExit("GND net not found in board")
gnd = m.group(1)

pts = "".join(f"(xy {OX+px:.3f} {OY-py:.3f}) " for px, py in rr(-42,-53,42,63,8))
def zone(layer):
    return f'''\t(zone
\t\t(net {gnd})
\t\t(net_name "GND")
\t\t(layer "{layer}")
\t\t(uuid "{uuid.uuid4()}")
\t\t(hatch edge 0.508)
\t\t(connect_pads (clearance 0.5))
\t\t(min_thickness 0.25)
\t\t(filled_areas_thickness no)
\t\t(fill (thermal_gap 0.5) (thermal_bridge_width 0.5))
\t\t(polygon (pts {pts}))
\t)'''

zones = zone("F.Cu") + "\n" + zone("B.Cu") + "\n"
# insert before the final top-level ')'
i = t.rstrip().rfind(")")
t = t[:i] + zones + ")\n"
open(PCB, "w").write(t)
print("added 2 GND pour zones (net", gnd, ") to", os.path.basename(PCB))
