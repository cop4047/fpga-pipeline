// MoldUDP64 packets of every shape through rtl/mdp_itch_frame.sv (Verilator, assertions compiled in) and baseline/cpu_itch50.cpp, against the receiver in rx.h.
//
//   packets single PART PARTS          every packet of a small grammar: up to three blocks, every length and every place to cut the frame, count too low, right and too
//                                      high, heartbeat and end of session, numbers behind, right and ahead.  A probe follows that shows what number comes next
//   packets pairs PART PARTS           every pair out of the larger alphabet, each packet damaged or not, 0 to 2 idle cycles between them
//   packets triples PART PARTS         every three out of the smaller alphabet, each packet damaged or not, no idle cycle
//   packets first PART PARTS           the same alphabet, every pair right behind a reset
//   packets resets PART PARTS          a reset of one cycle in every cycle of a packet of the larger alphabet and up to four behind it; then the rest of that packet, or another one
//   packets numbers                    sequence numbers around every power of two at which a narrower register, a limit or a carry would go wrong
//   packets noise SEED FRAMES [FILE]   random bodies up to 1,514 bytes (some 9,000), idle cycles anywhere.  FILE: the packets for the Python model, see run.py
//
// Compared for every packet: each message (length, first 40 bytes, time stamp, and that it comes one cycle after its last byte), the verdict and its cycle, the eight events.
// The C++ port only shows its counters here.  Exit code 0: no difference.  1: a difference, printed with the packets before it.
#include <array>
#include <cstdarg>
#include <deque>
#include <memory>

#include "Vmdp_itch_frame.h"
#include "verilated.h"

#define main cpu_itch50_main                 // the port itself, not a copy of it
#include "../../baseline/cpu_itch50.cpp"
#undef main
#include "rx.h"

namespace {
using Bytes = std::vector<uint8_t>;
constexpr unsigned PORT_NO = 26400;
constexpr uint8_t SESSION[11] = "MDPIPE0001";
constexpr size_t SLACK = 64;                                                 // behind a frame, as in the port's own loader

struct Nothing { void on_tob(unsigned, bool, uint32_t, bool, uint32_t) {} void on_drop(unsigned) {} void on_reject(unsigned, unsigned) {} void on_order(const uint8_t*) {} };

struct Rng {                                                                 // xorshift: fast, and good enough to fill bytes
    uint64_t s;
    explicit Rng(uint64_t seed) : s(seed * 0x9E3779B97F4A7C15ull + 1) {}
    uint64_t operator()() { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }
    uint64_t n(uint64_t m) { return (*this)() % m; }
    bool p(int percent) { return n(100) < uint64_t(percent); }
};
void put(uint8_t* p, uint64_t v, int n) { for (int i = n - 1; i >= 0; i--, v >>= 8) p[i] = uint8_t(v); }

struct Bench {
    struct Seen { long at; unsigned len; uint64_t stamp; std::array<uint8_t, 40> b; };
    struct Want { long at; bool good; Bytes frame; std::vector<mold::Block> fresh; std::vector<long> beat; };    // beat: cycle in which each beat was on s_*
    struct Past { Bytes frame; bool bad; std::string next; };

    VerilatedContext ctx;
    Vmdp_itch_frame d{&ctx};
    Rng r;
    long now = 0;
    mold::Receiver rx;
    std::unique_ptr<Pipeline<Nothing>> port;
    Nothing sink;
    std::vector<Seen> open;                                                  // messages of the frame that is not judged yet
    std::deque<Want> want;
    std::array<uint32_t, 9> ev{};
    std::deque<Past> past;
    uint64_t packets = 0, sequences = 0;
    uint64_t cover[3][6][3] = {}, foreign = 0, damaged = 0;                  // see mold::Kind
    std::ofstream file;                                                      // for the Python model: length and bytes of every intact frame; at every reset and at the
    uint32_t crc = ~0u;                                                      // end a length of 0, the counters since the last one, and a checksum of the messages handed on

    explicit Bench(uint64_t seed) : r(seed) {
        ctx.randReset(2);
        ctx.randSeed(int(seed % 1000000 + 1));
        d.cfg_dport = PORT_NO;
        d.cfg_session[0] = IData(mold::big(SESSION + 6, 4));
        d.cfg_session[1] = IData(mold::big(SESSION + 2, 4));
        d.cfg_session[2] = IData(mold::big(SESSION, 2));
        reset();
    }
    [[noreturn]] void fail(const char* fmt, ...) {
        va_list a;
        va_start(a, fmt);
        std::printf("FAIL cycle %ld: ", now);
        std::vprintf(fmt, a);
        std::printf("\n");
        va_end(a);
        for (const Past& p : past) {
            std::printf("  %s, %zu bytes, next expected %s:", p.bad ? "damaged" : "intact", p.frame.size(), p.next.c_str());
            if (p.frame.size() >= mold::HEADERS) std::printf(" number %llu count %u body", (unsigned long long)mold::big(&p.frame[52], 8), unsigned(mold::big(&p.frame[60], 2)));
            for (size_t i = std::min(p.frame.size(), mold::HEADERS); i < p.frame.size() && i < 190; i++) std::printf(" %02x", p.frame[i]);
            std::printf("\n");
        }
        std::fflush(stdout);
        std::_Exit(1);
    }

    void cycle() {                                                           // inputs are set; outputs are read just before the rising edge
        d.ts_now = uint64_t(now) * 3 & 0xFFFFFFFFFFull;
        d.clk = 0;
        d.eval();
        if (!d.rst) look();
        d.clk = 1;
        d.eval();
        now++;
    }
    void look() {
        if (d.m_valid) {
            Seen s{now, d.m_len, d.m_ts, {}};
            for (size_t i = 0; i < 40; i++) s.b[i] = uint8_t(d.m_data[9 - i / 4] >> (24 - 8 * (i % 4)));
            open.push_back(s);
        }
        const std::array<uint32_t, 9> e{d.ev_good, d.ev_bad, d.ev_hb, d.ev_eos, d.ev_gap, d.ev_trunc, d.ev_msg, d.ev_dup, d.ev_far};
        for (size_t i = 0; i < 9; i++) ev[i] += e[i];
        if (!d.m_commit && !d.m_abort) {
            if (!want.empty() && want.front().at <= now) fail("no verdict on a frame");
            return;
        }
        if (d.m_commit && d.m_abort) fail("a frame both intact and damaged");
        if (want.empty() || want.front().at != now) fail("a verdict that belongs to no frame");
        const Want& w = want.front();
        if (w.good != bool(d.m_commit)) fail("wrong verdict");
        if (w.good) {
            if (open.size() != w.fresh.size()) fail("%zu messages handed on, expected %zu", open.size(), w.fresh.size());
            for (size_t i = 0; i < open.size(); i++) {
                const Seen& s = open[i];
                const mold::Block& b = w.fresh[i];
                const long last = w.beat[(b.at + b.len - 1) / 8];
                if (s.len != b.len || std::memcmp(s.b.data(), &w.frame[b.at], std::min<size_t>(b.len, 40))) fail("message %zu of the packet is wrong", i);
                if (s.at != last + 1) fail("message %zu comes %ld cycles after its last byte", i, s.at - last);
                if (s.stamp != (uint64_t(last) * 3 & 0xFFFFFFFFFFull)) fail("message %zu has the wrong time stamp", i);
            }
        }
        open.clear();
        want.pop_front();
    }
    void idle(long k) {
        for (; k > 0; k--) {                                                 // nobody may look at these
            const uint64_t x = r();
            d.s_tvalid = 0; d.s_tdata = x; d.s_tkeep = CData(x >> 9); d.s_tlast = x >> 20 & 1; d.s_tuser = x >> 21 & 1;
            cycle();
        }
    }
    void reset() { d.rst = 1; idle(2); forget(); }
    void forget() {
        d.rst = 0;
        if (file.is_open()) record_end();
        rx = {};
        port = std::make_unique<Pipeline<Nothing>>(cfg());
        ev = {};
        open.clear();
        want.clear();
        past.clear();
    }
    static Cfg cfg() { Cfg c; c.md_dport = PORT_NO; std::copy(SESSION, SESSION + 10, c.session); return c; }

    void send(const Bytes& f, bool bad, long before = 0, int holes = 0, bool null_beat = false) {    // holes: idle cycles inside, in percent.  null_beat: a last beat without a byte
        idle(before);
        const mold::Packet p = mold::read(f.data(), f.size(), PORT_NO, SESSION);
        past.push_back({f, bad, std::to_string(rx.next) + (rx.shown ? " or " + std::to_string(*rx.shown) : "")});
        if (past.size() > 4) past.pop_front();
        Want w{0, !bad, f, {}, {}};
        if (bad) damaged++;
        else {
            if (const auto k = rx.kind(p)) cover[k->what][k->where][k->whole]++; else foreign++;
            const size_t old = rx.take(p);
            w.fresh.assign(p.blocks.begin() + long(old), p.blocks.end());
            Bytes x(f);
            x.resize(f.size() + SLACK);
            port->frame(x.data(), f.size(), sink);
            if (file.is_open()) record(f, w.fresh);
        }
        const size_t beats = (f.size() + 7) / 8 + (null_beat && f.size() % 8 == 0);
        for (size_t i = 0; i < beats; i++) {
            while (holes && r.p(holes)) idle(1);
            w.beat.push_back(now);
            const bool last = i + 1 == beats;
            if (last) { w.at = now + 1; want.push_back(w); }
            beat(f, i, last, bad);
        }
        packets++;
    }
    void beat(const Bytes& f, size_t i, bool last, bool bad) {
        const size_t at = i * 8, k = std::min<size_t>(8, f.size() - at);
        uint64_t x = r();
        if (k) std::memcpy(&x, &f[at], k);
        d.s_tvalid = 1; d.s_tdata = x; d.s_tkeep = CData((1u << k) - 1); d.s_tlast = last; d.s_tuser = last ? bad : r() & 1;
        cycle();
        d.s_tvalid = 0;
    }
    // the events of everything so far, once they are all out: the slowest comes three cycles after the last beat
    void settle() { check(); sequences++; }
    void check() {
        idle(4);
        if (!want.empty() || !open.empty()) fail("messages or a verdict are missing");
        const auto& n = rx.n;
        const std::array<uint32_t, 9> e{n.good, n.bad, n.heartbeats, n.ends, n.gaps, n.cut, n.fresh, n.again, n.far};
        const Counters& k = port->k;
        const std::array<uint32_t, 9> c{k.frm_good, k.frm_bad, k.heartbeats, k.eos, k.gaps, k.trunc, k.msgs, k.dups, k.far};
        static const char* name[9] = {"good frames", "bad frames", "heartbeats", "ends of session", "gaps", "cut packets", "new messages", "repeated messages", "packets far ahead"};
        for (size_t i = 0; i < 9; i++) {
            if (ev[i] != e[i]) fail("RTL: %u %s, expected %u", ev[i], name[i], e[i]);
            if (c[i] != e[i]) fail("C++: %u %s, expected %u", c[i], name[i], e[i]);
        }
    }
    void word(uint32_t x) { file.write(reinterpret_cast<const char*>(&x), 4); }
    void record(const Bytes& f, const std::vector<mold::Block>& fresh) {
        word(uint32_t(f.size()));
        file.write(reinterpret_cast<const char*>(f.data()), long(f.size()));
        for (const mold::Block& b : fresh)                                   // the usual CRC-32, over the blocks with their lengths
            for (size_t i = b.at - 2; i < b.at + b.len; i++) { crc ^= f[i]; for (int k = 0; k < 8; k++) crc = crc >> 1 ^ (crc & 1 ? 0xEDB88320u : 0); }
    }
    void record_end() {
        const auto& n = rx.n;
        for (const uint32_t x : {0u, n.good, n.bad, n.fresh, n.gaps, n.again, n.heartbeats, n.ends, n.cut, n.far, ~crc}) word(x);
        crc = ~0u;
    }

    // -------------------------------------------------------------------------------------------- packets
    // Junk everywhere, half of it bytes that also look like lengths; then what the design looks at.  lens: what the blocks say; size: bytes behind the headers, however many the blocks want
    Bytes packet(uint64_t number, unsigned count, std::initializer_list<int> lens, size_t size) { return packet(number, count, lens.begin(), lens.size(), size); }
    Bytes packet(uint64_t number, unsigned count, const int* lens, size_t n, size_t size) {
        Bytes f(mold::HEADERS + size + 2);
        for (size_t i = 0; i < f.size(); i++) { const uint64_t x = r(); f[i] = x & 256 ? uint8_t(x) : uint8_t("\0\0\0\14\15\23\44\1"[x >> 9 & 7]); }
        put(&f[12], 0x080045, 3);
        f[23] = 17;
        put(&f[36], PORT_NO, 2);
        std::copy(SESSION, SESSION + 10, &f[42]);
        put(&f[52], number, 8);
        put(&f[60], count, 2);
        size_t at = 0;
        for (size_t i = 0; i < n && at < size; at += 2 + size_t(lens[i++])) put(&f[mold::HEADERS + at], uint64_t(lens[i]), 2);
        f.resize(mold::HEADERS + size);
        return f;
    }
    uint64_t next() const { return rx.next; }
    uint64_t shown() const { return rx.shown.value_or(rx.next); }
    // Two messages, of which one should be old and one new: any other idea of the next number shows
    void probe() {
        send(packet(next() - 1, 2, {12, 12}, 28), false);
        settle();
    }
    void begin(uint64_t number) {                                            // two packets that agree, however large the number is
        reset();
        send(packet(number - 2, 1, {12}, 14), false);
        send(packet(number - 1, 1, {12}, 14), false);
        check();
        if (rx.next != number) fail("the bench: the next number is %llu, not %llu", (unsigned long long)rx.next, (unsigned long long)number);
    }
};

int single(int part, int parts) {
    Bench b(uint64_t(part + 1));
    b.begin(1ull << 40);
    long nr = 0;
    auto all = [&](std::initializer_list<int> lens, size_t from, size_t to) {        // the frame ends anywhere from `from` to `to` bytes behind the headers
        const unsigned n = unsigned(lens.size());
        for (size_t size = from; size <= to; size++)
            for (const unsigned count : {n - 1, n, n + 1, 0u, 0xFFFFu, 0xFFFEu})
                for (const int64_t rel : {-4, -3, -2, -1, 0, 1, 127, 1000}) {
                    if (count + 1 == 0 || nr++ % parts != part) continue;    // n = 0: there is no count of -1
                    b.send(b.packet(b.next() + uint64_t(rel), count, lens, size), false, 0, 0, size % 2 == 0);
                    b.probe();
                }
    };
    all({}, 0, 20);
    for (int x = 0; x <= 48; x++) all({x}, 0, size_t(x) + 11);
    for (const int x : {63, 64, 65, 100, 255, 256, 257, 300}) all({x}, size_t(x) - 8, size_t(x) + 11);
    for (const int x : {511, 512, 1450, 1500, 4096, 32767, 32768, 65535}) all({x}, 60, 75);          // far longer than what is there
    for (int x = 12; x < 28; x++) for (int y = 0; y <= 40; y++) all({x, y}, size_t(x) + 1, size_t(x + y) + 8);
    for (int x = 12; x < 20; x++) for (int y = 12; y < 20; y++) for (const int z : {0, 1, 11, 12, 13, 19, 36}) all({x, y, z}, size_t(x + y) + 3, size_t(x + y + z) + 8);
    std::printf("single %llu packets, %ld cycles", (unsigned long long)b.sequences, b.now);
    return 0;
}

// A letter of the alphabets: made for the number that is expected when its turn comes
// spoil: 1 port, 2 session; or -1: only `size` bytes of the frame are there.  far: the number counts from the place that a packet far ahead has shown
struct Letter { int64_t rel; unsigned count; std::vector<int> lens; size_t size; int spoil; bool far = false; };
std::vector<Letter> alphabet(bool large) {
    std::vector<Letter> a;
    for (const size_t cut : {1, 8, 9, 56, 61}) a.push_back({0, 0, {}, cut, -1, false});     // less than the headers
    for (const int spoil : {1, 2}) a.push_back({0, 1, {12}, 14, spoil, false});
    struct Shape { unsigned count; std::vector<int> lens; size_t size; };
    std::vector<Shape> shapes{{0, {}, 0}, {0xFFFF, {}, 0}, {1, {12}, 14}, {2, {12}, 14}, {1, {12}, 13}, {1, {5}, 7}, {2, {12, 12}, 28}, {2, {12, 5}, 21}, {3, {12, 13, 19}, 50}};
    std::vector<int64_t> rels{-131072, -2, -1, 0, 1, 128}, shown{0};
    if (large) {
        for (const Shape& s : std::vector<Shape>{{0, {12}, 14}, {0xFFFF, {12}, 14}, {1, {}, 0}, {1, {}, 1}, {1, {12}, 2}, {1, {13}, 15}, {1, {17}, 19}, {1, {18}, 20}, {1, {19}, 21}, {1, {40}, 42}, {1, {41}, 50},
             {1, {12, 12}, 28}, {2, {12, 40}, 56}, {2, {17, 12}, 33}, {2, {12, 12}, 27}, {3, {12, 12}, 29}, {2, {0, 12}, 16}, {4, {12, 12, 12, 12}, 56}, {5, {36, 19, 31, 23, 35}, 154}, {3, {12, 12, 65535}, 60}}) shapes.push_back(s);
        for (const int64_t rel : {-200000, -131073, -131071, -65536, -5, -4, -3, 2, 127, 70000}) rels.push_back(rel);
        for (const int64_t rel : {-1, 127, 128}) shown.push_back(rel);
    }
    for (const Shape& s : shapes) for (const int64_t rel : rels) a.push_back({rel, s.count, s.lens, s.size, 0, false});
    for (const Shape& s : shapes) for (const int64_t rel : shown) a.push_back({rel, s.count, s.lens, s.size, 0, true});
    return a;
}
Bytes write(Bench& b, const Letter& l) {
    Bytes f = b.packet((l.far ? b.shown() : b.next()) + uint64_t(l.rel), l.count, l.lens.data(), l.lens.size(), l.spoil < 0 ? 0 : l.size);
    if (l.spoil < 0) f.resize(l.size);
    if (l.spoil == 1) f[37] ^= 1;
    if (l.spoil == 2) f[51] ^= 1;
    return f;
}
int sequences(const std::string& what, int part, int parts) {
    const std::vector<Letter> a = alphabet(what == "pairs");
    const size_t n = what == "triples" ? 3 : 2, gaps = what == "triples" ? 1 : 3;
    size_t all = gaps << n;
    for (size_t i = 0; i < n; i++) all *= a.size();
    Bench b(uint64_t(part + 1) * 7);
    b.begin(1ull << 40);
    for (size_t i = size_t(part); i < all; i += size_t(parts)) {
        size_t x = i;
        const size_t bad = x % (1u << n), before = (x >>= n) % gaps;
        x /= gaps;
        if (what == "first") b.reset();
        for (size_t k = 0; k < n; k++, x /= a.size()) b.send(write(b, a[x % a.size()]), bad >> k & 1, k ? long(before) : 0);
        b.probe();
    }
    std::printf("%s %llu of %zu letters, %ld cycles", what.c_str(), (unsigned long long)b.sequences, a.size(), b.now);
    return 0;
}

int resets(int part, int parts) {
    const std::vector<Letter> a = alphabet(true), then{{0, 0, {}, 0, 0, false}, {0, 1, {12}, 14, 0, false}, {0, 2, {12, 19}, 35, 0, false}};
    Bench b(uint64_t(part + 1) * 13);
    long nr = 0, done = 0;
    for (const Letter& l : a)
        for (size_t at = 0; at < ((l.spoil < 0 ? 0 : mold::HEADERS) + l.size + 7) / 8 + 5; at++)
            for (size_t what = 0; what <= then.size(); what++)
                for (const bool bad : {false, true}) {
                    if (nr++ % parts != part) continue;
                    b.begin(1ull << 40);                                     // a number that is higher than all later ones
                    const Bytes f = write(b, l);
                    const size_t beats = (f.size() + 7) / 8, rest = std::min(f.size(), 8 * (at + 1));
                    if (at < beats) {
                        for (size_t i = 0; i < at; i++) b.beat(f, i, false, bad);
                        b.d.rst = 1;
                        b.beat(f, at, at + 1 == beats, bad);
                    } else {
                        b.send(f, bad, 0);
                        b.idle(long(at - beats));
                        b.d.rst = 1;
                        b.idle(1);
                    }
                    b.forget();
                    if (what) b.send(write(b, then[what - 1]), false);
                    else if (rest < f.size()) b.send(Bytes(f.begin() + long(rest), f.end()), bad);
                    b.probe();
                    b.probe();
                    done++;
                }
    std::printf("resets %ld of %zu letters, %ld cycles", done, a.size(), b.now);
    return 0;
}

int numbers() {
    Bench b(3);
    std::vector<uint64_t> at{1000};
    for (const int bit : {4, 8, 15, 16, 17, 18, 24, 31, 32, 33, 40, 47, 48, 49, 62, 63}) for (int64_t i = -3; i <= 3; i++) at.push_back((1ull << bit) + uint64_t(i));
    for (const uint64_t x : {1ull << 17, (1ull << 17) + 1, (1ull << 17) + 5, 1ull << 32}) at.push_back(~x);          // up to the last ones; what happens behind 2^64 - 1 is not asked for
    for (const uint64_t e : at)
        for (const uint64_t s : at)
            for (const int n : {-1, 0, 1, 3}) {                                                                      // -1: end of session
                b.begin(e);
                b.send(b.packet(s, n < 0 ? mold::END : unsigned(n), {12, 13, 14}, 45), false);
                b.probe();
                b.send(b.packet(s + 1, 2, {12, 13}, 29), false);     // once more close to that number: now a packet far ahead is confirmed
                b.probe();
            }
    for (const uint64_t s : at) {                                    // a reset between the two that would agree
        b.begin(1);
        b.send(b.packet(s, 3, {12, 13, 14}, 45), false);
        b.probe();
        b.reset();
        b.send(b.packet(s + 3, 2, {12, 13}, 29), false);
        b.probe();
    }
    for (const uint64_t s : at)                                      // two numbers that are far ahead: is all of their distance looked at?
        for (const uint64_t t : at) {
            b.begin(1);
            b.send(b.packet(s, 3, {12, 13, 14}, 45), false);
            b.send(b.packet(t, 2, {12, 13}, 29), false);
            b.probe();
        }
    std::printf("numbers %llu, %zu different ones, %ld cycles", (unsigned long long)b.sequences, at.size(), b.now);
    return 0;
}

int noise(uint64_t seed, long frames, const std::string& path) {
    Bench b(seed * 31 + 11);
    if (!path.empty()) b.file.open(path, std::ios::binary);
    Rng& r = b.r;
    long held = 0;
    for (long i = 0; i < frames; i++) {
        if (r.n(500) == 0) b.reset();
        const size_t room = r.p(40) ? r.n(60) : r.p(80) ? r.n(300) : r.n(200) ? r.n(1453) : r.n(8939);
        std::vector<int> lens;
        size_t want = 0;
        const int style = int(r.n(4));                                       // shortest blocks, those of real messages, anything, one thing wrong
        while (want < room) {
            const int len = style == 0 ? 12 + int(r.n(3)) : r.p(70) ? "\44\50\37\27\23\43\14\31"[r.n(8)] : 12 + int(r.n(80));
            if (want + 2 + size_t(len) > room && r.p(70)) break;
            lens.push_back(len);
            want += 2 + size_t(len);
        }
        unsigned count = unsigned(lens.size());
        if (style == 3 && !lens.empty()) {
            int& x = lens[r.n(lens.size())];
            switch (r.n(4)) {
            case 0: x = int(r.n(12)); break;                                 // too short
            case 1: x += int(r.n(5)) - 2; break;                             // off by one or two: what follows is read from the wrong place
            case 2: x = int(r.n(65536)); break;
            default: count = r.p(50) ? count + 1 + unsigned(r.n(3)) : r.p(50) ? count - 1 : unsigned(r.n(65536));
            }
        }
        const size_t size = r.p(80) ? want : r.p(50) ? r.n(want + 1) : want + r.n(20);
        if (r.p(4)) count = r.p(70) ? 0 : mold::END;
        const uint64_t e = b.rx.shown && r.p(50) ? *b.rx.shown : b.rx.next;
        const uint64_t number = r.p(70) ? e : r.p(60) ? e - std::min<uint64_t>(e, 1 + r.n(r.p(70) ? 8 : 200)) : r.p(20) ? e - std::min<uint64_t>(e, r() >> (4 + r.n(59))) : r.p(30) ? e + 124 + r.n(8) : e + 1 + r.n(r.p(70) ? 5 : 1ull << (5 + r.n(30)));
        Bytes f = b.packet(number, count, lens.data(), lens.size(), size);
        if (r.n(60) == 0) f[r.p(50) ? 12 + r.n(3) : r.p(50) ? 23 : r.p(50) ? 36 + r.n(2) : 42 + r.n(10)] ^= uint8_t(1u << r.n(8));
        if (r.n(100) == 0) f.resize(1 + r.n(f.size()));
        const int holes = r.p(70) ? 0 : int(r.n(60));
        const long before = r.p(70) ? 0 : long(r.n(6));
        if (r.p(20)) {                                                       // damaged in front of the good one: the same with wrong bits, or cut
            Bytes x(f);
            for (size_t k = r.n(5); k > 0; k--) x[r.n(x.size())] ^= uint8_t(1u << r.n(8));
            if (r.p(30)) x.resize(1 + r.n(x.size()));
            b.send(x, true, before, holes);
        }
        b.send(f, false, before, holes, r.p(20));
        held++;
        if (r.p(5) || i + 1 == frames) b.settle();
    }
    if (!path.empty()) b.record_end();
    std::printf("noise %ld packets, %ld cycles", held, b.now);
    for (int w = 0; w < 3; w++) for (int k = 0; k < 6; k++) for (int c = 0; c < 3; c++) std::printf(" %d%d%d=%llu", w, k, c, (unsigned long long)b.cover[w][k][c]);
    std::printf(" foreign=%llu damaged=%llu", (unsigned long long)b.foreign, (unsigned long long)b.damaged);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::vector<std::string> a(argv + 1, argv + argc);
    int rc = 2;
    if (a.size() == 3 && a[0] == "single") rc = single(std::stoi(a[1]), std::stoi(a[2]));
    else if (a.size() == 3 && (a[0] == "pairs" || a[0] == "triples" || a[0] == "first")) rc = sequences(a[0], std::stoi(a[1]), std::stoi(a[2]));
    else if (a.size() == 3 && a[0] == "resets") rc = resets(std::stoi(a[1]), std::stoi(a[2]));
    else if (a.size() == 1 && a[0] == "numbers") rc = numbers();
    else if (a.size() >= 3 && a[0] == "noise") rc = noise(std::stoull(a[1]), std::stol(a[2]), a.size() > 3 ? a[3] : "");
    if (rc == 2) std::fprintf(stderr, "packets single|pairs|triples|first|resets PART PARTS | numbers | noise SEED FRAMES [FILE]\n");
    else std::printf(": no difference\n");
    return rc;
}
