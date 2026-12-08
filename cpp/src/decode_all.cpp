// decode_all.cpp -- dump every decoded field, so Python and C++ can be diffed.
//
//     ./build/decode_all ../data/sample.txt          every frame
//     ./build/decode_all --nl                        the NL(lat) sweep
//
// The plan calls for the two implementations to agree on all 304,131 frames,
// and this is the half of that which is written in C++. tools/compare_cpp.py
// produces the same lines from the Python and diffs them.
//
// WHY A TEXT DUMP RATHER THAN LINKING THEM TOGETHER
// -------------------------------------------------
// Because a shared library, or pybind11, or ctypes, would let the two share
// something -- a header, a struct layout, a constant. The whole value of this
// check is that they share nothing but the input bytes and the specification.
// Two programs, two files of text, one diff.
//
// It also means the C++ side can be checked without a Python interpreter
// anywhere near it, which will matter on the microcontroller.

#include <cinttypes>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include <air_traffic_radar/cpr.hpp>
#include <air_traffic_radar/decode.hpp>

namespace {

// A fixed reference for local position decoding. Any value works as long as
// both sides use the same one; this is roughly the middle of the sample's
// traffic. Fixed rather than tracked because a stateless check is a check of
// the arithmetic, not of the aircraft table.
constexpr double kRefLat = 51.0;
constexpr double kRefLon = 1.0;

std::string ReadWholeFile(const char* path) {
    std::FILE* f = std::fopen(path, "rb");
    if (!f) {
        std::fprintf(stderr, "cannot open %s\n", path);
        std::exit(1);
    }
    std::fseek(f, 0, SEEK_END);
    const long size = std::ftell(f);
    std::fseek(f, 0, SEEK_SET);
    std::string data(static_cast<std::size_t>(size), '\0');
    if (std::fread(data.data(), 1, static_cast<std::size_t>(size), f) !=
        static_cast<std::size_t>(size)) {
        std::fprintf(stderr, "short read on %s\n", path);
        std::exit(1);
    }
    std::fclose(f);
    return data;
}

void EmitNlSweep() {
    // Every thousandth of a degree, pole to pole. NL is a step function with
    // 58 boundaries and all of its interesting behaviour is AT them, so
    // sampling wherever the sample happens to have aircraft would test almost
    // none of it.
    for (int i = -89000; i <= 89000; ++i) {
        const double lat = i / 1000.0;
        std::printf("%.3f|%d\n", lat, air_traffic_radar::cpr::Nl(lat));
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc >= 2 && std::strcmp(argv[1], "--nl") == 0) {
        EmitNlSweep();
        return 0;
    }
    if (argc < 2) {
        std::fprintf(stderr, "usage: decode_all <sample.txt> | --nl\n");
        return 1;
    }

    const std::string data = ReadWholeFile(argv[1]);
    const char* p = data.data();
    const char* end = p + data.size();

    std::vector<char> out;
    out.reserve(1 << 22);
    char line[256];
    long index = 0;

    while (p < end) {
        const char* nl = static_cast<const char*>(
            std::memchr(p, '\n', static_cast<std::size_t>(end - p)));
        const char* stop = nl ? nl : end;

        const char* comma = static_cast<const char*>(
            std::memchr(p, ',', static_cast<std::size_t>(stop - p)));
        if (comma) {
            const char* hex = comma + 1;
            const int hex_len = static_cast<int>(stop - hex);

            std::uint8_t raw[14];
            std::uint8_t scratch[14];
            air_traffic_radar::Frame frame;
            if ((hex_len == 28 || hex_len == 14) &&
                air_traffic_radar::HexToBytes(hex, hex_len, raw) &&
                air_traffic_radar::ParseFrame(raw, hex_len / 2, &frame, scratch)) {

                int n = std::snprintf(
                    line, sizeof line, "%ld|%d|%d|%d|%d|%06X|%d",
                    index, frame.df, frame.crc_ok ? 1 : 0,
                    frame.parity_stripped ? 1 : 0, frame.repaired,
                    frame.icao, frame.tc);

                if (frame.df == 17 && frame.crc_ok) {
                    const int tc = frame.tc;
                    if (tc >= 1 && tc <= 4) {
                        char call[9];
                        air_traffic_radar::DecodeCallsign(frame.raw, call);
                        n += std::snprintf(line + n, sizeof line - n, "|I|%s",
                                           call);
                    } else if ((tc >= 9 && tc <= 18) || (tc >= 20 && tc <= 22)) {
                        air_traffic_radar::PositionMessage pos{};
                        if (!air_traffic_radar::DecodePosition(frame.raw, &pos)) {
                            out.insert(out.end(), line, line + n);
                            out.push_back('\n');
                            ++index;
                            if (!nl) break;
                            p = nl + 1;
                            continue;
                        }
                        const air_traffic_radar::cpr::Position fix =
                            air_traffic_radar::cpr::DecodeLocal(pos.lat_cpr, pos.lon_cpr,
                                                      pos.odd, kRefLat, kRefLon);
                        n += std::snprintf(
                            line + n, sizeof line - n,
                            "|P|%u|%u|%d|%s|%.6f|%.6f",
                            pos.lat_cpr, pos.lon_cpr, pos.odd ? 1 : 0,
                            pos.has_altitude
                                ? std::to_string(pos.altitude_ft).c_str()
                                : "-",
                            fix.lat, fix.lon);
                    } else if (tc == 19) {
                        air_traffic_radar::Velocity vel;
                        if (air_traffic_radar::DecodeVelocity(frame.raw, &vel)) {
                            n += std::snprintf(
                                line + n, sizeof line - n,
                                "|V|%d|%s|%s|%d|%d|%s|%s", vel.subtype,
                                vel.has_speed
                                    ? [&] { static char b[32];
                                            std::snprintf(b, sizeof b, "%.6f",
                                                          vel.speed);
                                            return b; }()
                                    : "-",
                                vel.has_angle
                                    ? [&] { static char b[32];
                                            std::snprintf(b, sizeof b, "%.6f",
                                                          vel.angle);
                                            return b; }()
                                    : "-",
                                vel.ground_speed ? 1 : 0,
                                vel.true_airspeed ? 1 : 0,
                                vel.has_vertical_rate
                                    ? std::to_string(vel.vertical_rate_fpm).c_str()
                                    : "-",
                                vel.has_diff
                                    ? std::to_string(vel.gnss_baro_diff_ft).c_str()
                                    : "-");
                        }
                    }
                }
                out.insert(out.end(), line, line + n);
                out.push_back('\n');
            }
            ++index;
        }

        if (!nl) break;
        p = nl + 1;
    }

    std::fwrite(out.data(), 1, out.size(), stdout);
    return 0;
}
