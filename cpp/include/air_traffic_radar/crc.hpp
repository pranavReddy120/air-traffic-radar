// crc.hpp -- CRC-24 parity, with the table built by the compiler.
//
// The Python in air_traffic_radar/crc.py explains what a Mode S checksum is and why it
// works. This file does not repeat that. What it records instead is what
// changed on the way into C++, because that is the only part a reader of both
// files cannot work out for themselves.
//
// WHAT CHANGED
// ------------
// The table is constexpr, so it is computed during compilation and lands in
// read-only data next to the code. There is no startup cost, no initialisation
// order to worry about, and the values are visible to the optimiser -- which
// matters, because it can then fold the whole thing when a caller passes a
// compile-time constant, as the static asserts at the bottom do.
//
// Python builds the same table in a loop at import. That costs about 40
// microseconds once and nobody notices. On a microcontroller that is 1 KB of
// RAM you did not have to spend and a boot you did not have to wait for.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace air_traffic_radar {

// The generator polynomial, x^24 + x^23 + x^22 + ... , written as its
// coefficients. Same constant as GENERATOR in crc.py; if these two ever
// disagree, every number either implementation produces is wrong.
inline constexpr std::uint32_t kGenerator = 0xFFF409u;
inline constexpr std::uint32_t kMask24 = 0xFFFFFFu;

namespace detail {

constexpr std::array<std::uint32_t, 256> BuildTable() {
    std::array<std::uint32_t, 256> table{};
    for (int byte = 0; byte < 256; ++byte) {
        std::uint32_t crc = static_cast<std::uint32_t>(byte) << 16;
        for (int bit = 0; bit < 8; ++bit) {
            // Test the top bit of the 24-bit register, not of a 32-bit int.
            // 0x800000, never 0x80 and never 0x80000000.
            crc = (crc & 0x800000u) ? ((crc << 1) ^ kGenerator) : (crc << 1);
            crc &= kMask24;
        }
        table[static_cast<std::size_t>(byte)] = crc;
    }
    return table;
}

inline constexpr std::array<std::uint32_t, 256> kTable = BuildTable();

}  // namespace detail

// Run `length` bytes through the circuit.
//
// Marked constexpr so the static asserts below can run it at compile time,
// which turns "the table is right" from a unit test into a build failure.
constexpr std::uint32_t Crc24(const std::uint8_t* data, std::size_t length) {
    std::uint32_t crc = 0;
    for (std::size_t i = 0; i < length; ++i) {
        const std::uint8_t index =
            static_cast<std::uint8_t>((crc >> 16) ^ data[i]);
        crc = ((crc << 8) ^ detail::kTable[index]) & kMask24;
    }
    return crc;
}

// Over a whole message including its own parity bytes. Zero means clean.
constexpr std::uint32_t Syndrome(const std::uint8_t* frame, std::size_t length) {
    return Crc24(frame, length);
}

// ---------------------------------------------------------------------------
// Single-bit error correction
// ---------------------------------------------------------------------------
//
// A CRC is linear over GF(2), so the syndrome of a damaged message depends
// only on WHICH bits flipped. The 112 possible single-bit errors have 112
// fixed signatures.
//
// Python holds them in a dict. Here they are a sorted array searched by hand,
// and that is not stubbornness: 112 entries is two cache lines, a binary
// search over it is four or five compares with no pointer chasing and no
// hashing, and the whole thing is const so it can live in flash on the
// microcontroller rather than in the RAM there is none of.

struct ErrorSignature {
    std::uint32_t syndrome;
    int bit;
};

template <std::size_t Bytes>
constexpr std::array<ErrorSignature, Bytes * 8> BuildSignatures() {
    std::array<ErrorSignature, Bytes * 8> out{};
    for (std::size_t bit = 0; bit < Bytes * 8; ++bit) {
        std::uint8_t probe[Bytes] = {};
        probe[bit / 8] = static_cast<std::uint8_t>(0x80u >> (bit % 8));
        out[bit] = {Crc24(probe, Bytes), static_cast<int>(bit)};
    }
    // Insertion sort by syndrome. Constexpr and n is 112, so the algorithm
    // does not matter; what matters is that it happens at compile time and
    // costs nothing at runtime.
    for (std::size_t i = 1; i < out.size(); ++i) {
        ErrorSignature key = out[i];
        std::size_t j = i;
        while (j > 0 && out[j - 1].syndrome > key.syndrome) {
            out[j] = out[j - 1];
            --j;
        }
        out[j] = key;
    }
    return out;
}

inline constexpr auto kSignaturesLong = BuildSignatures<14>();
inline constexpr auto kSignaturesShort = BuildSignatures<7>();

// Which single bit would have to flip to make this message check out?
// Returns -1 when nothing is wrong or when more than one bit is.
inline int LocateError(const std::uint8_t* frame, std::size_t length) {
    const std::uint32_t s = Syndrome(frame, length);
    if (s == 0) return -1;

    const ErrorSignature* table;
    std::size_t n;
    if (length == 14) {
        table = kSignaturesLong.data();
        n = kSignaturesLong.size();
    } else if (length == 7) {
        table = kSignaturesShort.data();
        n = kSignaturesShort.size();
    } else {
        return -1;
    }

    std::size_t lo = 0, hi = n;
    while (lo < hi) {
        const std::size_t mid = (lo + hi) / 2;
        if (table[mid].syndrome < s) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return (lo < n && table[lo].syndrome == s) ? table[lo].bit : -1;
}

// ---------------------------------------------------------------------------
// Checked by the compiler, not by a test run.
// ---------------------------------------------------------------------------
namespace detail {

// The known-good Virgin Atlantic message from crc.py.
inline constexpr std::uint8_t kKnownGood[14] = {
    0x8d, 0x40, 0x08, 0xf9, 0x58, 0x55, 0xa1, 0xfc,
    0xe9, 0xb5, 0x73, 0xf4, 0x45, 0x70};

static_assert(Crc24(kKnownGood, 14) == 0,
              "the table or the loop is wrong -- check kGenerator and the "
              "0x800000 test in BuildTable");

// Every signature distinct. Sorted, so it is enough that no neighbours match.
constexpr bool SignaturesAreDistinct() {
    for (std::size_t i = 1; i < kSignaturesLong.size(); ++i) {
        if (kSignaturesLong[i].syndrome == kSignaturesLong[i - 1].syndrome) {
            return false;
        }
    }
    return true;
}
static_assert(SignaturesAreDistinct(),
              "two bit positions share an error signature, so a repair would "
              "be a coin flip between them");

}  // namespace detail
}  // namespace air_traffic_radar
