#!/usr/bin/env python3
"""Generate an importable KiCad 9.0 schematic for the sky1090 desk-unit carrier PCB.

Strategy: pull the *real* symbol definitions out of the installed KiCad 9 stock
libraries (so pin geometry/names/numbers are guaranteed correct and the file is
self-contained/portable), place every part, and connect all pins with named
global labels (net-label style -- clean for a dense carrier board). Verify with
kicad-cli erc + netlist export afterwards.
"""
import re, uuid, math, os, sys

SYM = "/Applications/KiCad.app/Contents/SharedSupport/symbols"
OUT = os.path.dirname(os.path.abspath(__file__))
PROJ = "sky1090_carrier"
ROOT_UUID = str(uuid.uuid4())

def U(): return str(uuid.uuid4())

# ---------------------------------------------------------------- symbol I/O
def topblock(txt, name):
    """Return the verbatim (symbol "name" ...) top-level block."""
    start = f'(symbol "{name}"'
    i = txt.index(start); d = 0
    for k in range(i, len(txt)):
        if txt[k] == '(': d += 1
        elif txt[k] == ')':
            d -= 1
            if d == 0: return txt[i:k+1]
    raise ValueError(name)

def load(lib):
    return open(f"{SYM}/{lib}.kicad_sym").read()

def parse_units(block, name):
    """Map unit -> {pinnum:(x,y,angle)}. Pins in _0_* apply to all units."""
    subs = {}  # (u,s) -> text
    for m in re.finditer(rf'\(symbol "{re.escape(name)}_(\d+)_(\d+)"', block):
        sb = topblock(block, f"{name}_{m.group(1)}_{m.group(2)}")
        subs[(int(m.group(1)), int(m.group(2)))] = sb
    pinre = re.compile(r'\(pin\s+\S+\s+\S+\s*\(at ([-\d.]+) ([-\d.]+) (\d+)\)\s*\(length [\d.]+\).*?\(number "([^"]*)"', re.S)
    common = {}
    perunit = {}
    for (u, s), sb in subs.items():
        d = {}
        for mm in pinre.finditer(sb):
            x, y, a, num = mm.groups()
            d[num] = (float(x), float(y), int(a))
        if u == 0:
            common.update(d)
        else:
            perunit.setdefault(u, {}).update(d)
    if not perunit:            # single-unit symbol whose pins sit in _0_* or _1_*
        perunit[1] = {}
    for u in perunit:
        merged = dict(common); merged.update(perunit[u]); perunit[u] = merged
    return perunit

def all_pin_numbers(block):
    return re.findall(r'\(number "([^"]*)"', block)

# ---------------------------------------------------------------- embed defs
embed = {}       # lib_id -> verbatim symbol text (as it will sit in lib_symbols)
units = {}       # lib_id -> {unit:{pinnum:(x,y,ang)}}
pinlist = {}     # lib_id -> [pinnum,...] (all, incl hidden)

def register_stock(lib, name, lib_id=None):
    lib_id = lib_id or f"{lib}:{name}"
    txt = load(lib); blk = topblock(txt, name)
    # rename the top symbol id to the full lib_id KiCad expects in lib_symbols
    blk2 = blk.replace(f'(symbol "{name}"', f'(symbol "{lib_id}"', 1)
    embed[lib_id] = blk2
    units[lib_id] = parse_units(blk, name)
    pinlist[lib_id] = all_pin_numbers(blk)
    return lib_id

def register_flattened_74ahct125():
    """74AHCT125 (extends 74LS125). Flatten: parent geometry + child props."""
    txt = load("74xx")
    parent = topblock(txt, "74LS125")
    child = topblock(txt, "74AHCT125")
    lib_id = "74xx:74AHCT125"
    # take parent body, rename subunits + top id, swap the property block for child's
    body = parent.replace('(symbol "74LS125"', f'(symbol "{lib_id}"', 1)
    body = body.replace('"74LS125_', f'"74AHCT125_')
    # replace Value + Datasheet + Description properties with the child's values
    def getprop(block, key):
        m = re.search(rf'\(property "{key}" "([^"]*)"', block)
        return m.group(1) if m else ""
    for key in ("Value", "Datasheet", "ki_keywords"):
        pv = getprop(child, key);
        body = re.sub(rf'(\(property "{key}" ")[^"]*(")', lambda mm: mm.group(1)+pv+mm.group(2), body, count=1)
    embed[lib_id] = body
    units[lib_id] = parse_units(parent, "74LS125")   # local coords identical
    pinlist[lib_id] = all_pin_numbers(parent)
    return lib_id

def register_qmc5883l():
    """QMC5883L compass on a 5-pin BREAKOUT module (GY-271 style): the carrier
    just carries a 1x5 0.1in header. Pin order matches common QMC5883L boards:
    1 VCC, 2 GND, 3 SCL, 4 SDA, 5 DRDY. (SET/RESET cap lives on the module.)"""
    lib_id = "sky1090:QMC5883L_Breakout"
    body = f'''(symbol "{lib_id}"
    (pin_names (offset 1.016)) (exclude_from_sim no) (in_bom yes) (on_board yes)
    (property "Reference" "U" (at -3.81 8.89 0) (effects (font (size 1.27 1.27)) (justify left)))
    (property "Value" "QMC5883L_Breakout" (at -3.81 -8.89 0) (effects (font (size 1.27 1.27)) (justify left)))
    (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Description" "3-axis magnetometer breakout (GY-271 style), 1x5 header" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (symbol "QMC5883L_Breakout_0_1"
      (rectangle (start -3.81 7.62) (end 3.81 -7.62) (stroke (width 0.254)(type default)) (fill (type background)))
    )
    (symbol "QMC5883L_Breakout_1_1"
      (pin power_in line     (at -8.89 5.08 0)(length 5.08)(name "VCC"(effects(font(size 1.27 1.27))))(number "1"(effects(font(size 1.27 1.27)))))
      (pin power_in line     (at -8.89 2.54 0)(length 5.08)(name "GND"(effects(font(size 1.27 1.27))))(number "2"(effects(font(size 1.27 1.27)))))
      (pin input line        (at -8.89 0 0)(length 5.08)(name "SCL"(effects(font(size 1.27 1.27))))(number "3"(effects(font(size 1.27 1.27)))))
      (pin bidirectional line (at -8.89 -2.54 0)(length 5.08)(name "SDA"(effects(font(size 1.27 1.27))))(number "4"(effects(font(size 1.27 1.27)))))
      (pin output line       (at -8.89 -5.08 0)(length 5.08)(name "DRDY"(effects(font(size 1.27 1.27))))(number "5"(effects(font(size 1.27 1.27)))))
    )
    (embedded_fonts no)
  )'''
    embed[lib_id] = body
    units[lib_id] = {1: {"1":(-8.89,5.08,0),"2":(-8.89,2.54,0),"3":(-8.89,0,0),
                         "4":(-8.89,-2.54,0),"5":(-8.89,-5.08,0)}}
    pinlist[lib_id] = ["1","2","3","4","5"]
    return lib_id

# register everything we use
PCF   = register_stock("Interface_Expansion", "PCF8575DBR")
WS    = register_stock("LED", "WS2812B")
ENC   = register_stock("Device", "RotaryEncoder_Switch")
LED   = register_stock("Device", "LED")
R     = register_stock("Device", "R")
C     = register_stock("Device", "C")
CPOL  = register_stock("Device", "C_Polarized")
FUSE  = register_stock("Device", "Polyfuse")
TVS   = register_stock("Device", "D_TVS")
SPDT  = register_stock("Switch", "SW_SPDT")
USBC  = register_stock("Connector", "USB_C_Receptacle_USB2.0_16P")
J02   = register_stock("Connector_Generic", "Conn_01x02")
J04   = register_stock("Connector_Generic", "Conn_01x04")
J12   = register_stock("Connector_Generic", "Conn_01x12")
P5    = register_stock("power", "+5V")
P3    = register_stock("power", "+3V3")
GND   = register_stock("power", "GND")
FLAG  = register_stock("power", "PWR_FLAG")
AHCT  = register_flattened_74ahct125()
QMC   = register_qmc5883l()

# ---------------------------------------------------------------- instances
# each: ref, lib_id, value, fp, (x,y), unit, {pinnum: net}  (net "" => no-connect)
NC = ""
inst = []
def add(ref, lib, val, fp, x, y, nets, unit=1, dnp=False, tp="side"):
    # tp: text placement for Reference/Value -- "side" (right of body) or
    # "diag" (upper-left / lower-left, for small 4-pin parts like the WS2812)
    inst.append(dict(ref=ref, lib=lib, val=val, fp=fp, x=x, y=y,
                     nets=nets, unit=unit, dnp=dnp, tp=tp))

# Layout bands on an A2 sheet (594 x 420 mm), lots of breathing room:
#   top     : WS2812 ring D1..D12 (2 rows x 6)
#   middle  : J1 link | U1 PCF8575 | U2 QMC5883L
#   bottom  : J2 USB-C | U3 74AHCT125 gates | RE1 encoder | pigtails
#   right   : status LEDs + pull-up / passive farm
#   footer  : PWR_FLAGs

# ---- WS2812B ring D1..D12 (top band) ----
for i in range(1, 13):
    din = "WS_D1" if i == 1 else f"WS_CH{i-1}"
    dout = NC if i == 12 else f"WS_CH{i}"
    x = 40 + ((i-1) % 6) * 82
    y = 80 + ((i-1)//6) * 95
    add(f"D{i}", WS, "WS2812B", "LED_SMD:LED_WS2812B_PLCC4_5.0x5.0mm_P3.2mm", x, y,
        {"4":din, "2":dout, "1":"+5V", "3":"GND"}, tp="diag")

# ==== MIDDLE band (y ~ 280-320): J1 | U1 | U2 | status LEDs | pigtails ====
# ---- J1 module link (JST SH 1.0 12-pin) ----
# Pin order per the Waveshare ESP32-S3-Touch-LCD-2.1 wiki 12-pin table (VERIFIED):
#  1 GND  2 5V(VBus)  3 D-(GPIO19)  4 D+(GPIO20)  5 GND  6 3V3  7 SCL(GPIO7)
#  8 SDA(GPIO15)  9 TXD(GPIO43)  10 RXD(GPIO44)  11 NC  12 IO0(GPIO0)
# Carrier doesn't use the module's USB D-/D+ -> NC. GPIO43/44 = encoder A/B, GPIO0 = WS2812 data.
add("J1", J12, "Module_Link_SH1.0_12P",
    "Connector_JST:JST_SH_SM12B-SRSS-TB_1x12-1MP_P1.00mm_Horizontal", 55, 290,
    {"1":"GND","2":"+5V","3":NC,"4":NC,"5":"GND","6":"+3V3","7":"SCL",
     "8":"SDA","9":"ENC_A","10":"ENC_B","11":NC,"12":"WS_IN"})

# ---- U1 PCF8575 ----
add("U1", PCF, "PCF8575", "Package_SO:TSSOP-24_4.4x7.8mm_P0.65mm", 190, 290,
    {"22":"SCL","23":"SDA","21":"+3V3","2":"GND","3":"GND","1":NC,
     "24":"+3V3","12":"GND",
     "4":"ENC_SW","5":"TOG","6":"PWR_BTN","7":"PWR_LEDn","8":"RXn","9":"TFCn","10":"DRDY",
     "11":NC,"13":NC,"14":NC,"15":NC,"16":NC,"17":NC,"18":NC,"19":NC,"20":NC})

# ---- U2 QMC5883L breakout (5-pin header) + local decoupling ----
add("U2", QMC, "QMC5883L_Breakout", "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical",
    330, 290, {"1":"+3V3","2":"GND","3":"SCL","4":"SDA","5":"DRDY"})
add("C2", C, "100nF","Capacitor_SMD:C_0805_2012Metric", 385, 290, {"1":"+3V3","2":"GND"})

# ---- status LEDs + their series R ----
add("R4", R, "330", "Resistor_SMD:R_0805_2012Metric", 430, 280, {"1":"RX_K","2":"RXn"})
add("D13", LED, "LED_RX_cyan", "LED_THT:LED_D3.0mm", 465, 280, {"1":"RX_K","2":"+3V3"})
add("R5", R, "330", "Resistor_SMD:R_0805_2012Metric", 430, 315, {"1":"TFC_K","2":"TFCn"})
add("D14", LED, "LED_TFC_red", "LED_THT:LED_D3.0mm", 465, 315, {"1":"TFC_K","2":"+3V3"})

# ---- pigtail connectors (J3=power button, J4=mode toggle) ----
add("J3", J04, "PwrBtn_Olimex_BUTTON-12MM", "Connector_JST:JST_PH_B4B-PH-K_1x04_P2.00mm_Vertical",
    525, 285, {"1":"PWR_BTN","2":"GND","3":"PLED_A","4":"PWR_LEDn"})
add("J4", J02, "ModeToggle_E-Switch_100", "Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical",
    525, 325, {"1":"TOG","2":"GND"})

# ==== BOTTOM band (y ~ 360-410): J2 | CC | U3 gates | RE1 ====
# ---- J2 USB-C power + CC pulldowns + bulk cap ----
add("J2", USBC, "USB-C_Power_GCT_USB4125",
    "Connector_USB:USB_C_Receptacle_GCT_USB4125-xx-x_6P_TopMnt_Horizontal", 70, 380,
    {"A1":"GND","S1":"GND","A4":"VBUS_IN","A5":"CC1","B5":"CC2",
     "A7":NC,"B7":NC,"A6":NC,"B6":NC,"A8":NC,"B8":NC})
add("R9", R, "5.1k","Resistor_SMD:R_0805_2012Metric", 140, 360, {"1":"CC1","2":"GND"})
add("R10", R, "5.1k","Resistor_SMD:R_0805_2012Metric", 160, 360, {"1":"CC2","2":"GND"})
add("C5", CPOL,"1000uF","Capacitor_THT:CP_Radial_D10.0mm_P5.00mm", 40, 330, {"1":"+5V","2":"GND"})
# ---- input protection: PTC fuse in series + TVS clamp at the USB-C entry ----
add("F1", FUSE, "PTC_2A", "Fuse:Fuse_1206_3216Metric", 120, 405, {"1":"VBUS_IN","2":"+5V"})
add("D15", TVS, "SMBJ5.0A", "Diode_SMD:D_SMB", 160, 405, {"1":"VBUS_IN","2":"GND"})

# ---- U3 74AHCT125 (power unit + 4 gates), with R3 series ----
add("U3", AHCT, "74AHCT125", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm", 210, 385,
    {"14":"+5V","7":"GND"}, unit=5)
add("U3", AHCT, "74AHCT125", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm", 270, 385,
    {"1":"GND","2":"WS_IN","3":"WS_Y"}, unit=1)
add("U3", AHCT, "74AHCT125", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm", 330, 385,
    {"4":"+5V","5":"GND","6":NC}, unit=2)
add("U3", AHCT, "74AHCT125", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm", 390, 385,
    {"10":"+5V","9":"GND","8":NC}, unit=3)
add("U3", AHCT, "74AHCT125", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm", 450, 385,
    {"13":"+5V","12":"GND","11":NC}, unit=4)
add("R3", R, "470", "Resistor_SMD:R_0805_2012Metric", 270, 345, {"1":"WS_Y","2":"WS_D1"})

# ---- RE1 encoder (Bourns PEC11R-4220F-S0024). Uses the datasheet-matched
#      project footprint (sky1090.pretty/PEC11R-4220F-S0024): A/B/C encoder pins,
#      S1/S2 switch pins, SH1/SH2 mounting posts (tied to GND). ----
add("RE1", ENC, "PEC11R-4220F-S0024", "sky1090:PEC11R-4220F-S0024", 530, 385,
    {"A":"ENC_A","B":"ENC_B","C":"GND","S1":"ENC_SW","S2":"GND"})

# ==== TOP-RIGHT: pull-up / passive farm (clear of the ring, x >= 505) ====
add("C6", C, "100nF","Capacitor_SMD:C_0805_2012Metric", 505, 90,  {"1":"ENC_A","2":"GND"})
add("R1", R, "10k", "Resistor_SMD:R_0805_2012Metric", 530, 90,  {"1":"+3V3","2":"ENC_A"})
add("C7", C, "100nF","Capacitor_SMD:C_0805_2012Metric", 505, 140, {"1":"ENC_B","2":"GND"})
add("R2", R, "10k", "Resistor_SMD:R_0805_2012Metric", 530, 140, {"1":"+3V3","2":"ENC_B"})
add("R13", R, "10k", "Resistor_SMD:R_0805_2012Metric", 530, 190, {"1":"+3V3","2":"ENC_SW"})
add("R7", R, "10k", "Resistor_SMD:R_0805_2012Metric", 565, 90,  {"1":"+3V3","2":"TOG"})
add("R8", R, "10k", "Resistor_SMD:R_0805_2012Metric", 565, 140, {"1":"+3V3","2":"PWR_BTN"})
add("R6", R, "330", "Resistor_SMD:R_0805_2012Metric", 565, 190, {"1":"PLED_A","2":"+3V3"})
add("R11", R, "4.7k","Resistor_SMD:R_0805_2012Metric", 530, 235, {"1":"+3V3","2":"SDA"}, dnp=True)
add("R12", R, "4.7k","Resistor_SMD:R_0805_2012Metric", 565, 235, {"1":"+3V3","2":"SCL"}, dnp=True)

# ---- decoupling caps near their ICs ----
add("C1", C, "100nF","Capacitor_SMD:C_0805_2012Metric", 250, 250, {"1":"+3V3","2":"GND"})
add("C4", C, "100nF","Capacitor_SMD:C_0805_2012Metric", 290, 250, {"1":"+3V3","2":"GND"})
add("C3", C, "100nF","Capacitor_SMD:C_0805_2012Metric", 230, 340, {"1":"+5V","2":"GND"})

# ---- power flags (drive the 3 rails so ERC is clean) — placed in the clear
#      band between the ring and the middle row ----
FLAGS = [("+5V", 60, 245), ("+3V3", 110, 245), ("GND", 160, 245)]

# ---------------------------------------------------------------- geometry
def sheet_pin(instx, insty, px, py):
    # symbol space is Y-up; sheet is Y-down. rot=0 placement.
    return (instx + px, insty - py)

def outward(angle):
    # unit vector pointing away from body, in sheet coords
    return (-math.cos(math.radians(angle)), math.sin(math.radians(angle)))

def label_angle(ox, oy):
    if abs(ox) >= abs(oy):
        return 0 if ox > 0 else 180
    return 270 if oy > 0 else 90

STUB = 3.81
def snap(v): return round(v / 1.27) * 1.27

# snap every instance origin to the 1.27 mm connection grid so all pins land
# on-grid (pin local coords are multiples of 1.27/2.54) -> no off-grid warnings
for it in inst:
    it["x"] = snap(it["x"]); it["y"] = snap(it["y"])
FLAGS = [(net, snap(x), snap(y)) for net, x, y in FLAGS]

# ---- overlap self-check: rough sheet bbox per instance (pin extents + label pad),
# warn on any pair that overlaps so placement problems are caught before render ----
def bbox(it):
    umap = units[it["lib"]].get(it["unit"], {})
    xs = [px for px, py, a in umap.values()]; ys = [py for px, py, a in umap.values()]
    pad = 9.0  # room for the net-label text on each stub
    if not xs:  # e.g. a lone power flag
        xs = ys = [0.0]
    x0 = it["x"] + min(xs) - pad; x1 = it["x"] + max(xs) + pad
    y0 = it["y"] - max(ys) - pad; y1 = it["y"] - min(ys) + pad
    return x0, y0, x1, y1
_ov = []
for a in range(len(inst)):
    for b in range(a+1, len(inst)):
        if inst[a]["ref"] == inst[b]["ref"]:
            continue  # multi-unit parts (U3) legitimately share a ref
        ax0, ay0, ax1, ay1 = bbox(inst[a]); bx0, by0, bx1, by1 = bbox(inst[b])
        if ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1:
            _ov.append((inst[a]["ref"], inst[b]["ref"]))
if _ov:
    print("!! OVERLAPS:", _ov)
else:
    print("overlap check: clean")

# ---------------------------------------------------------------- emit
S = []
def emit(s): S.append(s)

# lib_symbols
emit(f'(kicad_sch\n\t(version 20250114)\n\t(generator "sky1090_gen")\n\t(generator_version "9.0")\n\t(uuid "{ROOT_UUID}")\n\t(paper "A2")')
emit('\t(lib_symbols')
for lib_id, blk in embed.items():
    # indent the block one level
    emit("\t\t" + blk.strip())
emit('\t)')

wires, labels, ncs, syms = [], [], [], []

def add_wire(x1, y1, x2, y2):
    wires.append(f'\t(wire (pts (xy {x1:.3f} {y1:.3f}) (xy {x2:.3f} {y2:.3f})) (stroke (width 0) (type default)) (uuid "{U()}"))')

def add_label(net, x, y, ang):
    just = "left" if ang in (0, 90) else "right"
    labels.append(
        f'\t(global_label "{net}" (shape bidirectional) (at {x:.3f} {y:.3f} {ang}) '
        f'(fields_autoplaced yes) (effects (font (size 1.27 1.27)) (justify {just})) (uuid "{U()}") '
        f'(property "Intersheetrefs" "${{INTERSHEET_REFS}}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes))))')

def add_nc(x, y):
    ncs.append(f'\t(no_connect (at {x:.3f} {y:.3f}) (uuid "{U()}"))')

for it in inst:
    lib_id = it["lib"]; umap = units[lib_id].get(it["unit"], {})
    puuid = U()
    refprop_y = it["y"] - 1.27
    dnp = "yes" if it["dnp"] else "no"
    lines = [f'\t(symbol']
    lines.append(f'\t\t(lib_id "{lib_id}")')
    lines.append(f'\t\t(at {it["x"]:.3f} {it["y"]:.3f} 0)')
    lines.append(f'\t\t(unit {it["unit"]})')
    lines.append(f'\t\t(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp {dnp})')
    lines.append(f'\t\t(uuid "{puuid}")')
    valsuffix = "  DNP" if it["dnp"] else ""
    if it["tp"] == "diag":   # small 4-pin parts: keep text off the 4 net labels
        rx, ry, vy, rj = it["x"] - 12.7, it["y"] - 11.43, it["y"] + 11.43, "right"
        vx = rx
    else:                    # default: text to the right of the body
        rx, ry, vy, rj = it["x"] + 11, refprop_y, it["y"] + 1.27, "left"
        vx = it["x"] + 11
    lines.append(f'\t\t(property "Reference" "{it["ref"]}" (at {rx:.3f} {ry:.3f} 0) (effects (font (size 1.27 1.27)) (justify {rj})))')
    lines.append(f'\t\t(property "Value" "{it["val"]}{valsuffix}" (at {vx:.3f} {vy:.3f} 0) (effects (font (size 1.27 1.27)) (justify {rj})))')
    lines.append(f'\t\t(property "Footprint" "{it["fp"]}" (at {it["x"]:.3f} {it["y"]:.3f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
    lines.append(f'\t\t(property "Datasheet" "~" (at {it["x"]:.3f} {it["y"]:.3f} 0) (effects (font (size 1.27 1.27)) (hide yes)))')
    for pn in pinlist[lib_id]:
        lines.append(f'\t\t(pin "{pn}" (uuid "{U()}"))')
    lines.append(f'\t\t(instances (project "{PROJ}" (path "/{ROOT_UUID}" (reference "{it["ref"]}") (unit {it["unit"]}))))')
    lines.append('\t)')
    syms.append("\n".join(lines))

    # wire stubs + labels for the pins used
    for pn, net in it["nets"].items():
        if pn not in umap:
            continue
        px, py, ang = umap[pn]
        sx, sy = sheet_pin(it["x"], it["y"], px, py)
        ox, oy = outward(ang)
        ex, ey = snap(sx + ox * STUB), snap(sy + oy * STUB)
        if net == NC:
            add_nc(sx, sy)
        else:
            add_wire(sx, sy, ex, ey)
            add_label(net, ex, ey, label_angle(ox, oy))

# power flags: PWR_FLAG pin1 at local (0,0,90) -> sheet (x,y); stub up + label
for _fi, (net, x, y) in enumerate(FLAGS, 1):
    fref = f"#FLG0{_fi}"
    puuid = U()
    lines = [f'\t(symbol',
             f'\t\t(lib_id "{FLAG}")',
             f'\t\t(at {x:.3f} {y:.3f} 0)',
             f'\t\t(unit 1)',
             f'\t\t(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)',
             f'\t\t(uuid "{puuid}")',
             f'\t\t(property "Reference" "{fref}" (at {x:.3f} {y-3:.3f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
             f'\t\t(property "Value" "PWR_FLAG" (at {x:.3f} {y-2:.3f} 0) (effects (font (size 1.27 1.27))))',
             f'\t\t(property "Footprint" "" (at {x:.3f} {y:.3f} 0) (effects (font (size 1.27 1.27)) (hide yes)))',
             f'\t\t(property "Datasheet" "~" (at {x:.3f} {y:.3f} 0) (effects (font (size 1.27 1.27)) (hide yes)))']
    for pn in pinlist[FLAG]:
        lines.append(f'\t\t(pin "{pn}" (uuid "{U()}"))')
    lines.append(f'\t\t(instances (project "{PROJ}" (path "/{ROOT_UUID}" (reference "{fref}") (unit 1))))')
    lines.append('\t)')
    syms.append("\n".join(lines))
    # PWR_FLAG pin at local (0,0,90): body-ward up -> outward down (0,1)
    sx, sy = sheet_pin(x, y, 0.0, 0.0)
    ex, ey = snap(sx), snap(sy + STUB)
    add_wire(sx, sy, ex, ey)
    add_label(net, ex, ey, 270)

# a couple of title texts
def add_text(s, x, y, size=2.0):
    emit(f'\t(text "{s}" (at {x:.3f} {y:.3f} 0) (effects (font (size {size} {size})) (justify left)) (uuid "{U()}"))')

for s in syms: emit(s)
for w in wires: emit(w)
for l in labels: emit(l)
for n in ncs: emit(n)

add_text("sky1090 desk-unit CARRIER PCB - net-label schematic", 30, 25, 3.0)
add_text("Module link J1 = JST SH1.0 12-pin. Power in J2 = USB-C 5V.", 30, 33, 1.8)
add_text("WS2812 ring (D1..D12) level-shifted via U3 gate1. Controls on U1 PCF8575 (0x21). Compass U2 QMC5883L (0x0D).", 30, 39, 1.8)
add_text("U2 QMC5883L = 5-pin breakout module (1x5 header). F1 PTC fuse + D15 TVS protect the USB-C 5V input. RE1 = Bourns PEC11R-4220F-S0024, datasheet-matched project footprint.", 30, 45, 1.6)

emit(f'\t(sheet_instances\n\t\t(path "/" (page "1"))\n\t)')
emit(')')

os.makedirs(OUT, exist_ok=True)
with open(f"{OUT}/{PROJ}.kicad_sch", "w") as f:
    f.write("\n".join(S) + "\n")

# minimal project file
proj_json = '''{
  "board": {"design_settings": {}, "layer_presets": [], "viewports": []},
  "boards": [],
  "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
  "meta": {"filename": "%s.kicad_pro", "version": 1},
  "net_settings": {"classes": [{"name": "Default"}]},
  "pcbnew": {"page_layout_descr_file": ""},
  "schematic": {"drawing": {}, "meta": {"version": 1}},
  "sheets": [["%s", ""]],
  "text_variables": {}
}
''' % (PROJ, ROOT_UUID)
with open(f"{OUT}/{PROJ}.kicad_pro", "w") as f:
    f.write(proj_json)

print("instances:", len(inst), " wires:", len(wires), " labels:", len(labels), " nc:", len(ncs))
print("wrote", f"{OUT}/{PROJ}.kicad_sch")
