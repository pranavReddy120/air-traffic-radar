// decode.hpp -- framing and payload, the whole hot path.
//
// Everything in this file is a header so the compiler can inline the lot into
// one loop body. That is the point of a hot path: the win is not any single
// clever line, it is that after inlining there are no calls, no branches on
// data the optimiser cannot see, and the whole per-message working set is a
// few registers.
//
// The Python equivalents in air_traffic_radar/frame.py and air_traffic_radar/decode.py carry the
// explanations of the protocol. This file carries the port.

#pragma once

#include <cmath>
#include <cstdint>
#include <cstring>

#include <air_traffic_radar/crc.hpp>

namespace air_traffic_radar {

// A parsed message.
//
// `raw` BORROWS the caller's bytes rather than owning a copy, and that is a
// deliberate departure from the Python, where Frame is a dataclass holding
// its own `bytes`. Python has no choice; C++ does, and the copy was costing
// about 4 ns of a 25 ns parse -- roughly a sixth of it, to duplicate 14 bytes
// that were already in L1 and that nobody was going to modify.
//
// The cost of borrowing is that a Frame is only valid while the buffer it
// came from is. On the read path that buffer is the input block, which
// outlives every frame in it, so this is free. It would not be free if
// anything queued Frames for later, and if that ever happens the fix is to
// queue the 14 bytes rather than to put the copy back here.
struct Frame {
    const std::uint8_t* raw;   // borrowed -- see above
    int length;        // 7 or 14
    int df;
    int tc;            // -1 when not a DF17
    std::uint32_t icao;
    bool crc_ok;
    bool parity_stripped;
    int repaired;      // bit index, or -1
};

// Two hex characters to a byte, without touching the C library.
//
// strtoul on a two-character substring costs a locale check, a base check and
// a function call per byte. This is a shift and two table-free lookups, and it
// is inlined into the read loop. The parser is not the thing being measured,
// but a slow parser makes the measurement of everything else harder to trust.
constexpr int HexNibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

inline bool HexToBytes(const char* hex, int hex_len, std::uint8_t* out) {
    for (int i = 0; i < hex_len; i += 2) {
        const int hi = HexNibble(hex[i]);
        const int lo = HexNibble(hex[i + 1]);
        if (hi < 0 || lo < 0) return false;
        out[i / 2] = static_cast<std::uint8_t>((hi << 4) | lo);
    }
    return true;
}

// The 56-bit ME payload as one integer.
//
// Same reasoning as the Python: the fields inside do not line up with byte
// boundaries, so as one wide integer every field is a shift and a mask
// instead of a stitch. Python needs arbitrary precision for this and pays for
// it; here it is a uint64_t and free.
inline std::uint64_t MessageField(const std::uint8_t* raw) {
    std::uint64_t me = 0;
    for (int i = 4; i < 11; ++i) {
        me = (me << 8) | raw[i];
    }
    return me;
}

// Parse a message.
//
// `repair_scratch`, when given, is a 14-byte buffer the parser may write a
// repaired copy into; the returned Frame then points at it instead of at the
// input. Passing nullptr turns error correction off, which is the default
// because a repaired frame is a claim rather than an observation.
//
// The scratch buffer is the caller's rather than a static, so this stays
// reentrant and thread-safe. One buffer per decoding thread, reused for
// every message, allocated once.
inline bool ParseFrame(const std::uint8_t* raw, int length, Frame* out,
                       std::uint8_t* repair_scratch = nullptr) {
    if (length != 7 && length != 14) return false;

    out->raw = raw;
    out->length = length;
    out->df = raw[0] >> 3;
    out->tc = -1;
    out->icao = 0;
    out->crc_ok = false;
    out->parity_stripped = false;
    out->repaired = -1;

    if (repair_scratch && length == 14 && Syndrome(raw, 14) != 0) {
        const int bit = LocateError(raw, 14);
        if (bit >= 0) {
            std::memcpy(repair_scratch, raw, 14);
            repair_scratch[bit / 8] ^=
                static_cast<std::uint8_t>(0x80u >> (bit % 8));
            if ((repair_scratch[0] >> 3) == 17) {
                out->raw = repair_scratch;
                out->df = 17;
                out->repaired = bit;
            }
        }
    }

    if (out->df == 17) {
        out->crc_ok = Syndrome(out->raw, 14) == 0;
        if (!out->crc_ok && out->raw[11] == 0 && out->raw[12] == 0 &&
            out->raw[13] == 0) {
            out->parity_stripped = true;
        }
        out->icao = (static_cast<std::uint32_t>(out->raw[1]) << 16) |
                    (static_cast<std::uint32_t>(out->raw[2]) << 8) |
                    static_cast<std::uint32_t>(out->raw[3]);
        out->tc = out->raw[4] >> 3;
    }
    return true;
}

// ---------------------------------------------------------------------------
// Callsign
// ---------------------------------------------------------------------------

inline constexpr char kCharset[65] =
    "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######";

// Writes 9 bytes: up to 8 characters and a terminator. Trailing spaces
// trimmed, '#' placeholders kept -- corruption should be visible, not
// smoothed over.
inline bool DecodeCallsign(const std::uint8_t* raw, char* out) {
    const std::uint64_t me = MessageField(raw);
    const int tc = static_cast<int>(me >> 51);
    if (tc < 1 || tc > 4) {
        out[0] = '\0';
        return false;
    }
    int n = 0;
    for (int i = 0; i < 8; ++i) {
        const int shift = 42 - i * 6;
        out[n++] = kCharset[(me >> shift) & 0x3F];
    }
    while (n > 0 && out[n - 1] == ' ') --n;
    out[n] = '\0';
    return true;
}

// ---------------------------------------------------------------------------
// Altitude
// ---------------------------------------------------------------------------

constexpr int GrayToInt(int value) {
    value ^= value >> 8;
    value ^= value >> 4;
    value ^= value >> 2;
    value ^= value >> 1;
    return value;
}

// The Q-bit-clear form: 100-foot steps, Gray coded, digits interleaved in the
// pin order of 1950s hardware. Documented as being for altitudes above
// 50,175 ft, which reads as skippable -- and is not. Aircraft 405B78 in the
// sample transmits it at 1,500 feet because its transponder does not set the
// Q bit.
inline bool GillhamToFeet(int ac12, int* feet) {
    const auto bit = [ac12](int shift) { return (ac12 >> shift) & 1; };

    const int c1 = bit(11), a1 = bit(10), c2 = bit(9), a2 = bit(8);
    const int c4 = bit(7), a4 = bit(6), b1 = bit(5);
    const int b2 = bit(3), d2 = bit(2), b4 = bit(1), d4 = bit(0);

    const int n500 = GrayToInt((d2 << 7) | (d4 << 6) | (a1 << 5) | (a2 << 4) |
                               (a4 << 3) | (b1 << 2) | (b2 << 1) | b4);
    int n100 = GrayToInt((c1 << 2) | (c2 << 1) | c4);

    if (n100 == 0 || n100 == 5 || n100 == 6) return false;
    if (n100 == 7) n100 = 5;
    if (n500 % 2) n100 = 6 - n100;

    *feet = n500 * 500 + n100 * 100 - 1300;
    return true;
}

inline bool DecodeAltitude(int ac12, bool gnss, int* feet) {
    if (ac12 == 0) return false;
    if (gnss) {
        *feet = static_cast<int>(std::lround(ac12 * 3.28084));
        return true;
    }
    if ((ac12 >> 4) & 1) {
        const int n = ((ac12 >> 5) << 4) | (ac12 & 0x0F);
        *feet = n * 25 - 1000;
        return true;
    }
    return GillhamToFeet(ac12, feet);
}

// ---------------------------------------------------------------------------
// Airborne position
// ---------------------------------------------------------------------------

struct PositionMessage {
    std::uint32_t lat_cpr;
    std::uint32_t lon_cpr;
    bool odd;
    int altitude_ft;
    bool has_altitude;
    bool gnss;
};

inline bool DecodePosition(const std::uint8_t* raw, PositionMessage* out) {
    const std::uint64_t me = MessageField(raw);
    const int tc = static_cast<int>(me >> 51);

    bool gnss;
    if (tc >= 9 && tc <= 18) {
        gnss = false;
    } else if (tc >= 20 && tc <= 22) {
        gnss = true;
    } else {
        return false;
    }

    out->gnss = gnss;
    out->altitude_ft = 0;   // defined even when has_altitude is false, so a
                            // caller that forgets to check reads a zero
                            // rather than whatever was on the stack
    out->lat_cpr = static_cast<std::uint32_t>((me >> 17) & 0x1FFFF);
    out->lon_cpr = static_cast<std::uint32_t>(me & 0x1FFFF);
    out->odd = ((me >> 34) & 1) != 0;
    out->has_altitude =
        DecodeAltitude(static_cast<int>((me >> 36) & 0xFFF), gnss,
                       &out->altitude_ft);
    return true;
}

// ---------------------------------------------------------------------------
// Velocity
// ---------------------------------------------------------------------------

struct Velocity {
    int subtype;
    double speed;          // ground speed or airspeed, knots
    double angle;          // track or heading, degrees
    bool has_speed;
    bool has_angle;
    bool ground_speed;     // false means airspeed and heading
    bool true_airspeed;
    int vertical_rate_fpm;
    bool has_vertical_rate;
    int gnss_baro_diff_ft;
    bool has_diff;
};

inline bool DecodeVelocity(const std::uint8_t* raw, Velocity* out) {
    const std::uint64_t me = MessageField(raw);
    if ((me >> 51) != 19) return false;

    const int subtype = static_cast<int>((me >> 48) & 0x7);
    if (subtype < 1 || subtype > 4) return false;

    out->subtype = subtype;
    out->has_speed = false;
    out->has_angle = false;
    out->true_airspeed = false;
    const int scale = (subtype == 2 || subtype == 4) ? 4 : 1;
    out->ground_speed = (subtype == 1 || subtype == 2);

    if (out->ground_speed) {
        const int ew_sign = static_cast<int>((me >> 42) & 1);
        const int ew_raw = static_cast<int>((me >> 32) & 0x3FF);
        const int ns_sign = static_cast<int>((me >> 31) & 1);
        const int ns_raw = static_cast<int>((me >> 21) & 0x3FF);

        if (ew_raw && ns_raw) {
            const double v_ew = (ew_raw - 1) * scale * (ew_sign ? -1.0 : 1.0);
            const double v_ns = (ns_raw - 1) * scale * (ns_sign ? -1.0 : 1.0);
            out->speed = std::hypot(v_ew, v_ns);
            // atan2(east, north), arguments swapped on purpose: compass
            // bearings run clockwise from north, maths angles anticlockwise
            // from east, and swapping converts between them in one step.
            double track = std::atan2(v_ew, v_ns) * 180.0 / M_PI;
            if (track < 0.0) track += 360.0;
            out->angle = track;
            out->has_speed = out->has_angle = true;
        }
    } else {
        if ((me >> 42) & 1) {
            out->angle = static_cast<double>((me >> 32) & 0x3FF) / 1024.0 * 360.0;
            out->has_angle = true;
        }
        const int as_raw = static_cast<int>((me >> 21) & 0x3FF);
        if (as_raw) {
            out->speed = (as_raw - 1) * scale;
            out->true_airspeed = ((me >> 31) & 1) != 0;
            out->has_speed = true;
        }
    }

    const int vr_raw = static_cast<int>((me >> 10) & 0x1FF);
    out->has_vertical_rate = vr_raw != 0;
    out->vertical_rate_fpm = 0;
    if (vr_raw) {
        out->vertical_rate_fpm = (vr_raw - 1) * 64;
        if ((me >> 19) & 1) out->vertical_rate_fpm = -out->vertical_rate_fpm;
    }

    const int diff_raw = static_cast<int>(me & 0x7F);
    out->has_diff = diff_raw != 0;
    out->gnss_baro_diff_ft = 0;
    if (diff_raw) {
        out->gnss_baro_diff_ft = (diff_raw - 1) * 25;
        if ((me >> 7) & 1) out->gnss_baro_diff_ft = -out->gnss_baro_diff_ft;
    }
    return true;
}

}  // namespace air_traffic_radar
