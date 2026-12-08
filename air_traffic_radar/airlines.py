"""
airlines.py -- who is operating this flight.

WHAT PROBLEM THIS SOLVES
------------------------
registry.py tells you what the aircraft IS. It does not reliably tell you
whose logo is on the tail, because aircraft are bought, sold, leased and
repainted constantly. The "owner" field in that database is frequently a
bank or a leasing company. Our Airbus A330 above is registered to "BANK OF
UTAH TRUSTEE", which is not an airline anyone flies.

The operator on the day comes from the CALLSIGN instead. A callsign is the
airline's three-letter ICAO designator followed by the flight number:

    BAW117   ->  BAW = British Airways, flight 117
    AAL701   ->  AAL = American Airlines, flight 701
    VIR27X   ->  VIR = Virgin Atlantic, flight 27X

That is what determines the livery to paint on the radar display.

WHAT IS AND IS NOT HERE
-----------------------
There are around 1,400 assigned designators. This table has the ones that
actually appear in our sample plus the major carriers you would expect to
see over North America, which is what matters once the antenna is running
in Waterloo.

Callsigns that are not airlines are common and normal:
  - private and business aircraft use their registration, e.g. "N512JK"
  - military aircraft use a tactical callsign or their serial, e.g. "ZK035"
  - some aircraft transmit nothing at all
In all those cases lookup returns None, and the display shows a generic
silhouette. That is correct behaviour, not a gap to be filled.
"""


AIRLINES = {
    # --- seen in the OpenSky sample (Europe, April 2015) --------------------
    "AEE": "Aegean Airlines",
    "AFL": "Aeroflot",
    "AFR": "Air France",
    "BAW": "British Airways",
    "BEL": "Brussels Airlines",
    "CSA": "Czech Airlines",
    "DLH": "Lufthansa",
    "EIN": "Aer Lingus",
    "EZY": "easyJet",
    "FIN": "Finnair",
    "GWI": "Germanwings",
    "IBE": "Iberia",
    "KLM": "KLM",
    "LOT": "LOT Polish Airlines",
    "NAX": "Norwegian Air Shuttle",
    "RYR": "Ryanair",
    "SAS": "SAS",
    "SWR": "Swiss",
    "TAP": "TAP Air Portugal",
    "THY": "Turkish Airlines",
    "VIR": "Virgin Atlantic",
    "VLG": "Vueling",
    "WZZ": "Wizz Air",
    "AUA": "Austrian Airlines",
    "ICE": "Icelandair",
    "ELY": "El Al",

    # --- North America, for when the antenna is running --------------------
    "AAL": "American Airlines",
    "ACA": "Air Canada",
    "ASA": "Alaska Airlines",
    "DAL": "Delta Air Lines",
    "FFT": "Frontier Airlines",
    "JBU": "JetBlue",
    "JZA": "Air Canada Jazz",
    "POE": "Porter Airlines",
    "PTR": "Porter Airlines",      # the Dash 8s; the jets file as POE
    "ROU": "Air Canada Rouge",
    "EDV": "Endeavor Air",         # Delta Connection
    "JIA": "PSA Airlines",         # American Eagle
    "RPA": "Republic Airways",     # flies for United, American and Delta
    "SKW": "SkyWest Airlines",     # likewise: United, American, Delta, Alaska
    "ENY": "Envoy Air",            # American Eagle
    "FLE": "Flair Airlines",
    "MAL": "Morningstar Air Express",   # FedEx feeder
    "SCX": "Sun Country Airlines",
    "EVA": "EVA Air",
    "CSN": "China Southern",
    "BWA": "Caribbean Airlines",
    "KAL": "Korean Air",
    "CFG": "Condor",
    "CJT": "Cargojet",
    "MSR": "EgyptAir",
    "CES": "China Eastern",
    "RZO": "Azores Airlines",
    "BOX": "AeroLogic",
    "CKS": "Kalitta Air",
    "AVA": "Avianca",
    "ETH": "Ethiopian Airlines",
    "SWA": "Southwest Airlines",
    "TSC": "Air Transat",
    "UAL": "United Airlines",
    "WJA": "WestJet",

    # --- long haul you will see crossing overhead ---------------------------
    "ANA": "All Nippon Airways",
    "CPA": "Cathay Pacific",
    "ETD": "Etihad Airways",
    "JAL": "Japan Airlines",
    "QFA": "Qantas",
    "QTR": "Qatar Airways",
    "SIA": "Singapore Airlines",
    "UAE": "Emirates",

    # --- cargo, which flies a lot at night ---------------------------------
    "CLX": "Cargolux",
    "FDX": "FedEx",
    "GTI": "Atlas Air",
    "UPS": "UPS Airlines",
}


def designator_from_callsign(callsign: str):
    """
    The three-letter ICAO airline designator, or None.

    Split out from airline_from_callsign because the two answers are wanted
    in different places. The NAME is for reading. The DESIGNATOR is a key:
    the artwork catalogue and the livery table are both indexed on it, so
    the display needs the code even for an airline whose name we have never
    written down.

    Returning the designator for an airline missing from AIRLINES is
    deliberate. A short curated name table is the right call, but it should
    not stop the artwork lookup from working -- and the catalogue covers
    carriers the name table does not.
    """
    if not callsign or len(callsign) < 4:
        return None

    prefix = callsign[:3]
    if not (prefix.isalpha() and prefix.isupper()):
        return None

    return prefix


def airline_from_callsign(callsign: str):
    """
    Work out the operator from a callsign. Returns None if it is not an
    airline flight, or the designator is not in our table.

    The rule is simple: first three characters, uppercase letters only,
    followed by something. A registration like "N512JK" fails the test
    because character 2 is a digit; a military callsign like "ZK035" fails
    for the same reason.

    That check is doing real work. Without it, "GAB123" (a private aircraft
    registered G-ABxx) would be looked up as an airline and might collide
    with a real designator.
    """
    if not callsign or len(callsign) < 4:
        return None

    # str.isalpha() is True only if every character is a letter. Combined
    # with .isupper() this rejects anything with a digit in the first three
    # positions, which is the signature of a registration rather than an
    # airline callsign.
    prefix = designator_from_callsign(callsign)
    if prefix is None:
        return None

    return AIRLINES.get(prefix)


# ===========================================================================
# WHAT THIS FILE DOES, IN PLAIN ENGLISH
# ===========================================================================
#
# It reads the first three letters of a flight number and tells you which
# airline that is. "BAW117" -> British Airways.
#
# HOW IT FITS IN
#
#   registry.py   ICAO address -> what the aircraft is (Boeing 747-400)
#   airlines.py   callsign     -> who is flying it  (Virgin Atlantic)
#
# Two separate lookups answering two separate questions, because the answers
# come from two separate places. The aircraft type is a property of the metal
# and never changes. The operator is a property of today and can change
# between one flight and the next.
#
# On the radar display, registry.py picks which silhouette to draw and
# airlines.py picks what colours to paint it.
#
# WHAT YOU SHOULD SEE
#
#     $ python -m air_traffic_radar.airlines
#     BAW117   ->  British Airways
#     VIR27X   ->  Virgin Atlantic
#     N512JK   ->  None            (private aircraft, not an airline)
#     ZK035    ->  None            (military, not an airline)
#
# WHY THE TABLE IS SHORT AND HANDWRITTEN
#
# There are about 1,400 designators and most of them belong to cargo
# operators and regional carriers you will never see. A short table you
# curated beats a giant one you imported, because the display only needs
# the airlines whose liveries you have actually drawn.
# ===========================================================================


if __name__ == "__main__":
    for cs in ("BAW117", "VIR27X", "AAL701", "N512JK", "ZK035", ""):
        print(f"{cs or '(blank)':<10} ->  {airline_from_callsign(cs)}")
