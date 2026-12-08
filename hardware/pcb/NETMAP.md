# Desk-unit carrier PCB — schematic net-map (step 1)

The one custom board in the project: a **carrier** that the ESP32-S3-Touch-LCD-2.1
display module plugs into, adding the physical controls, the LED bearing ring, the
compass, and top-edge power. This file is the net-list source for the KiCad schematic.

## The constraint that shapes the board

The ESP32-S3-Touch-LCD-2.1 (RGB display) breaks out very few GPIO — confirmed from the
[Waveshare docs](https://docs.waveshare.com/ESP32-S3-Touch-LCD-2.1):

| Header pin | Use | Free for us? |
|---|---|---|
| GPIO7 | I²C SCL (shared: touch, IMU, RTC, TCA9554) | shared bus ✓ |
| GPIO15 | I²C SDA (shared bus) | shared bus ✓ |
| GPIO43 | (was UART TX) | **free GPIO ✓** |
| GPIO44 | (was UART RX) | **free GPIO ✓** |
| GPIO0 | spare / boot strap | **free GPIO (output OK) ✓** |
| GPIO19/20 | native USB D-/D+ | leave for USB |
| 5V, 3V3, GND | power | ✓ |

The onboard **TCA9554 is fully used and not brought out** — 0 free expander pins there.
So 3 real GPIO + the shared I²C bus is all we get. That's why the carrier adds its own
**PCF8575** I²C expander (16 IO) for the low-speed controls.

## Carrier architecture

```
ESP32-S3-Touch-LCD-2.1 (module, plugs into carrier)
   │  I²C (GPIO7 SCL / GPIO15 SDA, shared)      GPIO43  GPIO44  GPIO0      5V 3V3 GND
   │        │                                     │       │      │
   │   ┌────┴──────────┬───────────────┐          │       │      │
   │   │               │               │       enc A   enc B   WS2812 data
   │ QMC5883L      PCF8575 (0x21)   (bus pull-ups        │       │
   │ compass       16 IO expander    on ESP board)    (to encoder) │
   │ 0x0D            │                                            74AHCT125
   │                 ├─ P00  encoder push-switch (in)             (3V3→5V)
   │                 ├─ P01  mode toggle  (in)                       │
   │                 ├─ P02  power button (in)                    470Ω → 12× WS2812 ring
   │                 ├─ P03  power-button LED (out)
   │                 ├─ P04  status LED RX (out)
   │                 ├─ P05  status LED TFC (out)
   │                 └─ P06..P17  spare (headers)
   └── power: top USB-C 5V → ESP 5V pin + WS2812 + 74AHCT125;  ESP 3V3 → PCF8575, QMC5883L
```

## Pin / net map (this IS the schematic)

### Power
- **USB-C (top edge, GCT USB4125, power-only):** VBUS → `+5V`, GND → `GND`.
- `+5V` → ESP module 5V header pin · WS2812 ring V+ · 74AHCT125 VCC · **1000 µF** bulk near the ring.
- `+3V3` (from ESP module 3V3 header pin) → PCF8575 VDD · QMC5883L VDD · **100 nF** at each IC.
- `GND` common to everything.

### I²C bus (shared with the module: GPIO7 SCL / GPIO15 SDA)
- `SDA` (GPIO15) ↔ PCF8575 SDA · QMC5883L SDA
- `SCL` (GPIO7)  ↔ PCF8575 SCL · QMC5883L SCL
- Pull-ups already on the module; add **4.7 kΩ** only if bus is marginal (DNP footprints).
- Addresses: QMC5883L `0x0D`; PCF8575 strap **A0=1 → 0x21** (avoids the module's TCA9554 at 0x20).

### Zoom encoder — Bourns PEC11R (real GPIO for clean quadrature)
- `A` → ESP **GPIO43**, with 10 kΩ pull-up to 3V3 + 100 nF to GND (RC debounce)
- `B` → ESP **GPIO44**, 10 kΩ pull-up + 100 nF
- `C` (common) → `GND`
- push switch → **PCF8575 P00** (10 kΩ pull-up), other side → `GND`

### Bearing ring — 12× WS2812B (level-shifted)
- ESP **GPIO0** → 74AHCT125 input (1A); 74AHCT125 output (1Y) → **470 Ω** → ring `DIN`
- ring `V+` → `+5V`; ring `GND` → `GND`; 1000 µF across the ring supply
- (GPIO0 is a boot-strap pin but idles high and is only an *output* here — safe for the LED line.)

### Mode toggle — E-Switch 100 (SPDT)
- common → **PCF8575 P01** (10 kΩ pull-up); one throw → `GND` (reads RADAR vs INFO)

### Power button — Olimex BUTTON-12MM (momentary + LED)
- button → **PCF8575 P02** (10 kΩ pull-up) → `GND`
- integrated LED: cathode → **PCF8575 P03** (sink), anode → 330 Ω → `+3V3` (lit when P03 low)

### Status LEDs (3 mm)
- RX  → **PCF8575 P04** (sink) → 330 Ω → LED → `+3V3`
- TFC → **PCF8575 P05** (sink) → 330 Ω → LED → `+3V3`

### Compass — QMC5883L
- SDA/SCL on the I²C bus; VDD `+3V3`; GND; DRDY → PCF8575 P06 (optional)
- **Placement:** board center, ≥ ~20 mm from the WS2812 ring traces; non-magnetic fasteners (already specced).

## Connector to the ESP module  (RESOLVED)
The module's **12-pin multifunction header carries everything we need**, so the carrier links
to it with a **single JST SH 1.0 mm 12-pin cable** (included with the board — it ships one
12-pin + two 4-pin SH1.0 cables). Carrier part: **JST SH 1.0 mm 12-pos socket**
(`SM12B-SRSS-TB`, top-entry, or `BM12B-SRSS-TB` side-entry).

12-pin signal set (order per the Waveshare wiki's 12-pin table — verify pin order when placing):
`GND, VBUS(5V), 3V3, SDA(GPIO15), SCL(GPIO7), TXD(GPIO43), RXD(GPIO44), GPIO0, D-(GPIO19),
D+(GPIO20), + 1 NC`.

**Power routing:** the carrier's USB-C 5V powers the **WS2812 ring directly** (keeps the ~0.7 A
peak off the thin cable) and feeds the **module's 5V via the cable's VBUS pin** (~0.5 A, within
the SH 1.0 ~1 A/contact rating). Do not also plug the module's own USB-C while powering it this
way. The module's 3V3 (cable) powers the carrier's small I²C chips.

## Firmware implication (for later)
- Encoder read on GPIO43/44 via interrupts (fast, reliable).
- Toggle / buttons / status + power LEDs via the PCF8575, polled at ~50–100 Hz (plenty for
  human input) or via its INT if we free a pin.
- WS2812 driven from GPIO0 over the RMT peripheral.
- QMC5883L + the module's own touch/IMU/RTC all live on the one shared I²C bus.

## Open items before KiCad
1. ~~Module header connector~~ — RESOLVED: JST SH 1.0 mm 12-pin (`SM12B-SRSS-TB`), single cable.
2. Decide **carrier outline + mounting** to the module (M2 holes) and to the case standoffs.
3. Confirm the SDR (window-box BOM only; doesn't affect this board).

## Full netlist (components + nets) — for KiCad entry

### Components (reference designators)
| Ref | Part | Footprint |
|---|---|---|
| J1 | module link, JST SH 1.0 12-pin socket (SM12B-SRSS-TB) | `Connector_JST:JST_SH_SM12B-SRSS-TB_1x12-1MP_P1.00mm_Horizontal` |
| J2 | USB-C power (GCT USB4125) | GCT USB4125 |
| J_PWR | power button pigtail, 4-pin (Olimex BUTTON-12MM: SW+, SW-, LED+, LED-) | JST PH 2.0 4-pin |
| J_TOG | mode toggle pigtail, 2-pin (E-Switch 100 SPDT: COM, throw) | JST PH 2.0 2-pin |
| U1 | PCF8575 I²C expander | `Package_SO:TSSOP-24_4.4x7.8mm_P0.65mm` |
| U2 | QMC5883L compass | QFN-16 3×3 (or breakout) |
| U3 | 74AHCT125 (quad buffer, 1 gate used) | `Package_SO:SOIC-14_3.9x8.7mm_P1.27mm` |
| RE1 | Bourns PEC11R encoder (board-mount, shaft through faceplate) | `Rotary_Encoder:RotaryEncoder_Bourns_PEC11R` |
| D1..D12 | WS2812B (ring, Ø80 on carrier) | `LED_SMD:LED_WS2812B_PLCC4_5.0x5.0mm` |
| D_RX, D_TFC | 3 mm LEDs (cyan, red) | LED_THT 3 mm (through faceplate) |
| R1,R2 | 10 kΩ encoder A/B pull-ups | 0805 |
| R3 | 470 Ω WS2812 series | 0805 |
| R4,R5,R6 | 330 Ω LED series (RX, TFC, PWR-LED) | 0805 |
| R7,R8 | 10 kΩ pull-ups (toggle, power btn) | 0805 |
| R9,R10 | 5.1 kΩ USB-C CC pulldowns | 0805 |
| R11,R12 | 4.7 kΩ I²C pull-ups (DNP — module has them) | 0805 |
| C1..C4 | 100 nF decoupling (U1,U2,U3 + spare) | 0805 |
| C5 | 1000 µF bulk on +5V near ring | electrolytic/poly |
| C6,C7 | encoder RC 100 nF (A,B to GND) | 0805 |
| C8 | QMC5883L SET/RESET cap ~0.22 µF | 0805 |

### Nets (pin lists)
- **+5V**: J2.VBUS · J1.VBUS · U3.VCC(14) · D1..D12.VDD · C5+ · C(U3)
- **+3V3**: J1.3V3 · U1.VDD(24) · U2.VDD · R1,R2,R7,R8 top · (R11,R12 top, DNP) · C(U1,U2)
- **GND**: J1.GND · J2.GND · U1.VSS(12) · U2.GND · U3.GND(7) · U3 unused inputs · RE1.C · all C/R grounds · D1..D12.VSS · D_* returns · R9,R10 bottom
- **SDA**: J1.SDA(GPIO15) · U1.SDA(20) · U2.SDA · R11
- **SCL**: J1.SCL(GPIO7) · U1.SCL(19) · U2.SCL · R12
- **ENC_A**: J1.GPIO43 · RE1.A · R1 · C6
- **ENC_B**: J1.GPIO44 · RE1.B · R2 · C7
- **WS_IN**: J1.GPIO0 · U3.1A(2)   ·  **U3.1OE(1)→GND** (gate enabled)
- **WS_DATA**: U3.1Y(3) · R3
- **WS_D1**: R3 · D1.DIN   ; then daisy-chain **D1.DOUT→D2.DIN … D11.DOUT→D12.DIN**
- **ENC_SW**: RE1.SW · U1.P00 · R7? (use R for enc-sw pull-up) ; RE1 sw other→GND
- **TOG**: J_TOG.COM · U1.P01 · R7 ; J_TOG.throw→GND
- **PWR_BTN**: J_PWR.SW+ · U1.P02 · R8 ; J_PWR.SW-→GND
- **PWR_LEDn**: J_PWR.LED- · U1.P03 ; J_PWR.LED+ → R6 → +3V3   (LED lit when P03 sinks low)
- **RXn**: D_RX.K · R4 · U1.P04 ; D_RX.A→+3V3
- **TFCn**: D_TFC.K · R5 · U1.P05 ; D_TFC.A→+3V3
- **U1 addr/int**: A0(1)→+3V3, A1(2)/A2(3)→GND (→ 0x21) ; INT(13)→NC (polled)
- **U3 unused**: gates 2/3/4 inputs→GND, 2OE/3OE/4OE(4,10,13)→VCC (disabled)
- **USB-C**: J2.CC1→R9→GND · J2.CC2→R10→GND (5.1 k = UFP/sink, 5V only)

(Pin numbers for PCF8575/74AHCT125 are the standard TSSOP-24 / SOIC-14 pinouts — verify against
the chosen part's datasheet in KiCad.)

## KiCad 9.0.0 build recipe

Symbols / footprints (KiCad 9 stock libraries unless noted):

| Part | Symbol | Footprint |
|---|---|---|
| ESP module headers | `Connector_Generic:Conn_01x0N` (one per header: I²C, UART, 12-pin) | pin-header/socket to match the module (see open item #1) |
| PCF8575 | `Interface_Expansion:PCF8575PW` | `Package_SO:TSSOP-24_4.4x7.8mm_P0.65mm` |
| QMC5883L | not in stock libs — grab from SnapMagic/vendor, or use a 3×3 QFN generic / a breakout footprint | QFN-16 3×3, or breakout |
| 74AHCT125 | `74xx:74AHCT125` (quad, use 1 gate) | `Package_SO:SOIC-14_3.9x8.7mm_P1.27mm` |
| Encoder PEC11R | `Device:Rotary_Encoder_Switch` | `Rotary_Encoder:RotaryEncoder_Bourns_PEC11R-XXXX-XXXX` |
| Toggle SPDT | `Switch:SW_SPDT` | vendor (E-Switch 100) |
| Power button | `Switch:SW_Push` (+ LED as separate `Device:LED`) | vendor (12 mm) |
| WS2812 ×12 | `LED:WS2812B` | `LED_SMD:LED_WS2812B_PLCC4_5.0x5.0mm` |
| Status/power LEDs | `Device:LED` | 0805 or 3 mm THT |
| USB-C power | `Connector:USB_C_Receptacle_USB2.0_16P` (or GCT's) | GCT USB4125 (from GCT's KiCad lib) |
| R / C | `Device:R`, `Device:C` | 0805 |

Steps:
1. New project `sky1090_carrier` (KiCad 9.0.0).
2. **Schematic**: place symbols, wire per the net-map above, name nets exactly (`+5V`, `+3V3`,
   `GND`, `SDA`, `SCL`, `GPIO0`, `GPIO43`, `GPIO44`, `WS_DATA`, …). Annotate.
3. **Footprints**: assign per the table; ERC → fix.
4. **PCB**: update from schematic; set board outline to fit behind the module in the desk case
   (do the Onshape carrier outline first: M2 holes to the module + M3 to the case standoffs);
   place USB-C on the top edge, ring connector toward the LED-ring bolt circle, QMC5883L center
   and ≥20 mm from WS2812 traces; route; ground pour; DRC.
5. **Fab**: Gerbers → JLCPCB (optionally JLC assembly for the SMD parts).

Claude can generate the net-list content, a BOM CSV, footprint choices, and review your
schematic/PCB screenshots + ERC/DRC output — but cannot drive the KiCad GUI.

## Generated KiCad 9 schematic (importable) — `kicad/`

The schematic above has been emitted as a real, self-contained KiCad 9.0 project you can
open directly. It was generated programmatically (not by hand) so the net-map here and the
schematic stay in sync.

| File | What |
|---|---|
| `kicad/sky1090_carrier.kicad_sch` | the schematic — **open this** (File ▸ Open, or open the `.kicad_pro`) |
| `kicad/sky1090_carrier.kicad_pro` | minimal project wrapper |
| `kicad/sky1090_carrier.pdf` | flat PDF preview (no KiCad needed) |
| `kicad/gen_schematic.py` | the generator (reproducible source) |

**How it was built (reproducible):** `python3 hardware/kicad/gen_schematic.py`. The script
reads the *installed* KiCad 9 stock symbol libraries
(`/Applications/KiCad.app/Contents/SharedSupport/symbols`), extracts the exact symbol
definitions we use, embeds them in the `.kicad_sch`'s `lib_symbols` (so the file is portable
and needs no library setup), places every part on an **A2 sheet** (bands: WS2812 ring on top,
J1/U1/U2 across the middle, J2/U3/RE1 along the bottom, pull-up farm top-right), and connects
all pins with **named global labels** (net-label style — cleaner than drawn wires for a dense
carrier). It runs a **bounding-box overlap self-check** and prints `overlap check: clean`
before writing. Requires KiCad 9.0.x at the default macOS path; edit `SYM`/`OUT` at the top for
other paths. Re-running it **overwrites** the `.kicad_sch` — don't hand-edit that file while
regenerating (moving symbols in the script never changes nets/refs, so an imported PCB stays
valid).

**Verification done:** loads in KiCad 9.0.0; `kicad-cli sch erc` passes with only 8 benign
items; `kicad-cli sch export netlist` was diffed against the net-map above and matches
exactly (all rails, the D1→D12 WS2812 daisy-chain, I²C, encoder, PCF8575 controls, compass,
and every intentional no-connect). All four USB-C VBUS/GND pads resolve via the symbol's
stacked pins.

**Reference changes vs the netlist table above** (KiCad wants `<prefix><number>` refs):
`D_RX→D13`, `D_TFC→D14`, `J_PWR→J3`, `J_TOG→J4`. Their descriptive names live in the Value
field. Added `R13` (10 kΩ) as the encoder-push pull-up (the table double-booked `R7`).

**The 8 benign ERC items (expected, not bugs):**
- 5 × `lib_symbol_mismatch` on U3 — the stock `74AHCT125` *extends* `74LS125`; KiCad
  schematics must store symbols flattened, so the embedded copy differs from the on-disk
  `extends` form. Harmless. "Update Symbols from Library" would re-flatten it.
- 2 × `footprint_link_issues` — **RE1 (Bourns PEC11R)** and **U2 (QMC5883L)** footprints are
  not in KiCad stock libs (KiCad 9 ships PEC12R, not PEC11R). Add the vendor footprints
  (SnapEDA / Bourns / GCT) before layout.
- 1 × `lib_symbol_issues` — the custom `sky1090:QMC5883L` symbol's source library isn't
  registered. It's embedded so it renders fine.

**⚠ Placeholder to replace before layout:** `U2 QMC5883L` uses a **functional placeholder
symbol** (pins named VDD/GND/SDA/SCL/DRDY/SETP/SETC, generic numbering 1–7) because KiCad has
no stock QMC5883L. Its pin *numbers* are not the real QFN-16 datasheet numbering — swap in the
vendor QFN-16 symbol+footprint (and re-check C8 across SET/RESET) before routing. Everything
else uses exact KiCad 9 stock symbols.
