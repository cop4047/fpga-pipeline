// Which messages mdp_itch_frame uses, whatever sequence numbers the packets carry: finding 8 of docs/AUDIT.md.
//
//   states    every small state (expected number, candidate, candidate valid) times every small packet, one packet each, against the rule written a second
//             time below.  The state is put into the registers directly, and the registers that the packet before leaves behind get random values.  Only
//             differences of numbers count in the design, so small numbers show every order the three can be in; the window is small as well (FAR_W = 2)
//   random    long sequences of packets, back to back or with pauses, with numbers from all 64 bits, close to the edges of the two windows on purpose.  Every
//             message carries its own number, so "no message is used twice, and none out of order" is checked without the rule
//
//   make itch-seq-states                         both, for FAR_W = 2 and for the 7 of the design
//   seq_states states | random SEED PACKETS
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <random>
#include <vector>

#include "Vmdp_itch_frame.h"
#include "Vmdp_itch_frame___024root.h"
#include "verilated.h"

using u64 = uint64_t;
constexpr u64 WINDOW = 1ull << FAR_WIDTH;
#define R(x) (d.rootp->mdp_itch_frame__DOT__##x)

// ------------------------------------------------------------------ the rule, a second time
struct State { u64 e = 1, c = 0; bool v = false; };             // next number not used yet; the same for a feed far ahead that one packet has shown; is there one?
struct Packet { u64 s = 0; unsigned count = 0, whole = 0; int fate = 0; std::vector<unsigned> len; bool runt = false; };   // fate 1: damaged, 2: for somebody else
struct Seen {
    std::vector<u64> used;
    unsigned good = 0, bad = 0, hb = 0, eos = 0, gap = 0, far = 0, trunc = 0, msg = 0, dup = 0;
    bool operator==(const Seen&) const = default;
};

Seen rule(State& q, const Packet& p) {
    Seen o;
    if (p.fate) { o.bad = p.fate == 2; return o; }
    o.good = 1;
    const bool empty = p.count == 0 || p.count == 0xFFFF;
    o.trunc = !empty && p.whole < p.count;
    const bool behind = p.s < q.e, near = !behind && p.s - q.e < WINDOW, shown = q.v && p.s >= q.c && p.s - q.c < WINDOW && p.whole;
    if (!behind && !near && !shown) { o.far = 1; q.c = p.s + p.whole; q.v = true; return o; }
    if (!behind) { o.gap = p.s != q.e; q.e = p.s; q.v = false; }
    o.hb = p.count == 0; o.eos = p.count == 0xFFFF;
    for (unsigned i = 0; i < p.whole; i++) {
        if (behind && p.s + i < q.e) o.dup++;
        else { o.used.push_back(p.s + i); q.e = p.s + i + 1; }
    }
    o.msg = o.used.size();
    return o;
}

// ------------------------------------------------------------------ the design
Vmdp_itch_frame* top;
u64 cycles;

struct Bench {
    Vmdp_itch_frame& d = *top;
    Seen got;                                                    // since the last clear
    std::vector<u64> open;                                       // messages of the packet that has not been judged yet

    void clock() {                                               // what the outputs show in this cycle, then the edge
        d.clk = 0; d.eval();
        if (d.m_valid) {
            const auto& w = d.m_data;                            // byte 0 at the top; bytes 1 to 8 of a message are its own number
            open.push_back((u64)(w[9] & 0xFFFFFF) << 40 | (u64)w[8] << 8 | w[7] >> 24);
        }
        if (d.m_commit) got.used.insert(got.used.end(), open.begin(), open.end());
        if (d.m_commit || d.m_abort) open.clear();
        got.good += d.ev_good; got.bad += d.ev_bad; got.hb += d.ev_hb; got.eos += d.ev_eos; got.gap += d.ev_gap; got.far += d.ev_far;
        got.trunc += d.ev_trunc; got.msg += d.ev_msg; got.dup += d.ev_dup;
        d.clk = 1; d.eval();
        cycles++;
    }
    void idle(int n) { d.s_tvalid = 0; for (int i = 0; i < n; i++) clock(); }
    void reset() {
        d.rst = 1; d.cfg_dport = 26477; std::memcpy(&d.cfg_session, "1000EPIPDM", 10);     // the session is a number: first letter at the top
        d.s_tdata = d.s_tkeep = d.s_tlast = d.s_tuser = 0; d.ts_now = 0;
        idle(3);
        d.rst = 0;
        idle(1);
        got = {}; open.clear();
    }
    template <class Pause>
    void send(const Packet& p, Pause pause) {
        static std::vector<uint8_t> f;
        f.assign(62, 0);
        f[12] = 8; f[14] = 0x45; f[23] = 17; f[36] = 26477 >> 8; f[37] = 26477 & 255;
        std::memcpy(&f[42], "MDPIPE0001", 10);
        if (p.fate == 2) f[51] ^= 1;
        for (int i = 0; i < 8; i++) f[52 + i] = p.s >> (56 - 8 * i);
        f[60] = p.count >> 8; f[61] = p.count;
        for (unsigned k = 0; k < p.len.size(); k++) {            // complete blocks, and at most one more: too short a block, or one whose last byte is missing
            const bool cut = k == p.whole;
            const unsigned n = p.len[k];
            f.push_back(n >> 8); f.push_back(n);
            const size_t at = f.size();
            f.resize(at + n - (cut && !p.runt), 'S');
            for (unsigned i = 0; i < 8 && i + 1 < n; i++) f[at + 1 + i] = (p.s + k) >> (56 - 8 * i);
        }
        for (size_t i = 0; i < f.size(); i += 8) {
            pause();
            uint8_t b[8] = {};
            const size_t n = std::min<size_t>(8, f.size() - i);
            std::memcpy(b, &f[i], n);
            std::memcpy(&d.s_tdata, b, 8);
            d.s_tkeep = (1u << n) - 1; d.s_tvalid = 1; d.s_tlast = i + 8 >= f.size(); d.s_tuser = d.s_tlast && p.fate == 1;
            clock();
        }
        d.s_tvalid = 0;
    }
};

void show(const char* who, const Seen& o) {
    std::printf("  %-6s good=%u bad=%u heartbeat=%u end=%u gap=%u far=%u cut=%u messages=%u duplicates=%u used:", who, o.good, o.bad, o.hb, o.eos, o.gap, o.far, o.trunc, o.msg, o.dup);
    for (u64 x : o.used) std::printf(" %llu", (unsigned long long)x);
    std::puts("");
}

[[noreturn]] void fail(const char* what, const State& q, const Packet& p, const Seen& got, const Seen& want) {
    std::printf("FAIL %s: expected number %llu, candidate %llu (%s), packet %llu count %u, %u complete, %s\n", what, (unsigned long long)q.e, (unsigned long long)q.c,
                q.v ? "valid" : "none", (unsigned long long)p.s, p.count, p.whole, p.fate == 0 ? "good" : p.fate == 1 ? "damaged" : "foreign");
    show("design", got);
    show("rule", want);
    std::exit(1);
}

// ------------------------------------------------------------------ every small state, every small packet
int states() {
    constexpr u64 N = 6 * WINDOW < 24 ? 24 : 6 * WINDOW;
    std::mt19937_64 rng(1);
    Bench b;
    Vmdp_itch_frame& d = *top;
    b.reset();
    if (R(exp_q) != 1 || R(cand_vld_q)) { std::puts("FAIL state after reset"); return 1; }
    std::vector<Packet> shapes;
    const unsigned most = WINDOW + 1;                            // also packets longer than the window, which the design never sees: the rule covers them
    shapes.push_back({0, 0, 0, 0, {}, false});
    shapes.push_back({0, 0xFFFF, 0, 0, {}, false});
    for (unsigned n = 1; n <= most; n++) shapes.push_back({0, n, n, 0, std::vector<unsigned>(n), false});
    for (unsigned n = 0; n < most; n++) {                        // n complete ones, then one that is cut off, or shorter than 12 bytes, or the end of the packet
        shapes.push_back({0, n + 1, n, 0, std::vector<unsigned>(n + 1), false});
        shapes.push_back({0, n + 2, n, 0, std::vector<unsigned>(n + 1), true});
        shapes.push_back({0, n + 1, n, 0, std::vector<unsigned>(n), false});
    }
    u64 steps = 0;
    for (u64 e = 0; e < N; e++)
        for (u64 c = 0; c < N; c++)
            for (int v = 0; v < 2; v++)
                for (u64 s = 0; s < N; s++)
                    for (Packet p : shapes)
                        for (int fate = 0; fate < 3; fate++, steps++) {
                            p.s = s; p.fate = fate;
                            for (unsigned k = 0; k < p.len.size(); k++) p.len[k] = k == p.whole && p.runt ? rng() % 12 : 12 + rng() % (k ? 8 : 5);
                            const State before{e, c, bool(v)};
                            State q = before;
                            const Seen want = rule(q, p);
                            R(exp_q) = e; R(cand_q) = c; R(cand_vld_q) = v;
                            const u64 x = rng();                 // left behind by the packet before: may not matter
                            R(old_q) = x & 1; R(gap_q) = x >> 1 & 1; R(far_q) = x >> 2 & 1; R(conf_q) = x >> 3 & 1; R(many_q) = x >> 4 & 1;
                            R(low_q) = x >> 8 & 0x1FFFF; R(skip_q) = x >> 32 & 0x1FFFF;
                            b.got = {};
                            b.send(p, [] {});
                            b.idle(4);
                            if (!(b.got == want)) fail("states", before, p, b.got, want);
                            if (R(exp_q) != q.e || R(cand_vld_q) != q.v || (q.v && R(cand_q) != q.c)) {
                                std::printf("afterwards expected %llu, candidate %llu (%d)\n", (unsigned long long)R(exp_q), (unsigned long long)R(cand_q), R(cand_vld_q));
                                fail("state behind the packet", before, p, b.got, want);
                            }
                            if (!fate && s + p.whole < N && q.e < e) fail("the expected number went back", before, p, b.got, want);
                        }
    std::printf("window of %llu messages: %llu states x %llu packets = %llu, all as the rule says; %.1f million cycles\n", (unsigned long long)WINDOW, (unsigned long long)(2 * N * N),
                (unsigned long long)(steps / (2 * N * N)), (unsigned long long)steps, cycles / 1e6);
    return 0;
}

// ------------------------------------------------------------------ long sequences, all 64 bits
int random_run(u64 seed, u64 packets) {
    std::mt19937_64 rng(seed);
    Bench b;
    const auto pick = [&](u64 n) { return rng() % n; };
    u64 n_used = 0, n_far = 0, n_conf = 0, n_gap = 0, n_dup = 0, n_edge = 0, days = 0;
    for (u64 sent = 0; sent < packets; days++) {
        b.reset();
        State q;
        u64 last = 0;                                            // the largest number used so far, 0: none
        const bool wrap = pick(8) == 0;                          // a day that starts close to 2^64, where the numbers start again: only the rule can be checked there
        const int pauses = pick(3);
        std::deque<Packet> old;
        Seen want;
        std::vector<Packet> group;                               // compared together, so that packets really are back to back
        State at_start = q;
        for (int i = 0, n = 200 + pick(400); i < n; i++, sent++) {
            Packet p;
            // ---- the number: relative to one of the two that count, at or close to an edge, one bit off, or anything
            const u64 from = pick(3) == 0 && q.v ? q.c : q.e;
            switch (pick(12)) {
                case 0: p.s = from + WINDOW + pick(5) - 2; break;
                case 1: p.s = from - pick(4); break;
                case 2: p.s = from + pick(WINDOW); break;
                case 3: p.s = from ^ 1ull << pick(64); break;
                case 4: p.s = from + (1ull << pick(64)); break;
                case 5: p.s = pick(16) ? from + pick(1000) : rng(); break;
                case 6: p.s = from - pick(300); break;
                default: p.s = from;
            }
            if (wrap && i == 0) p.s = -(u64)pick(400);
            if (!wrap && p.s >> 63 && pick(4)) p.s >>= pick(64);   // or the very first large number would be the end of the day
            // ---- what is in it
            const int shape = pick(16);
            const unsigned most = shape == 15 ? 102 : 5;
            p.count = p.whole = 1 + pick(most);
            if (shape < 2) { p.count = shape ? 0 : 0xFFFF; p.whole = 0; }
            for (unsigned k = 0; k < p.whole; k++) p.len.push_back(12 + (most > 5 ? 0 : pick(pick(4) ? 5 : 30)));
            if (shape == 2) { p.whole = pick(p.whole + 1); p.len.resize(p.whole); p.count = p.whole + 1; if (pick(2)) { p.runt = pick(2); p.len.push_back(p.runt ? pick(12) : 12 + pick(8)); } }
            p.fate = pick(10) == 0 ? 1 + pick(2) : 0;
            if (!old.empty() && pick(10) == 0) p = old[pick(old.size())];                  // the very same packet again
            old.push_back(p);
            if (old.size() > 8) old.pop_front();
            // ---- the rule, and what holds without it
            const State before = q;
            const Seen o = rule(q, p);
            if (!p.fate) {
                const u64 ahead = p.s - before.e;
                n_edge += ahead == WINDOW - 1 || ahead == WINDOW;
                n_conf += p.s >= before.e && ahead >= WINDOW && !o.far;
            }
            want.used.insert(want.used.end(), o.used.begin(), o.used.end());
            want.good += o.good; want.bad += o.bad; want.hb += o.hb; want.eos += o.eos; want.gap += o.gap; want.far += o.far;
            want.trunc += o.trunc; want.msg += o.msg; want.dup += o.dup;
            group.push_back(p);
            b.send(p, [&] { while (pauses == 2 && pick(8) == 0) b.idle(1); });
            if (pauses && pick(3) == 0) b.idle(pick(6));
            if (pick(16) == 0 || i + 1 == n) {                   // look: the counters are complete four cycles after a packet
                b.idle(4);
                if (!(b.got == want)) {
                    State t = at_start;
                    std::printf("seed %llu, one of these %zu packets\n", (unsigned long long)seed, group.size());
                    for (const Packet& g : group) {
                        std::printf("  expected %llu candidate %llu(%d): packet %llu count %u, %u complete, fate %d\n", (unsigned long long)t.e, (unsigned long long)t.c, t.v,
                                    (unsigned long long)g.s, g.count, g.whole, g.fate);
                        rule(t, g);
                    }
                    fail("random", at_start, group[0], b.got, want);
                }
                for (u64 x : b.got.used) {
                    if (!wrap && q.e > last && last && x <= last) { std::printf("FAIL seed %llu: message %llu is used after message %llu\n", (unsigned long long)seed, (unsigned long long)x, (unsigned long long)last); return 1; }
                    last = x;
                }
                n_used += want.msg; n_far += want.far; n_gap += want.gap; n_dup += want.dup;
                b.got = {}; want = {}; group.clear(); at_start = q;
            }
            if (!wrap && q.e >> 63) { i = n - 2 > i ? n - 2 : i; }   // close to the end of the numbers: next day
        }
    }
    std::printf("window of %llu messages, seed %llu: %llu packets in %llu days, %llu messages used, %llu duplicates, %llu gaps, %llu packets far ahead not used, %llu confirmed, "
                "%llu at the edge; %.1f million cycles\n", (unsigned long long)WINDOW, (unsigned long long)seed, (unsigned long long)packets, (unsigned long long)days,
                (unsigned long long)n_used, (unsigned long long)n_dup, (unsigned long long)n_gap, (unsigned long long)n_far, (unsigned long long)n_conf, (unsigned long long)n_edge, cycles / 1e6);
    if (n_conf < packets / 100 || n_edge < packets / 100 || n_far < packets / 100) { std::puts("FAIL: the interesting cases are missing"); return 1; }
    return 0;
}

int main(int argc, char** argv) {
    VerilatedContext ctx;
    top = new Vmdp_itch_frame{&ctx};
    const int rc = argc == 2 && !std::strcmp(argv[1], "states") ? states()
                 : argc == 4 && !std::strcmp(argv[1], "random") ? random_run(std::strtoull(argv[2], nullptr, 10), std::strtoull(argv[3], nullptr, 10)) : 2;
    if (rc == 2) std::puts("seq_states states | random SEED PACKETS");
    top->final();
    delete top;
    return rc;
}
