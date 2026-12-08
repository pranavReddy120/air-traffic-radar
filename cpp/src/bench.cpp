// bench.cpp -- how long does one message take, and what is the ugly tail?
//
//     ./build/bench ../data/sample.txt
//
// WHAT IS MEASURED, AND WHAT IS NOT
// ---------------------------------
// Decode only. Warm cache, no I/O, no allocation, no parsing of hex text --
// the frames are already bytes in a vector before the clock starts. That is a
// real claim and a narrow one, and stating it is the difference between a
// number someone can check and a number someone has to take on faith.
//
// It is deliberately the same work the Python does in scripts/bench_python.py,
// on the same frames, on the same machine, so the ratio between them means
// something even where the absolute figures do not transfer.
//
// PERCENTILES, AND WHY THEY ARE NOT PER-MESSAGE
// ----------------------------------------------
// Trading firms care about p99 and p999 rather than the mean, because the
// mean hides exactly the behaviour that hurts. The obvious way to get them is
// to time each message on its own.
//
// That does not work on this machine, and the first version of this file
// printed the evidence without noticing: every percentile came out as a
// multiple of 41.7 ns. steady_clock here ticks at 41.7 ns, which is most of
// the time a whole message takes, so single-message timings are not
// measurements of the decoder at all. They are a histogram of the clock.
//
// Fixing that needs either a cycle counter, which this VM does not hand out,
// or a longer thing to measure. So the percentiles below are over BATCHES,
// sized automatically so each one lasts at least a hundred clock ticks, and
// divided back down to per-message. That is a real distribution and it
// catches what matters at this scale -- cache misses, page faults, the
// scheduler taking the core away -- but it is a batch distribution and the
// header says so. A single pathological message hides inside its batch.
//
// The throughput figure comes from a separate bulk loop with no per-message
// timing in it at all, so it carries none of this.

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include <air_traffic_radar/cpr.hpp>
#include <air_traffic_radar/decode.hpp>

namespace {

using Clock = std::chrono::steady_clock;

constexpr double kRefLat = 51.0;
constexpr double kRefLon = 1.0;

struct RawFrame {
    std::uint8_t bytes[14];
    int length;
};

// A place to put results so the optimiser cannot delete the work. Reading a
// volatile forces the stores; without it, -O2 correctly notices that nothing
// observes the decoded fields and deletes the whole loop, and the benchmark
// reports an impossible number.
volatile std::uint64_t g_sink = 0;

std::vector<RawFrame> LoadFrames(const char* path) {
    std::vector<RawFrame> frames;
    std::FILE* f = std::fopen(path, "rb");
    if (!f) {
        std::fprintf(stderr, "cannot open %s\n", path);
        std::exit(1);
    }
    char line[128];
    while (std::fgets(line, sizeof line, f)) {
        char* comma = std::strchr(line, ',');
        if (!comma) continue;
        char* hex = comma + 1;
        int len = 0;
        while (hex[len] && hex[len] != '\n' && hex[len] != '\r') ++len;
        if (len != 28 && len != 14) continue;
        RawFrame rf;
        if (!air_traffic_radar::HexToBytes(hex, len, rf.bytes)) continue;
        rf.length = len / 2;
        frames.push_back(rf);
    }
    std::fclose(f);
    return frames;
}

// ---- the three workloads ------------------------------------------------

inline std::uint64_t ParityOnly(const RawFrame& f) {
    return air_traffic_radar::Syndrome(f.bytes, static_cast<std::size_t>(f.length));
}

inline std::uint64_t ParseOnly(const RawFrame& f) {
    air_traffic_radar::Frame frame{};
    if (!air_traffic_radar::ParseFrame(f.bytes, f.length, &frame)) return 0;
    // crc_ok has to be in the result, and this is not cosmetic.
    //
    // Without it the first version of this benchmark reported 2.8 ns for a
    // stage that includes a CRC that costs 21. The compiler was right:
    // ParseFrame is inlined, Syndrome is pure, nothing here observed its
    // answer, so the whole checksum was deleted.
    //
    // The volatile sink at the top of this file guards the RETURN VALUE. It
    // cannot guard work whose result never reaches the return value. That is
    // a general trap in microbenchmarks and it fails silently, in the
    // flattering direction.
    return static_cast<std::uint64_t>(frame.icao) + frame.df + frame.tc +
           frame.crc_ok;
}

// Everything: parity, framing, type dispatch, the payload, and a position fix
// for the messages that carry one.
inline std::uint64_t FullDecode(const RawFrame& f) {
    air_traffic_radar::Frame frame{};
    if (!air_traffic_radar::ParseFrame(f.bytes, f.length, &frame)) return 0;
    std::uint64_t acc = static_cast<std::uint64_t>(frame.icao) + frame.crc_ok;
    if (frame.df != 17 || !frame.crc_ok) return acc;

    const int tc = frame.tc;
    if (tc >= 1 && tc <= 4) {
        char call[9];
        air_traffic_radar::DecodeCallsign(frame.raw, call);
        for (int i = 0; call[i]; ++i) acc += static_cast<unsigned char>(call[i]);
    } else if ((tc >= 9 && tc <= 18) || (tc >= 20 && tc <= 22)) {
        air_traffic_radar::PositionMessage pos{};
        if (air_traffic_radar::DecodePosition(frame.raw, &pos)) {
            const auto fix = air_traffic_radar::cpr::DecodeLocal(
                pos.lat_cpr, pos.lon_cpr, pos.odd, kRefLat, kRefLon);
            acc += static_cast<std::uint64_t>(std::llround(fix.lat * 1e6));
            acc += static_cast<std::uint64_t>(pos.altitude_ft);
        }
    } else if (tc == 19) {
        air_traffic_radar::Velocity vel{};
        if (air_traffic_radar::DecodeVelocity(frame.raw, &vel)) {
            acc += static_cast<std::uint64_t>(std::llround(vel.speed * 1e3));
            acc += static_cast<std::uint64_t>(vel.vertical_rate_fpm);
        }
    }
    return acc;
}

// ---- measurement ---------------------------------------------------------

struct Result {
    double ns_per_frame;   // from the bulk loop, no per-frame timing
    double p50, p90, p99, p999, worst;
    std::size_t batch;
};

// The smallest interval this clock can actually resolve. Not the cost of
// reading it -- the granularity of what comes back. Found by reading it until
// the value changes and keeping the smallest step seen.
double ClockGranularity(int trials) {
    double smallest = 1e30;
    for (int i = 0; i < trials; ++i) {
        const auto start = Clock::now();
        Clock::time_point stop;
        do {
            stop = Clock::now();
        } while (stop == start);
        smallest = std::min(
            smallest,
            std::chrono::duration<double, std::nano>(stop - start).count());
    }
    return smallest;
}

template <typename Work>
Result Measure(const std::vector<RawFrame>& frames, Work work, int repeats,
               double granularity_ns) {
    // Bulk: one clock read for the whole sweep, repeated, best run wins.
    double best = 1e30;
    for (int r = 0; r < repeats; ++r) {
        const auto start = Clock::now();
        std::uint64_t acc = 0;
        for (const RawFrame& f : frames) acc += work(f);
        const auto stop = Clock::now();
        g_sink += acc;
        const double ns =
            std::chrono::duration<double, std::nano>(stop - start).count();
        best = std::min(best, ns / static_cast<double>(frames.size()));
    }

    // Batches big enough to last a hundred clock ticks, so the granularity
    // contributes about 1% rather than swamping the answer.
    std::size_t batch = static_cast<std::size_t>(100.0 * granularity_ns / best);
    if (batch < 1) batch = 1;
    if (batch > frames.size() / 64) batch = frames.size() / 64;

    std::vector<double> samples;
    samples.reserve(frames.size() / batch + 1);
    std::uint64_t acc = 0;
    for (std::size_t i = 0; i + batch <= frames.size(); i += batch) {
        const auto start = Clock::now();
        for (std::size_t j = i; j < i + batch; ++j) acc += work(frames[j]);
        const auto stop = Clock::now();
        samples.push_back(
            std::chrono::duration<double, std::nano>(stop - start).count() /
            static_cast<double>(batch));
    }
    g_sink += acc;
    std::sort(samples.begin(), samples.end());

    const auto at = [&](double q) {
        const std::size_t i = static_cast<std::size_t>(
            q * static_cast<double>(samples.size() - 1));
        return samples[i];
    };
    return {best, at(0.50), at(0.90), at(0.99), at(0.999), samples.back(), batch};
}

void Report(const char* name, const Result& r) {
    std::printf("  %-22s %9.1f %11.0f %8.1f %8.1f %8.1f %8.1f  %6zu\n",
                name, r.ns_per_frame, 1e9 / r.ns_per_frame,
                r.p50, r.p90, r.p99, r.p999, r.batch);
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: bench <sample.txt> [repeats]\n");
        return 1;
    }
    const int repeats = (argc >= 3) ? std::atoi(argv[2]) : 20;

    const std::vector<RawFrame> frames = LoadFrames(argv[1]);
    if (frames.empty()) {
        std::fprintf(stderr, "no frames in %s\n", argv[1]);
        return 1;
    }

    const double granularity = ClockGranularity(20000);

    // Warm the caches and the branch predictors before anything is recorded.
    std::uint64_t warm = 0;
    for (int r = 0; r < 3; ++r)
        for (const RawFrame& f : frames) warm += FullDecode(f);
    g_sink += warm;

    std::printf("\n");
    std::printf("======================================================================\n");
    std::printf("  air_traffic_radar -- C++ decode benchmark\n");
    std::printf("======================================================================\n");
    std::printf("\n");
    std::printf("  frames            %zu\n", frames.size());
    std::printf("  best of           %d sweeps\n", repeats);
    std::printf("  compiler          g++ " __VERSION__ "\n");
    std::printf("  measuring         decode only: warm cache, no I/O, no\n");
    std::printf("                    allocation, hex already turned into bytes\n");
    std::printf("  clock granularity %.1f ns -- the smallest interval this clock\n",
                granularity);
    std::printf("                    can resolve, which is why the percentiles\n");
    std::printf("                    below are over batches rather than messages\n");
    std::printf("\n");
    std::printf("  %-22s %9s %11s %8s %8s %8s %8s  %6s\n",
                "stage", "ns/frame", "frames/sec", "p50", "p90", "p99", "p999",
                "batch");
    std::printf("  %s\n",
                "----------------------------------------------------------------------------------");

    Report("parity check only", Measure(frames, ParityOnly, repeats, granularity));
    Report("parity + framing", Measure(frames, ParseOnly, repeats, granularity));
    const Result full = Measure(frames, FullDecode, repeats, granularity);
    Report("full decode", full);

    std::printf("\n");
    std::printf("  ns/frame is a bulk loop, best of %d, with no per-message\n",
                repeats);
    std::printf("  timing in it. The percentiles are per-message figures taken\n");
    std::printf("  from batches of the size in the last column, because a\n");
    std::printf("  single message is shorter than this clock can see. They\n");
    std::printf("  catch cache misses and scheduler interference; one\n");
    std::printf("  pathological message hides inside its batch.\n");
    std::printf("\n");
    std::printf("  sink %llu\n", static_cast<unsigned long long>(g_sink));
    std::printf("\n");
    return 0;
}
