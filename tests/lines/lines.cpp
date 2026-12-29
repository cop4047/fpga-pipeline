// Two receive lines against the promise in rtl/mdp_itch_top.sv: "The first intact copy of every message is used, and what one line loses the other one brings."
//
// The reference knows nothing of the design's rules for sequence numbers.  It is a set: every message that came intact on at least one line has to reach the book, once and in order.
// Every message is an Add, or every third one a Replace, on which the book makes the arbiter wait for a cycle.  Its order reference is its own number, so what the book is handed (book_word) says which one it is.  Clocks: 6.400 ns, line A 6.399, line B 6.401.
//
//   lines outage <messages per packet> <packets that A loses in a row> <packets that B loses right behind them>
//   lines silence <heartbeats>        both lines lose the last packet, then only heartbeats come
//   lines random <seed> <packets> [1]  1: one heartbeat on each line at the very end, as a real feed sends after a second of silence.  Both lines lose packets in bursts, some arrive damaged, with heartbeats in between and one line up to 200 cycles behind
//   lines number <k> <gap> <heartbeat>    line B is perfect; one packet of line A, intact, says a number that is k too high.  gap: cycles between two packets.  heartbeat 1: the wrong packet has no message
//   lines liar <seed> <packets> <free>    line B is perfect; line A loses packets in bursts, some arrive damaged, and one in 25 says a wrong number (too high, too low, heartbeats too).  free 0: the packet
//       behind a wrong one always arrives, and no wrong number points into what line A has just lost, or exactly to where it once began to lose something.  1: all that can happen,
//       and from line A alone nobody can tell such a number from a right one
//   lines clock <beat> <back>         line B is perfect; line A's clock stops while beat number <beat> of a packet is on s_axis, so that this one and the rest never arrive (0: the last beat of the packet in front); back: network cycles until it runs again, with the start of a new packet, 0: never
//   lines endless <beats>             line B is perfect; line A sends one packet that does not end for so long, full of messages that line B does not have; at its end the MAC finds it damaged
//   lines fast <ps>                   line B is perfect; line A's clock has this period
//   lines reset <packets> <0|1> <first>   packets on both lines, the first message has number <first>; then a reset, in which line A's clock stands still (1) or runs (0), and nothing is sent any more
//   lines misled <k> <pause>          a trade: line A says one number k too high, then a pause of so many cycles, then BOTH lines delete the best offer.  Everything arrives intact on both lines
//   lines trade <0|1>                 the packet that only A has deletes the best offer.  1: A has been out for 130 messages before
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <random>
#include <set>
#include <string>
#include <vector>

#include "Vmdp_itch_top.h"
#include "Vmdp_itch_top___024root.h"
#include "verilated.h"

namespace {
using Bytes = std::vector<uint8_t>;
using u64 = uint64_t;
constexpr char SESSION[] = "SESSION001";
constexpr unsigned PORT = 26400, HOLD = 600;                                  // cfg_ab_hold: three times the largest distance between the lines
constexpr uint32_t BASE = 1'000'000, TICK = 100;

void put(Bytes& b, u64 v, int n) { while (n--) b.push_back(uint8_t(v >> 8 * n)); }
void text(Bytes& b, const char* s, size_t n) { for (size_t i = 0; i < n; i++) b.push_back(uint8_t(s[i])); }
Bytes head(char type) { Bytes b; b.push_back(uint8_t(type)); put(b, 1, 2); put(b, 0, 2); put(b, 0, 6); return b; }       // type, locate, tracking, time
Bytes add(u64 ref, char side, uint32_t shares, const char* stock, uint32_t px) {
    Bytes b = head('A'); put(b, ref, 8); b.push_back(uint8_t(side)); put(b, shares, 4); text(b, stock, 8); put(b, px, 4); return b;
}
Bytes gone(u64 ref) { Bytes b = head('D'); put(b, ref, 8); return b; }
Bytes replace(u64 ref) { Bytes b = head('U'); put(b, ref, 8); put(b, ref | 1ull << 40, 8); put(b, 100, 4); put(b, BASE, 4); return b; }
Bytes frame(u64 number, const std::vector<Bytes>& msgs) {                      // no message: a heartbeat
    Bytes body;
    for (const Bytes& m : msgs) { put(body, m.size(), 2); body.insert(body.end(), m.begin(), m.end()); }
    Bytes f(12, 0x01);
    put(f, 0x0800, 2);
    f.push_back(0x45); f.push_back(0); put(f, 20 + 8 + 20 + body.size(), 2); put(f, 0, 4); f.push_back(64); f.push_back(17); put(f, 0, 2); put(f, 0x0A000001, 4); put(f, 0xE9360C6F, 4);
    put(f, 1, 2); put(f, PORT, 2); put(f, 8 + 20 + body.size(), 2); put(f, 0, 2);
    text(f, SESSION, 10); put(f, number, 8); put(f, msgs.size(), 2);
    f.insert(f.end(), body.begin(), body.end());
    return f;
}

enum Fate { OK, LOST, DAMAGED };
constexpr u64 NEVER = ~0ull;
struct Item { u64 at; const Bytes* f; Fate fate; };                            // start: cycle of the line's clock, or later if the line is busy

struct Bench {
    VerilatedContext ctx;
    Vmdp_itch_top d{&ctx};
    std::deque<Item> q[2];
    size_t pos[2] = {0, 0};
    u64 cyc[2] = {0, 0}, ps = 0, edge[3] = {6400, 6399 + 700, 6401 + 3100}, clks = 0;
    u64 period[3] = {6400, LINES == 1 ? 6400 : 6399, 6401};                    // one line: its clock is the network clock
    std::vector<u64> used;                                                     // reference of every message handed over
    std::vector<Bytes> raw;                                                    // its length and its first 36 bytes
    std::vector<uint32_t> orders;                                              // price of each order sent
    Bytes out;

    void line(int s) {                                                         // behind a rising edge of the line's clock
        bool v = false, l = false, bad = false;
        u64 data = 0; unsigned keep = 0;
        while (!q[s].empty() && pos[s] == 0 && q[s].front().fate == LOST) q[s].pop_front();
        if (!q[s].empty() && (pos[s] || cyc[s] >= q[s].front().at)) {
            const Bytes& f = *q[s].front().f;
            const size_t n = std::min<size_t>(8, f.size() - pos[s]);
            std::memcpy(&data, &f[pos[s]], n);
            keep = (1u << n) - 1; v = true; pos[s] += n; l = pos[s] == f.size();
            bad = l && q[s].front().fate == DAMAGED;
            if (l) { q[s].pop_front(); pos[s] = 0; if (!q[s].empty()) q[s].front().at = std::max(q[s].front().at, cyc[s] + 4); }
        }
        cyc[s]++;
        if (s == 0) { d.s_tdata = data; d.s_tkeep = keep; d.s_tvalid = v; d.s_tlast = l; d.s_tuser = bad; }
        else        { d.sb_tdata = data; d.sb_tkeep = keep; d.sb_tvalid = v; d.sb_tlast = l; d.sb_tuser = bad; }
    }
    void step() {                                                              // to the next rising edge of any clock
        int k = 0;
        for (int i = 1; i < 3; i++) if (edge[i] < edge[k]) k = i;
        ps = edge[k];
        edge[k] += period[k];
        d.eval();
        if (k == 0 && !d.rst) {
            const auto* r = d.rootp;
            if (r->mdp_itch_top__DOT__book_in_valid && r->mdp_itch_top__DOT__book_in_ready) {
                const auto& w = r->mdp_itch_top__DOT__book_word;               // bits 287:0 are bytes 0 to 35, the reference is bytes 11 to 18: bits 199:136
                auto bits = [&](int lo) { return uint32_t(w[lo / 32] >> lo % 32 | (lo % 32 ? w[lo / 32 + 1] << (32 - lo % 32) : 0)); };
                used.push_back(u64(bits(168)) << 32 | bits(136));
                Bytes m(38);                                                   // length, then bytes 0 to 35
                for (int i = 0; i < 38; i++) m[size_t(i)] = uint8_t(bits(296 - 8 * i));
                raw.push_back(m);
            }
            if (d.m_tvalid) {
                for (int i = 0; i < 8; i++) if (d.m_tkeep >> i & 1) out.push_back(uint8_t(d.m_tdata >> 8 * i));
                if (d.m_tlast) { uint32_t p = 0; for (int i = 0; i < 4; i++) p = p << 8 | out[42 + 1 + 14 + 1 + 4 + 8 + i]; orders.push_back(p); out.clear(); }   // OUCH: type, token, side, shares, stock, price
            }
        }
        (k == 0 ? d.clk : k == 1 ? d.clk_a : d.clk_b) = 1; d.eval();
        if (k) line(k - 1); else clks++;
        (k == 0 ? d.clk : k == 1 ? d.clk_a : d.clk_b) = 0; d.eval();
    }
    void run(u64 n) { for (const u64 end = clks + n; clks < end;) step(); }
    void stop_a() { edge[1] = NEVER; }
    void start_a() { edge[1] = ps + 1700; }
    void finish() { while (!q[0].empty() || !q[1].empty()) step(); run(3 * HOLD + 1000); }
    explicit Bench(bool sig = false) {
        d.m_tready = 1; d.cfg_md_dport = PORT; d.cfg_en = 1; d.cfg_qty = 100; d.cfg_trading = 0xFF; d.cfg_max_qty = 1000; d.cfg_max_exp = 1'000'000;
        d.cfg_sig_en = sig; d.cfg_sig_edge = 8; d.cfg_ab_hold = HOLD; d.cfg_ptp_inc = 0x666666666ull;
        for (int i = 0; i < 8; i++) {
            d.cfg_base_px[i] = BASE; d.cfg_buy_px[i] = BASE + 24 * TICK; d.cfg_col_lo[i] = 0; d.cfg_col_hi[i] = ~0u;
            const u64 name = 0x5858585858585830ull + unsigned(i);                 // XXXXXXX0 ...
            const u64 w = i ? name : 0x4141504C20202020ull;                       // "AAPL    "
            d.cfg_watch[2 * i] = uint32_t(w); d.cfg_watch[2 * i + 1] = uint32_t(w >> 32);
        }
        u64 lo = 0; uint32_t hi = 0;
        for (int i = 0; i < 2; i++) hi = hi << 8 | uint8_t(SESSION[i]);
        for (int i = 2; i < 10; i++) lo = lo << 8 | uint8_t(SESSION[i]);
        d.cfg_session[0] = uint32_t(lo); d.cfg_session[1] = uint32_t(lo >> 32); d.cfg_session[2] = hi;
        d.rst = 0; d.eval(); d.rst = 1; run(16); d.rst = 0;
        while (!d.o_ready) step();
        run(100);
        cyc[0] = cyc[1] = 0;
    }
};

struct Feed {                                                                  // packets with their numbers
    std::deque<Bytes> frames;
    std::vector<std::vector<u64>> has;                                         // the messages of each
    std::map<u64, Bytes> text;                                                 // the messages themselves
    u64 next = 1;
    const Bytes* data(unsigned n) {
        std::vector<Bytes> m; std::vector<u64> h;
        for (unsigned i = 0; i < n; i++) { m.push_back(next % 3 ? add(next, 'S', 100, "OTHER   ", BASE) : replace(next)); text[next] = m.back(); h.push_back(next++); }
        frames.push_back(frame(h[0], m)); has.push_back(h);
        return &frames.back();
    }
    const Bytes* heartbeat() { frames.push_back(frame(next, {})); has.push_back({}); return &frames.back(); }
    const Bytes* own(const std::vector<Bytes>& m) { frames.push_back(frame(next, m)); next += m.size(); has.push_back({}); return &frames.back(); }
};
u64 length(const Bytes* f) { return (f->size() + 7) / 8 + 4; }                 // 4 cycles between two packets: preamble, checksum and gap are 24 bytes, so the wire has 3

struct Verdict { size_t due, missing, wrong; u64 first; };
Verdict judge(const Bench& b, const std::set<u64>& due) {
    std::set<u64> got; Verdict v{due.size(), 0, 0, 0}; u64 last = 0;
    for (u64 n : b.used) { v.wrong += n <= last || !due.count(n); last = n; got.insert(n); }
    for (u64 n : due) if (!got.count(n)) { if (!v.missing++) v.first = n; }
    return v;
}

int outage(unsigned size, unsigned out_a, unsigned out_b) {
    Bench b; Feed feed; std::set<u64> due; u64 t = 0;
    const unsigned total = 3 + out_a + out_b + 5;
    for (unsigned i = 0; i < total; i++) {
        const Bytes* f = feed.data(size);
        const bool a_ok = i < 3 || i >= 3 + out_a, b_ok = i < 3 + out_a || i >= 3 + out_a + out_b;
        b.q[0].push_back({t, f, a_ok ? OK : LOST}); b.q[1].push_back({t + 100, f, b_ok ? OK : LOST});
        if (a_ok || b_ok) due.insert(feed.has.back().begin(), feed.has.back().end());
        t += length(f) + 40;
    }
    b.finish();
    const Verdict v = judge(b, due);
    std::printf("RESULT outage size=%u a=%u b=%u messages_a_lost=%u due=%zu missing=%zu wrong=%zu first=%llu cnt_ab_lost=%llu cnt_far=%u cnt_ovf=%u\n", size, out_a, out_b, size * out_a, v.due, v.missing, v.wrong,
                (unsigned long long)v.first, (unsigned long long)b.d.cnt_ab_lost, b.d.cnt_far, b.d.cnt_ovf);
    return 0;
}

int silence(unsigned beats) {
    Bench b; Feed feed; u64 t = 0;
    for (int i = 0; i < 4; i++) {
        const Bytes* f = feed.data(5);
        b.q[0].push_back({t, f, i < 3 ? OK : LOST}); b.q[1].push_back({t + 100, f, i < 3 ? OK : LOST});
        t += length(f) + 40;
    }
    for (unsigned i = 0; i < beats; i++) { const Bytes* f = feed.heartbeat(); t += 20000; b.q[0].push_back({t, f, OK}); b.q[1].push_back({t + 100, f, OK}); }
    b.finish();
    b.run(70000);                                                              // longer than the longest wait that cfg_ab_hold can ask for
    std::printf("RESULT silence lines=%d heartbeats=%u used=%zu cnt_hb=%u cnt_gap=%u cnt_ab_lost=%llu miss_a=%u miss_b=%u\n", LINES, beats, b.used.size(), b.d.cnt_hb, b.d.cnt_gap,
                (unsigned long long)b.d.cnt_ab_lost, b.d.cnt_ab_miss_a, b.d.cnt_ab_miss_b);
    const Bytes* f = feed.data(1);                                             // control: the next message brings it to light
    b.q[0].push_back({0, f, OK}); b.q[1].push_back({b.cyc[1] + 100, f, OK});
    b.finish();
    std::printf("RESULT silence_then_message lines=%d used=%zu cnt_gap=%u cnt_ab_lost=%llu\n", LINES, b.used.size(), b.d.cnt_gap, (unsigned long long)b.d.cnt_ab_lost);
    return 0;
}

int random_lines(u64 seed, unsigned packets, bool closing) {
    std::mt19937_64 rng(seed);
    auto below = [&](u64 n) { return rng() % n; };
    Bench b; Feed feed; std::set<u64> due; u64 t = 0;
    const int late = int(below(2)); const u64 lag = below(201);
    unsigned left[2] = {0, 0}, bursts = 0, longest = 0;
    for (unsigned i = 0; i < packets; i++) {
        const bool hb = below(12) == 0;
        const Bytes* f = hb ? feed.heartbeat() : feed.data(1 + unsigned(below(below(4) ? 4 : 30)));
        for (int s = 0; s < 2; s++) if (!left[s] && below(40) == 0) { left[s] = 1 + unsigned(below(below(3) ? 4 : 60)); bursts++; longest = std::max(longest, left[s]); }
        Fate fate[2];
        for (int s = 0; s < 2; s++) { fate[s] = left[s] ? LOST : below(60) == 0 ? DAMAGED : OK; left[s] -= left[s] != 0; }
        for (int s = 0; s < 2; s++) b.q[s].push_back({t + (s == late ? lag : 0), f, fate[s]});
        if (fate[0] == OK || fate[1] == OK) due.insert(feed.has.back().begin(), feed.has.back().end());
        t += length(f) + 30 + below(60);
    }
    if (closing) {                                                             // it decides about a last packet that came behind a hole: nothing else can
        const Bytes* f = feed.heartbeat();
        b.q[0].push_back({t, f, OK}); b.q[1].push_back({t + 100, f, OK});
    }
    b.finish();
    const Verdict v = judge(b, due);
    std::printf("RESULT random seed=%llu packets=%u late=%c lag=%llu bursts=%u longest=%u sent=%llu due=%zu missing=%zu wrong=%zu first=%llu cnt_far=%u cnt_ovf=%u cut=%u\n", (unsigned long long)seed, packets, "AB"[late],
                (unsigned long long)lag, bursts, longest, (unsigned long long)feed.next - 1, v.due, v.missing, v.wrong, (unsigned long long)v.first, b.d.cnt_far, b.d.cnt_ovf, b.d.cnt_ab_cut_a + b.d.cnt_ab_cut_b);
    return 0;
}

// ---- a broken line A next to a perfect line B.  Due is what B brings: everything, once and in order.  Messages carry their true number as reference, so one that is used under a wrong number is "wrong"
void report(const char* what, Bench& b, const Feed& feed, const std::set<u64>& due, const std::string& args) {
    const Verdict v = judge(b, due);
    size_t altered = 0;                                                        // the right number, but not what line B said
    for (size_t i = 0; i < b.used.size(); i++) {
        const auto it = feed.text.find(b.used[i]);
        if (it == feed.text.end()) continue;                                   // counted as wrong
        Bytes m; put(m, it->second.size(), 2); m.insert(m.end(), it->second.begin(), it->second.end());
        altered += !std::equal(m.begin(), m.begin() + std::min<long>(38, long(m.size())), b.raw[i].begin());
    }
    std::printf("RESULT %s %s due=%zu missing=%zu wrong=%zu altered=%zu first=%llu cnt_gap=%u cnt_ab_lost=%llu cnt_far=%u cnt_ovf=%u cut_a=%u cut_b=%u use_a=%u use_b=%u miss_a=%u miss_b=%u\n", what, args.c_str(), v.due, v.missing, v.wrong, altered, (unsigned long long)v.first,
                b.d.cnt_gap, (unsigned long long)b.d.cnt_ab_lost, b.d.cnt_far, b.d.cnt_ovf, b.d.cnt_ab_cut_a, b.d.cnt_ab_cut_b, b.d.cnt_ab_use_a, b.d.cnt_ab_use_b, b.d.cnt_ab_miss_a, b.d.cnt_ab_miss_b);
}
std::string kv(const char* k, u64 v) { return std::string(k) + "=" + std::to_string(v); }

int wrong_number(u64 k, unsigned gap, bool empty) {                            // 40 packets of 5 messages; the sixth one of line A is the wrong one
    Bench b; Feed feed; std::set<u64> due; u64 t = 0;
    Bytes bad;
    for (int i = 0; i < 40; i++) {
        const Bytes* f = feed.data(5);
        const Bytes* a = f;
        if (i == 5 && k) {
            bad = *f;
            if (empty) bad = frame(feed.has.back()[0] + k, {});
            else for (int j = 0; j < 8; j++) bad[52 + size_t(j)] = uint8_t((feed.has.back()[0] + k) >> 8 * (7 - j));
            a = &bad;
        }
        b.q[0].push_back({t, a, OK}); b.q[1].push_back({t + 100, f, OK});
        due.insert(feed.has.back().begin(), feed.has.back().end());
        t += length(f) + gap;
    }
    b.finish();
    report("number", b, feed, due, kv("k", k) + " " + kv("gap", gap) + " " + kv("heartbeat", empty));
    return 0;
}

int liar(u64 seed, unsigned packets, bool free) {
    std::mt19937_64 rng(seed ^ 0x11A5);
    auto below = [&](u64 n) { return rng() % n; };
    Bench b; Feed feed; std::set<u64> due; std::deque<Bytes> bad; u64 t = 0;
    const int late = int(below(2)); const u64 lag = below(201);
    unsigned left = 0, lies = 0; bool lied = false;
    u64 at = 1; std::set<u64> holes;                                           // end of what line A has shown; the places where it stood when something went missing
    for (unsigned i = 0; i < packets; i++) {
        const u64 n = feed.next;
        const Bytes* f = below(12) == 0 ? feed.heartbeat() : feed.data(1 + unsigned(below(below(4) ? 4 : 30)));
        due.insert(feed.has.back().begin(), feed.has.back().end());
        if (!left && below(40) == 0) left = 1 + unsigned(below(below(3) ? 4 : 60));
        Fate fate = left ? LOST : below(60) == 0 ? DAMAGED : OK;
        left -= left != 0;
        if (lied && !free) fate = OK;
        const Bytes* a = f;
        if (!lied && fate == OK && below(25) == 0) {
            const u64 k = below(3) == 0 ? 0 - (1 + below(40)) : below(4) ? 1 + below(below(2) ? 8 : 127) : 1ull << below(64);
            holes.insert(n);
            const bool in_hole = at < n && n + k >= at && n + k < n;
            if (n + k != 0 && (free || (!in_hole && !holes.count(n + k)))) {                                                  // number 0 does not exist
                bad.push_back(*f);
                for (int j = 0; j < 8; j++) bad.back()[52 + size_t(j)] = uint8_t((n + k) >> 8 * (7 - j));
                a = &bad.back(); lies++; lied = true;
            }
        } else if (fate == OK && !feed.has.back().empty()) lied = false;       // a true number with a message behind it: from here on the line is honest again
        if (fate != OK) holes.insert(at); else if (!lied) at = feed.next;
        b.q[0].push_back({t + (late ? 0 : lag), a, fate}); b.q[1].push_back({t + (late ? lag : 0), f, OK});
        t += length(f) + (below(50) ? 30 + below(60) : 700 + below(600));      // now and then a pause that is longer than cfg_ab_hold
    }
    b.finish();
    report("liar", b, feed, due, kv("seed", seed) + " " + kv("free", free) + " " + kv("lies", lies) + " " + kv("wrong_a", b.d.cnt_ab_wrong_a) + " " + kv("wrong_b", b.d.cnt_ab_wrong_b));
    return 0;
}

int broken_clock(unsigned beat, unsigned back) {                               // 60 packets of 5 messages; line A dies in the sixth one
    Bench b; Feed feed; std::set<u64> due; std::deque<Item> later; u64 t = 0;
    for (int i = 0; i < 60; i++) {
        const Bytes* f = feed.data(5);
        if (i < 6) b.q[0].push_back({t, f, OK});
        else later.push_back({0, f, OK});
        b.q[1].push_back({t + 100, f, OK});
        due.insert(feed.has.back().begin(), feed.has.back().end());
        t += length(f) + 40;
    }
    while (!(b.q[0].size() == 1 && b.pos[0] == 8 * beat)) {
        if (b.q[0].empty()) { std::fprintf(stderr, "the packet has fewer beats\n"); return 2; }
        b.step();
    }
    b.stop_a(); b.q[0].clear(); b.pos[0] = 0;
    if (back) {                                                                // line A goes on where line B is then: at the start of its next packet
        b.run(back);
        const size_t left = b.q[1].size() - (b.pos[1] != 0);
        while (later.size() > left) later.pop_front();
        b.q[0] = later;
        b.start_a();
        b.d.s_tvalid = 0;
    }
    b.finish();
    report("clock", b, feed, due, kv("beat", beat) + " " + kv("back", back));
    return 0;
}

int endless(unsigned beats) {
    Bench b; Feed feed; std::set<u64> due; u64 t = 0;
    Bytes big;
    for (int i = 0; i < 40; i++) {
        const Bytes* f = feed.data(5);
        if (i < 5) b.q[0].push_back({t, f, OK});
        if (i == 5) { std::vector<Bytes> m;
            for (u64 r = 0; m.size() * 38 < size_t(8) * beats; r++) m.push_back(add((1ull << 30) + r, 'S', 100, "OTHER   ", BASE));
            big = frame(feed.has.back()[0], m); b.q[0].push_back({t, &big, DAMAGED}); }
        b.q[1].push_back({t + 100, f, OK});
        due.insert(feed.has.back().begin(), feed.has.back().end());
        t += length(f) + 40;
    }
    b.finish();
    report("endless", b, feed, due, kv("beats", beats));
    return 0;
}

int fast(unsigned ps) {
    Bench b; Feed feed; std::set<u64> due; u64 t = 0;
    b.period[1] = ps;
    for (int i = 0; i < 300; i++) {
        const Bytes* f = feed.data(1 + unsigned(i * 7 % 30));
        b.q[0].push_back({t * 6400 / ps, f, OK}); b.q[1].push_back({t + 100, f, OK});
        due.insert(feed.has.back().begin(), feed.has.back().end());
        t += length(f) + 40;
    }
    b.finish();
    report("fast", b, feed, due, kv("ps", ps));
    return 0;
}

int reset_dead(unsigned packets, bool dead, u64 first) {
    Bench b; Feed feed; u64 t = 0;
    feed.next = first;
    for (unsigned i = 0; i < packets; i++) { const Bytes* f = feed.data(1); b.q[0].push_back({t, f, OK}); b.q[1].push_back({t + 100, f, OK}); t += length(f) + 40; }
    b.finish();
    const size_t before = b.used.size();
    b.used.clear();
    if (dead) b.stop_a();
    b.d.rst = 1; b.run(16); b.d.rst = 0;
    while (!b.d.o_ready) b.step();
    b.run(3000);
    std::printf("RESULT reset packets=%u dead=%d first=%llu before=%zu after=%zu frm_good=%u frm_bad=%u cnt_far=%u\n", packets, dead, (unsigned long long)first, before, b.used.size(), b.d.cnt_frm_good, b.d.cnt_frm_bad, b.d.cnt_far);
    return 0;
}

int trade(bool out) {
    Bench b(true); Feed feed; u64 t = 0;                                       // buys only where the microprice says that the offer is about to go: finding 11's small case
    auto send = [&](const Bytes* f, Fate a, Fate bb) { b.q[0].push_back({t, f, a}); b.q[1].push_back({t + 100, f, bb}); t += length(f) + 40; };
    send(feed.own({add(1u << 20, 'S', 100, "AAPL    ", BASE + 20 * TICK), add((1u << 20) + 1, 'S', 100, "AAPL    ", BASE + 40 * TICK), add((1u << 20) + 2, 'B', 1, "AAPL    ", BASE + 19 * TICK)}), OK, OK);
    for (int i = 0; i < 13; i++) send(feed.data(10), out ? LOST : OK, OK);
    send(feed.own({gone(1u << 20)}), OK, LOST);                                // the offer at level 20 is gone: only line A says so, and it says so intact
    send(feed.own({add((1u << 20) + 3, 'B', 5000, "AAPL    ", BASE + 19 * TICK)}), OK, OK);
    for (int i = 0; i < 3; i++) send(feed.data(1), OK, OK);
    b.finish();
    std::printf("RESULT trade outage=%d orders=%zu", out, b.orders.size());
    for (uint32_t p : b.orders) std::printf(" level=%u", (p - BASE) / TICK);
    std::printf(" best_ask_at_the_exchange=40 cnt_ab_lost=%llu\n", (unsigned long long)b.d.cnt_ab_lost);
    return 0;
}

int misled(u64 k, unsigned pause) {
    Bench b(true); Feed feed; u64 t = 0;
    auto send = [&](const Bytes* a, const Bytes* f, unsigned gap) { b.q[0].push_back({t, a, OK}); b.q[1].push_back({t + 100, f, OK}); t += length(f) + gap; };
    auto both = [&](const Bytes* f) { send(f, f, 40); };
    both(feed.own({add(1u << 20, 'S', 100, "AAPL    ", BASE + 20 * TICK), add((1u << 20) + 1, 'S', 100, "AAPL    ", BASE + 40 * TICK), add((1u << 20) + 2, 'B', 1, "AAPL    ", BASE + 19 * TICK)}));
    const u64 n = feed.next;
    const Bytes* f = feed.data(1);
    Bytes bad = *f;
    for (int j = 0; j < 8; j++) bad[52 + size_t(j)] = uint8_t((n + k) >> 8 * (7 - j));
    send(&bad, f, pause);
    both(feed.own({gone(1u << 20)}));                                          // the offer at level 20 is gone, and both lines say so
    for (int i = 0; i < 15; i++) both(feed.data(10));                          // past every k below 128
    both(feed.own({add((1u << 20) + 3, 'B', 5000, "AAPL    ", BASE + 19 * TICK)}));
    for (int i = 0; i < 3; i++) both(feed.data(1));
    b.finish();
    std::printf("RESULT misled k=%llu pause=%u orders=%zu", (unsigned long long)k, pause, b.orders.size());
    for (uint32_t p : b.orders) std::printf(" level=%u", (p - BASE) / TICK);
    std::printf(" best_ask_at_the_exchange=40 cnt_gap=%u cnt_ab_lost=%llu cnt_ovf=%u\n", b.d.cnt_gap, (unsigned long long)b.d.cnt_ab_lost, b.d.cnt_ovf);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string what = argc > 1 ? argv[1] : "";
    auto n = [&](int i) { return i < argc ? std::strtoull(argv[i], nullptr, 10) : 0ull; };
    if (what == "outage" && argc == 5) return outage(unsigned(n(2)), unsigned(n(3)), unsigned(n(4)));
    if (what == "silence" && argc == 3) return silence(unsigned(n(2)));
    if (what == "random" && (argc == 4 || argc == 5)) return random_lines(n(2), unsigned(n(3)), n(4));
    if (what == "number" && argc == 5) return wrong_number(n(2), unsigned(n(3)), n(4));
    if (what == "liar" && argc == 5) return liar(n(2), unsigned(n(3)), n(4));
    if (what == "clock" && argc == 4) return broken_clock(unsigned(n(2)), unsigned(n(3)));
    if (what == "endless" && argc == 3) return endless(unsigned(n(2)));
    if (what == "fast" && argc == 3) return fast(unsigned(n(2)));
    if (what == "reset" && argc == 5) return reset_dead(unsigned(n(2)), n(3), n(4));
    if (what == "misled" && argc == 4) return misled(n(2), unsigned(n(3)));
    if (what == "trade" && argc == 3) return trade(n(2));
    std::fprintf(stderr, "see the head of lines.cpp\n");
    return 2;
}
