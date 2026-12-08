// cpr.hpp -- position decoding.
//
// air_traffic_radar/cpr.py explains the scheme: an aircraft sends where it is inside a
// tile and alternates between two slightly different tilings so the receiver
// can work out which tile. This file is the port, and it exists mostly to
// record the two places where a faithful translation is the wrong translation.
//
// BOTH OF THEM ARE THE SAME MISTAKE: assuming an operator means here what it
// meant there.

#pragma once

#include <cmath>
#include <cstdint>

namespace air_traffic_radar::cpr {

inline constexpr int kNz = 15;
inline constexpr double kDLatEven = 360.0 / 60.0;
inline constexpr double kDLatOdd = 360.0 / 59.0;
inline constexpr double kCprScale = 131072.0;  // 2^17

// ---------------------------------------------------------------------------
// GOTCHA ONE: Python's % is not C++'s %.
// ---------------------------------------------------------------------------
//
// The latitude zone index j runs across the whole globe and is negative for
// roughly half of it, so this is not an edge case, it is half the sky.
//
//     Python:   -3 % 60  ==  57      the mathematical modulo
//     C++:      -3 % 60  ==  -3      the sign follows the dividend
//
// A zone index of -3 puts the aircraft about 18 degrees south of where it is.
// The Python file flags this at both lines where it matters; this is what
// those flags were for.
constexpr int Mod(int value, int divisor) {
    const int r = value % divisor;
    return r < 0 ? r + divisor : r;
}

// ---------------------------------------------------------------------------
// GOTCHA TWO: fmod and floor(a/b) can disagree, in either language.
// ---------------------------------------------------------------------------
//
// Splitting a coordinate into "which cell" and "how far across it" the obvious
// way asks the question twice, and floating point is allowed to answer it
// differently each time. At longitude -60 with 42 cells the width is
// 8.571428571428571 and:
//
//     -60 / width     ->  -7.0                 exactly on the boundary
//     fmod(-60,width) ->   8.57142857142857    one ulp under a whole cell
//
// One whole cell apart. About 570 km, at a handful of exact longitudes, in a
// position that looks entirely reasonable.
//
// Found by the round-trip sweep in the Python test suite, not by reading the
// code. The fix is to take the quotient once and derive both answers from it,
// so they cannot disagree however the division rounded.
struct ZoneAndFraction {
    double zone;
    double fraction;  // always in [0, 1)
};

inline ZoneAndFraction Split(double value, double step) {
    const double q = value / step;
    const double zone = std::floor(q);
    return {zone, q - zone};
}

// How many longitude cells does the band at this latitude get?
//
// Evaluated rather than tabled, same as the Python. The three special cases
// are in the standard itself, not patches over the singularity at the pole --
// though they also keep the arithmetic away from it.
inline int Nl(double lat) {
    if (lat == 0.0) return 59;
    const double a = std::fabs(lat);
    if (a == 87.0) return 2;
    if (a > 87.0) return 1;

    const double numerator = 1.0 - std::cos(M_PI / (2.0 * kNz));
    const double c = std::cos(M_PI / 180.0 * a);
    return static_cast<int>(std::floor(2.0 * M_PI / std::acos(1.0 - numerator / (c * c))));
}

inline int NlFor(double lat, bool odd) {
    const int n = Nl(lat) - (odd ? 1 : 0);
    return n > 0 ? n : 1;
}

struct Position {
    double lat;
    double lon;
    bool ok;
};

// Two messages, no prior knowledge. How an aircraft is acquired.
inline Position DecodeGlobal(std::uint32_t even_lat, std::uint32_t even_lon,
                             std::uint32_t odd_lat, std::uint32_t odd_lon,
                             bool odd_is_newer) {
    const double lat_even = even_lat / kCprScale;
    const double lat_odd = odd_lat / kCprScale;
    const double lon_even = even_lon / kCprScale;
    const double lon_odd = odd_lon / kCprScale;

    const int j = static_cast<int>(
        std::floor(59.0 * lat_even - 60.0 * lat_odd + 0.5));

    // Mod(), not %. See gotcha one.
    double rlat_even = kDLatEven * (Mod(j, 60) + lat_even);
    double rlat_odd = kDLatOdd * (Mod(j, 59) + lat_odd);
    if (rlat_even >= 270.0) rlat_even -= 360.0;
    if (rlat_odd >= 270.0) rlat_odd -= 360.0;

    // The check most implementations skip. If the pair straddles a latitude
    // band the two messages used different-sized longitude grids, and
    // combining them gives a confident, plausible, wrong answer.
    if (Nl(rlat_even) != Nl(rlat_odd)) return {0.0, 0.0, false};

    const int n_lon = Nl(rlat_even);
    const int m = static_cast<int>(
        std::floor(lon_even * (n_lon - 1) - lon_odd * n_lon + 0.5));

    double lat, lon;
    if (odd_is_newer) {
        lat = rlat_odd;
        const int ni = NlFor(rlat_odd, true);
        lon = (360.0 / ni) * (Mod(m, ni) + lon_odd);
    } else {
        lat = rlat_even;
        const int ni = NlFor(rlat_even, false);
        lon = (360.0 / ni) * (Mod(m, ni) + lon_even);
    }
    if (lon >= 180.0) lon -= 360.0;
    return {lat, lon, true};
}

// One message against a reference. How an aircraft is tracked.
//
// Never fails, which is precisely the danger: a stale reference gets a
// confident answer one cell width out. The caller range-checks the result.
inline Position DecodeLocal(std::uint32_t lat_cpr_raw, std::uint32_t lon_cpr_raw,
                            bool odd, double ref_lat, double ref_lon) {
    const double lat_cpr = lat_cpr_raw / kCprScale;
    const double lon_cpr = lon_cpr_raw / kCprScale;
    const double d_lat = odd ? kDLatOdd : kDLatEven;

    const ZoneAndFraction lat_ref = Split(ref_lat, d_lat);
    const double j = lat_ref.zone + std::floor(0.5 + lat_ref.fraction - lat_cpr);
    const double lat = d_lat * (j + lat_cpr);

    // Order matters: NL needs a latitude, so latitude has to come first.
    const double d_lon = 360.0 / NlFor(lat, odd);
    const ZoneAndFraction lon_ref = Split(ref_lon, d_lon);
    const double m = lon_ref.zone + std::floor(0.5 + lon_ref.fraction - lon_cpr);
    double lon = d_lon * (m + lon_cpr);
    if (lon >= 180.0) lon -= 360.0;

    return {lat, lon, true};
}

}  // namespace air_traffic_radar::cpr
