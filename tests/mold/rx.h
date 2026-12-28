// What has to come out of a frame: a MoldUDP64 receiver that never asks for anything a second time.
//
// Written from Nasdaq's specification (MoldUDP64, V 1.00) and the rules of docs/ITCH50.md.  The RTL, the C++ port and the Python model go through a packet block by block
// and count.  Here a packet is taken apart first, and then every message has a number: `next` is the lowest one that nobody has seen yet, and nothing below it is wanted.
// A packet FAR or more numbers above `next` is not believed.  It only shows a place, and the next one that begins there, or less than FAR behind it, and has a message proves it right.
#pragma once
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <optional>
#include <vector>

namespace mold {
constexpr size_t HEADERS = 62;                                               // Ethernet 14, IPv4 20, UDP 8, MoldUDP64 20
constexpr uint64_t FAR = 128;                                                // more messages than a packet of 1,514 bytes has
constexpr unsigned END = 0xFFFF, SHORTEST = 12;                              // count: end of session.  Length: a shorter block ends the packet, see docs/ITCH50.md

inline uint64_t big(const uint8_t* p, int n) { uint64_t v = 0; while (n--) v = v << 8 | *p++; return v; }

struct Block { size_t at; unsigned len; };                                   // where in the frame the message begins
struct Packet {
    bool ours = false;                                                       // IPv4 without options, UDP, port, session, and the headers are all there
    uint64_t number = 0;                                                     // of the first message
    unsigned count = 0;
    std::vector<Block> blocks;                                               // the complete ones, not more than `count`
    bool cut = false;                                                        // `count` says that there are more
};
inline Packet read(const uint8_t* f, size_t n, unsigned port, const uint8_t* session) {
    Packet p;
    p.ours = n >= HEADERS && big(f + 12, 2) == 0x0800 && f[14] == 0x45 && f[23] == 17 && big(f + 36, 2) == port && !std::memcmp(f + 42, session, 10);
    if (!p.ours) return p;
    p.number = big(f + 52, 8);
    p.count = unsigned(big(f + 60, 2));
    size_t left = n - HEADERS;
    while (p.count != END && p.blocks.size() < p.count) {
        const uint8_t* b = f + n - left;
        const unsigned len = left < 2 ? 0 : unsigned(big(b, 2));
        if (len < SHORTEST || len > left - 2) { p.cut = true; break; }
        p.blocks.push_back({n - left + 2, len});
        left -= 2 + len;
    }
    return p;
}

// What a packet is to a receiver, for the count of what the traffic has covered.  what: heartbeat, end of session, data.  where: its number is behind, as expected, ahead, behind with
// some messages that are new, so far ahead that it is not used, or that far but confirmed.  whole: yes, cut behind a complete message, cut before the first one
struct Kind { int what, where, whole; };

struct Receiver {
    uint64_t next = 1;                                                       // the first message of the day has number 1
    std::optional<uint64_t> shown;                                           // where a feed far ahead would go on, if the one packet that says so is right
    struct { uint32_t good, bad, heartbeats, ends, gaps, cut, fresh, again, far; } n{};
    static bool from_on(uint64_t place, uint64_t x) { return x >= place && x - place < FAR; }
    enum Where { BEHIND, EXPECTED, AHEAD, PARTLY, UNUSED, CONFIRMED };
    Where where(const Packet& p) const {
        const uint64_t size = p.blocks.size();
        if (p.number < next) return size > next - p.number ? PARTLY : BEHIND;
        if (from_on(next, p.number)) return p.number == next ? EXPECTED : AHEAD;
        return shown && size && from_on(*shown, p.number) ? CONFIRMED : UNUSED;
    }
    std::optional<Kind> kind(const Packet& p) const {                        // before take()
        if (!p.ours) return {};
        return Kind{p.count == 0 ? 0 : p.count == END ? 1 : 2, where(p), !p.cut ? 0 : p.blocks.empty() ? 2 : 1};
    }
    size_t take(const Packet& p) {                                           // how many messages at the front of the packet are not wanted.  The others are new
        if (!p.ours) { n.bad++; return 0; }
        const uint64_t size = p.blocks.size();
        n.good++;
        n.cut += p.cut;
        const Where w = where(p);
        if (w == UNUSED) { n.far++; shown = p.number + size; return size_t(size); }
        const size_t old = size_t(p.number < next ? std::min(next - p.number, size) : 0);
        n.heartbeats += p.count == 0;
        n.ends += p.count == END;
        n.gaps += p.number > next;
        n.again += uint32_t(old);
        n.fresh += uint32_t(size - old);
        if (p.number >= next) shown.reset();                                 // the feed is where it should be.  An old packet says nothing about that
        next = p.number >= next ? p.number + size : std::max(next, p.number + size);       // behind 2^64 - 1 comes 0
        return old;
    }
};
}  // namespace mold
