"""
art -- drawing aircraft.

Nothing in here knows anything about radio, and nothing in the decoder knows
anything about drawing. The two halves meet only at the aircraft table.

WHAT IS ACTUALLY USED
---------------------
    assets.json     the catalogue: which picture answers which ICAO type code
                    for which airline, plus the licence for every one of them
    assets.py       loads it and resolves (type, airline) -> a picture, or a
                    graceful fallback. Never fails, degrades instead.

The pictures themselves live in art/aircraft/ and are gitignored. They are
used under personal, non-commercial terms and are not ours to redistribute,
so a fresh clone gets the catalogue and no images -- which is why the asset
tests skip a missing PNG rather than failing.

THE SCHEMATIC ROUTE
-------------------
    a320.py         GEOMETRY only. A side profile measured off a 3-view
                    blueprint, normalized so x runs 0 (nose) to 1 (tail cone)
                    and y is measured from the fuselage centreline.
    paint.py        COLOUR only. An airline as ten fields: two fuselage
                    colours, where the split sits, tail, engines, wordmark.

The idea was that 12 shapes times 40 airlines is 480 pictures if you store
the combination, and 52 files if you store them separately -- so adding a
carrier would be one line of data rather than twelve new drawings. It also
would have survived the move to hardware, since both files are plain numbers
that a browser turns into SVG and a microcontroller turns into filled
polygons.

It was rejected as the PRIMARY route, and the reason is worth keeping: drawn
this way an airliner looks like a cartoon. The proportions are right and it
still reads as a toy, because what makes a photograph of an aeroplane look
like an aeroplane is shading, panel lines and the way light falls along the
fuselage -- none of which is in the outline. Real artwork put through
tools/normalize_artwork.py clears that bar on the first try.

It earns its place as the FALLBACK. The catalogue covers three carriers and
the sky contains hundreds, so most aircraft have no photograph and the
choice is between a schematic and a blank rectangle. A schematic in the
right colours, clearly a diagram, is the better answer -- and adding a
carrier to it is still one line. server.py serves it at
/api/livery/<designator>.svg, and it can mirror to match heading with the
titles laid out afterwards, which is the same decision the sprite pipeline
makes the expensive way.
"""
