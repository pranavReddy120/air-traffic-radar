"""
assets.py -- look up which picture to draw for an aircraft.

    from air_traffic_radar.art import assets
    hit = assets.resolve("B38M", "ACA")
    print(hit.asset_id, hit.path, hit.exact)     # b38m_aca  .../b38m_aca.png  True

WHAT PROBLEM THIS SOLVES
------------------------
A decoded message gives you two strings: an ICAO (International Civil
Aviation Organization) type code like "B38M", and an airline designator like
"ACA", pulled off the callsign. Neither is a filename. Something has to turn
that pair into a picture, and it has to do something sensible when we have no
picture, which will be most of the time.

WHY NOT JUST NAME THE FILES AND GUESS
-------------------------------------
That is what we did until now: build "b38m_aca.png" from the two strings and
hope it exists. It breaks for a reason that is easy to miss.

Boeing sells the same-looking aeroplane under about a dozen type codes. A
737-700, a 737-800, a 737-900 and a MAX 8 are B73G, B738, B739 and B38M.
Filename guessing needs four copies of one picture to cover them, and four
copies is 88 kilobytes of flash for one airline. Multiply by thirty airlines
and the catalogue no longer fits on the board.

So the codes are grouped into FAMILIES. Every 737 variant maps to the family
"b737", and one picture serves all of them. That is the whole reason this
file exists, and it is where the memory saving comes from.

THE FALLBACK CHAIN
------------------
Coverage will always be partial. There are ~1,400 airline designators and we
will have maybe forty pictures. So resolution walks from specific to general
and stops at the first thing that exists:

    1. this family in this airline's paint      b737 + WJA  -> b738_wja.png
    2. this family unpainted                    b737        -> b737_generic.png
    3. anything of roughly this shape           narrowbody  -> generic_narrowbody.png
    4. nothing                                  -> caller draws a plain blip

Every step is a real answer, so the display never has a hole in it. An
unknown business jet gets a generic narrowbody silhouette, which is honest,
rather than a missing-image box.

WHERE THE DATA LIVES
--------------------
assets.json, right next to this file. This module contains no aircraft data
at all, only the lookup logic. Adding a picture is editing the JSON, which
means you can do it without touching Python and the firmware can read the
same file to build its own index.
"""

import json
import os
from dataclasses import dataclass


HERE = os.path.dirname(os.path.abspath(__file__))
MANIFEST = os.path.join(HERE, "assets.json")
# The top-level aircraft/ folder -- AirCanada/AC_A220.png and so on -- shared
# with the hardware desk-radar mock, so there is one set of pictures, not two.
IMAGE_DIR = os.path.join(os.path.dirname(os.path.dirname(HERE)), "aircraft")


@dataclass(frozen=True)
class Match:
    """
    One resolution result.

    asset_id  the catalogue key, e.g. "b738_wja". None when nothing matched.
    path      absolute path to the PNG, or None.
    family    the airframe family we decided on, e.g. "b737".
    level     how good the match is. "exact" > "family" > "shape" > "none".
    exact     convenience: True only when we have this airline's actual paint.
    """
    asset_id: str
    path: str
    family: str
    level: str

    @property
    def exact(self):
        return self.level == "exact"


class Catalogue:
    """
    The manifest, loaded once and turned into lookup tables.

    Reading JSON is cheap but doing it per aircraft per second is not, and on
    the Pi this runs inside the display loop. So everything is built up front
    into plain dicts and every later lookup is a couple of hash lookups.
    """

    def __init__(self, manifest=MANIFEST, image_dir=IMAGE_DIR):
        with open(manifest) as f:
            data = json.load(f)

        self.image_dir = image_dir
        self.families = data["families"]
        self.shapes = data["shapes"]
        self.assets = data["assets"]

        # ICAO type code -> family. Inverted from the JSON, which lists codes
        # under each family because that is the readable direction to edit.
        self.type_to_family = {}
        for family, spec in self.families.items():
            for code in spec["types"]:
                # A code claimed by two families is a data bug, not something
                # to silently resolve. Say so at load time rather than
                # producing a mystery wrong picture at runtime.
                if code in self.type_to_family and self.type_to_family[code] != family:
                    raise ValueError(
                        f"type code {code} claimed by both "
                        f"{self.type_to_family[code]} and {family}")
                self.type_to_family[code] = family

        # (family, airline) -> asset id. This is the table that does the work.
        #
        # An asset may also claim specific type codes with "types". That exists
        # because a family is a drawing, not an aeroplane: A320 and A321 are one
        # family, and if an airline has distinct art for both, one would quietly
        # overwrite the other here and half the fleet would show the wrong
        # length. An asset that claims types is a specialisation, so it does NOT
        # become the family default -- the unclaimed asset stays the fallback
        # for every other code in the family.
        self.by_family_operator = {}
        self.by_type_operator = {}
        for asset_id, spec in self.assets.items():
            claimed = [t.upper() for t in spec.get("types", [])]
            for op in spec.get("operators", []):
                for code in claimed:
                    if (code, op) in self.by_type_operator:
                        raise ValueError(
                            f"type {code} for {op} claimed by both "
                            f"{self.by_type_operator[(code, op)]} and {asset_id}")
                    self.by_type_operator[(code, op)] = asset_id
                if claimed:
                    continue
                key = (spec["family"], op)
                if key in self.by_family_operator:
                    raise ValueError(
                        f"{op} has two default assets for family {spec['family']}: "
                        f"{self.by_family_operator[key]} and {asset_id}. "
                        f"Give one of them a \"types\" list.")
                self.by_family_operator[key] = asset_id

        # Every claimed code must belong to the family the asset declares,
        # or the fallback chain would jump between airframes.
        for (code, op), asset_id in self.by_type_operator.items():
            fam = self.assets[asset_id]["family"]
            if self.type_to_family.get(code) != fam:
                raise ValueError(
                    f"{asset_id} claims type {code}, which belongs to family "
                    f"{self.type_to_family.get(code)}, not {fam}")

    # -- internals ---------------------------------------------------------

    def _file_for(self, asset_id):
        """Path for a catalogued asset, or None if the PNG is missing."""
        spec = self.assets.get(asset_id)
        name = spec["file"] if spec else asset_id + ".png"
        path = os.path.join(self.image_dir, name)
        return path if os.path.exists(path) else None

    # -- the public call ---------------------------------------------------

    def resolve(self, icao_type, operator=None):
        """
        Turn (type code, airline designator) into a picture.

        Both arguments may be None or unknown, which is the normal case for
        private and military traffic. Always returns a Match; check .path
        for None to know whether there is anything to draw.
        """
        icao_type = (icao_type or "").upper().strip()
        operator = (operator or "").upper().strip() or None
        family = self.type_to_family.get(icao_type)

        # 0. this exact type in this airline's paint, when the airline has
        #    distinct art for two variants that share a family
        if operator:
            asset_id = self.by_type_operator.get((icao_type, operator))
            if asset_id:
                path = self._file_for(asset_id)
                if path:
                    return Match(asset_id, path, family, "exact")

        # 1. the airline's own paint on this airframe
        if family and operator:
            asset_id = self.by_family_operator.get((family, operator))
            if asset_id:
                path = self._file_for(asset_id)
                if path:
                    return Match(asset_id, path, family, "exact")

        # 2. an unpainted example of this airframe
        if family:
            path = self._file_for(family + "_generic")
            if path:
                return Match(family + "_generic", path, family, "family")

        # 3. anything of roughly the right shape
        shape = self.families.get(family, {}).get("shape") if family else None
        fallback = self.shapes.get(shape) if shape else None
        if fallback:
            path = self._file_for(fallback)
            if path:
                return Match(fallback, path, family, "shape")

        # 4. nothing. The caller draws a blip.
        return Match(None, None, family, "none")

    # -- housekeeping ------------------------------------------------------

    def missing(self):
        """Catalogued assets whose PNG is not on disk. Should be empty."""
        return [a for a in self.assets if not self._file_for(a)]

    def orphans(self):
        """PNGs on disk that no manifest entry claims."""
        if not os.path.isdir(self.image_dir):
            return []
        claimed = {s["file"] for s in self.assets.values()}
        found = []
        for folder, _, names in os.walk(self.image_dir):
            for name in names:
                if name.endswith(".png"):
                    rel = os.path.relpath(os.path.join(folder, name), self.image_dir)
                    found.append(rel.replace(os.sep, "/"))
        return sorted(f for f in found if f not in claimed)

    def coverage(self):
        """
        How many type codes each asset covers.

        This is the number that justifies the whole file: one WestJet picture
        answering seventeen different 737 type codes is sixteen copies of a
        22 KB sprite that never get made.
        """
        out = {}
        for asset_id, spec in self.assets.items():
            out[asset_id] = len(self.families[spec["family"]]["types"])
        return out


# One shared instance, because the manifest never changes at runtime.
_CATALOGUE = None


def catalogue():
    global _CATALOGUE
    if _CATALOGUE is None:
        _CATALOGUE = Catalogue()
    return _CATALOGUE


def resolve(icao_type, operator=None):
    """Module-level shortcut. See Catalogue.resolve."""
    return catalogue().resolve(icao_type, operator)


# ---------------------------------------------------------------------------
# Self-test. Run:  python -m air_traffic_radar.art.assets
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    c = catalogue()

    print(f"{len(c.assets)} assets, {len(c.families)} families, "
          f"{len(c.type_to_family)} type codes mapped\n")

    cases = [
        ("B38M", "ACA", "Air Canada MAX 8, the picture we have"),
        ("B739", "ACA", "different 737 variant, same airline, same picture"),
        ("B738", "WJA", "WestJet"),
        ("B38M", "WJA", "WestJet MAX, generalises to the same picture"),
        ("A321", "BAW", "A321 resolves to the A320-family picture"),
        ("B77W", "AAL", "777-300ER uses the 777-200 picture"),
        ("A359", "ACA", "we have no A350, and no A350 generic yet"),
        ("B738", "RYR", "airline we have no paint for"),
        ("C172", None,  "light aircraft, unknown to every family"),
        (None,   None,  "nothing decoded yet"),
    ]
    width = max(len(n) for _, _, n in cases)
    for typ, op, note in cases:
        m = c.resolve(typ, op)
        got = m.asset_id or "-- blip --"
        print(f"  {str(typ):5} {str(op):5} -> {got:20} [{m.level:6}]  {note}")

    print("\ncoverage (type codes served by each picture):")
    for asset_id, n in sorted(c.coverage().items(), key=lambda kv: -kv[1]):
        saved = (n - 1) * 22
        print(f"  {asset_id:12} {n:3} codes    saves ~{saved:4} KB of flash")

    miss, orph = c.missing(), c.orphans()
    print(f"\nmissing files: {miss or 'none'}")
    print(f"unclaimed files: {orph or 'none'}")


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# You hand it "what kind of aeroplane" and "which airline", and it hands back
# the picture to draw.
#
# The clever part is not the lookup, it is the grouping. Aeroplane type codes
# are absurdly specific: Boeing has about a dozen codes for aircraft that look
# identical from a hundred metres away, never mind at 196 pixels wide. If every
# code needed its own picture we would need hundreds of them and they would not
# fit on the board. Grouping them into families means one WestJet picture
# answers every WestJet 737 question, whatever the variant.
#
# The second part is never failing. We will never have every airline, so
# instead of "picture not found" the lookup steps down: this airline's paint,
# then any aircraft of this type, then any aircraft of this general shape,
# then nothing. Each step is still a useful thing to draw.
#
# HOW IT FITS IN
#
#   frame.py / decode.py   ->  callsign and ICAO address
#   registry.py            ->  ICAO address -> type code, e.g. "B38M"
#   airlines.py            ->  callsign     -> operator,  e.g. "ACA"
#   assets.py              ->  (type, operator) -> a PNG          <- here
#   to_rgb565.py           ->  that PNG -> bytes the display blits
#
# WHAT YOU SHOULD SEE
#
#     $ python -m air_traffic_radar.art.assets
#     6 assets, 10 families, 63 type codes mapped
#
#       B38M  ACA   -> b38m_aca            [exact ]  Air Canada MAX 8...
#       B739  ACA   -> b38m_aca            [exact ]  different 737 variant...
#       B738  RYR   -> -- blip --          [none  ]  airline we have no paint for
#
# The second line is the point of the whole file. We never made a picture
# called b739_aca, and we never will, because the family table already knows
# a 737-900 and a MAX 8 are the same drawing.
#
# ADDING A PICTURE
#
#   1. put the PNG in air_traffic_radar/art/aircraft/
#   2. add an entry to assets.json: file, family, operators, source
#   3. run this file. "unclaimed files" should go back to none.
#
# WHY THE SOURCE FIELD IS NOT OPTIONAL
#
# Some of these come from FlightGear and are GPL, which means anything derived
# from them is GPL too. Others are illustrations used with specific permission
# for specific images. Those are not the same licence and they cannot be
# treated the same way. Recording it per asset, in the same file as the asset,
# is the only version of this that stays true six months from now.
# ===========================================================================
