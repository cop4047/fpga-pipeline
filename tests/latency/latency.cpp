// The latency that the hardware reports against the time that passes on the ports of rtl/mdp_itch_top.sv: see test_latency.py.
//
//   latency random <seed> <orders>      random traffic; every value, the statistics and the histogram are compared.  Exit code 1: a difference
//   latency step <cycle> <1/256 ns>     an idle design, one order; in the <cycle>-th cycle behind the one that brings the last byte the clock is stepped by so much (0: not at all).  Then an order without a step
//   latency wait <cycles> <inc>         one order whose MAC takes nothing for so many cycles, then one that finds a MAC that is ready.  inc: cfg_ptp_inc, 2^-32 ns for each cycle
//
// The clock model is docs/PTP_CDC.md, section 3.  T(c) is the time in cycle c, the cycle that ends with edge c.  A byte presented in cycle c is captured by edge c.  A first beat that the MAC takes with edge t was launched
// by edge t-1, so with one line the latency is T(t-1) - T(c), each cut to 1/256 ns.
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <memory>
#include <random>
#include <string>
#include <vector>

#include "Vmdp_itch_top.h"
#include "verilated.h"

namespace {
using Bytes = std::vector<uint8_t>;
using u64 = uint64_t;
constexpr bool AB = P_AB, TWO = P_ASYNC;
constexpr unsigned HOLD = 600, LEVELS = 48, IDS = 8 * LEVELS;                   // an order is known by stock and price: 384 different ones, far more than can be on their way
constexpr uint32_t BASE = 1'000'000, TICK = 100;
constexpr u64 INC = 0x666666666ull, MASK = (1ull << 40) - 1, NEVER = ~0ull;

void put(Bytes& b, u64 v, int n) { while (n--) b.push_back(uint8_t(v >> 8 * n)); }
void text(Bytes& b, const char* s, size_t n) { for (size_t i = 0; i < n; i++) b.push_back(uint8_t(s[i])); }
u64 get(const Bytes& b, size_t at, int n) { u64 v = 0; for (int i = 0; i < n; i++) v = v << 8 | b[at + size_t(i)]; return v; }
Bytes head(char type) { Bytes b; b.push_back(uint8_t(type)); put(b, 1, 2); put(b, 0, 2); put(b, 0, 6); return b; }
Bytes add(u64 ref, char side, unsigned stock, unsigned level) {
    Bytes b = head('A'); put(b, ref, 8); b.push_back(uint8_t(side)); put(b, 100, 4); text(b, "STOCK  ", 7); b.push_back(uint8_t('0' + stock)); put(b, BASE + level * TICK, 4); return b;
}
Bytes gone(u64 ref) { Bytes b = head('D'); put(b, ref, 8); return b; }
Bytes replace(u64 old, u64 ref, unsigned level) { Bytes b = head('U'); put(b, old, 8); put(b, ref, 8); put(b, 100, 4); put(b, BASE + level * TICK, 4); return b; }
Bytes trading(unsigned stock, char state) { Bytes b = head('H'); text(b, "STOCK  ", 7); b.push_back(uint8_t('0' + stock)); b.push_back(uint8_t(state)); b.push_back(0); put(b, 0, 4); return b; }
Bytes other(size_t n) { Bytes b = head('S'); b.resize(n, 0x55); return b; }

struct Msg { Bytes b; long cause; };                                           // cause: number of the order that this message brings about, or -1
struct Packet { Bytes f; std::vector<std::pair<size_t, long>> ends; bool order; };    // ends: beat with the last byte of a message that causes an order
std::shared_ptr<Packet> packet(u64 number, const std::vector<Msg>& ms) {
    auto p = std::make_shared<Packet>();
    size_t body = 0;
    for (const Msg& m : ms) body += 2 + m.b.size();
    Bytes& f = p->f;
    f.assign(12, 0x01); put(f, 0x0800, 2);
    f.push_back(0x45); f.push_back(0); put(f, 48 + body, 2); put(f, 0, 4); f.push_back(64); f.push_back(17); put(f, 0, 2); put(f, 0x0A000001, 4); put(f, 0xE9360C6F, 4);
    put(f, 1, 2); put(f, 26400, 2); put(f, 28 + body, 2); put(f, 0, 2);
    text(f, "SESSION001", 10); put(f, number, 8); put(f, ms.size(), 2);
    for (const Msg& m : ms) { put(f, m.b.size(), 2); f.insert(f.end(), m.b.begin(), m.b.end()); if (m.cause >= 0) p->ends.push_back({(f.size() - 1) / 8, m.cause}); }
    return p;
}
enum Fate { OK, LOST, DAMAGED };
struct Item { u64 at; std::shared_ptr<Packet> p; Fate fate; };

struct Copy { long cause; u64 ps; u64 t; size_t beat; std::vector<std::pair<u64, u64>> after; bool first_line; };      // one intact copy of a message: its edge, T of that cycle; two lines: T and edge of the next network cycles
struct Bench {
    VerilatedContext ctx;
    Vmdp_itch_top d{&ctx};
    std::mt19937_64 rng;
    u64 below(u64 n) { return rng() % n; }
    bool chance(unsigned one_in) { return below(one_in) == 0; }

    // clocks: network, line A, line B, core
    u64 ps = 0, edge[4] = {6400, 6399 + 700, 6401 + 3100, 1300}, period[4] = {6400, 6399, 6401, 5000}, c = 0;
    // the model of the hardware clock
    u64 T = 0, T_before = 0, inc_q = 0; bool wrapped_now = false; u64 wraps = 0;
    bool random_mac = false, holes = false, trims = false, clears = false, kills = false, reads = false;
    int mac = 0; u64 mac_left = 0, stall = 0; int after_last = 0, kill_left = 0, clear_in = -1;

    std::deque<Item> q[2]; size_t pos[2] = {0, 0}; u64 cyc[2] = {0, 0}, idle[2] = {0, 0}; std::vector<std::shared_ptr<Copy>> open[2];
    std::vector<std::shared_ptr<Copy>> filling;                                // copies whose next network cycles are still being noted
    struct Cause { std::vector<std::shared_ptr<Copy>> copies; int kind = 0; bool damaged = false, repeated = false; u64 wraps = 0, trims = 0; };
    std::map<long, Cause> causes; long latest[IDS];
    u64 n_trims = 0;

    Bytes out; bool take_seen = false; u64 take_t = 0, take_c = 0, take_wraps = 0, first_offered = 0; bool offered = false;
    bool want_lat = false; u64 lat = 0; bool have_lat = false, lat_dropped = false;
    long last_cause = -1;
    // statistics as the documents describe them: the orders since the last clear
    std::vector<u64> kept; std::vector<uint32_t> bins = std::vector<uint32_t>(64), settled = std::vector<uint32_t>(64); std::deque<std::pair<u64, unsigned>> settling;
    long pending = -1;                                                         // order taken in the last cycle whose value is not known yet
    int rd = -1; u64 rd_at = 0, last_clear = 0; uint32_t rd_low = 0;
    std::map<std::string, u64> seen; u64 lats = 0, frames = 0; double least = 1e9, most = 0, apart = 0;
    std::vector<std::string> bad;
    std::vector<u64> values, truth;                                            // for the directed cases

    void fail(const std::string& s) { if (bad.size() < 5) bad.push_back("cycle " + std::to_string(c) + ": " + s); }
    static unsigned bin_of(u64 v) {                                            // docs/PTP_CDC.md: 4 ns up to 64 ns, then 8 bins an octave up to 4,096 ns, the last one for everything above
        const u64 ns = v >> 8;
        if (ns < 64) return unsigned(ns / 4);
        if (ns >= 4096) return 63;
        unsigned oct = 0; while (ns >= (128ull << oct)) oct++;
        return 16 + 8 * oct + unsigned((ns - (64ull << oct)) / (8ull << oct));
    }

    void line(int s) {
        bool v = false, l = false, dmg = false; u64 data = rng(); unsigned keep = unsigned(rng() & 0xFF);
        while (!q[s].empty() && pos[s] == 0 && q[s].front().fate == LOST) q[s].pop_front();
        if (!q[s].empty() && (pos[s] || cyc[s] >= std::max(q[s].front().at, idle[s])) && !(holes && pos[s] && chance(12))) {
            const Item& it = q[s].front(); const Bytes& f = it.p->f;
            const size_t n = std::min<size_t>(8, f.size() - pos[s]);
            std::memcpy(&data, &f[pos[s]], n); keep = (1u << n) - 1; v = true; l = pos[s] + n == f.size(); dmg = l && it.fate == DAMAGED;
            beat[s] = {true, l, it.fate == DAMAGED, pos[s] / 8, it.p};
            pos[s] += n;
            if (l) { q[s].pop_front(); pos[s] = 0; idle[s] = cyc[s] + 4; }              // frames never touch, also not behind one that is lost
        } else { beat[s] = {}; }
        cyc[s] = ps / 6400 + 1;                                                 // the same time for both lines: their own cycles would drift apart, 1 in 3,200
        const bool u = l ? dmg : (rng() & 1), tl = v ? l : (rng() & 1);
        if (s == 0) { d.s_tdata = data; d.s_tkeep = CData(keep); d.s_tvalid = v; d.s_tlast = tl; d.s_tuser = u; }
        else        { d.sb_tdata = data; d.sb_tkeep = CData(keep); d.sb_tvalid = v; d.sb_tlast = tl; d.sb_tuser = u; }
    }
    struct Beat { bool v = false, last = false, damaged = false; size_t n = 0; std::shared_ptr<Packet> p; } beat[2];
    void captured(int s) {                                                     // the edge that is due captures what is on line s
        Beat& b = beat[s];
        if (!b.v) return;
        for (auto& [n, cause] : b.p->ends) if (n == b.n) { auto k = std::make_shared<Copy>(); k->cause = cause; k->ps = ps; k->t = T; k->beat = b.n; k->first_line = s == 0; open[s].push_back(k); if (AB) filling.push_back(k); }
        if (b.last) {
            for (auto& k : open[s]) {
                Cause& x = causes[k->cause];
                if (b.damaged) { x.damaged = true; continue; }
                bool mine = false; for (auto& o : x.copies) mine |= o->first_line == (s == 0);
                if (mine) { x.repeated = true; continue; }                      // only the first intact copy of a line can be used
                if (x.copies.empty()) { x.wraps = wraps; x.trims = n_trims; latest[k->cause % IDS] = k->cause; }
                if (!x.copies.empty()) apart = std::max(apart, double(ps - x.copies[0]->ps) / 6400);
                x.copies.push_back(k);
            }
            open[s].clear();
        }
        b.v = false;
    }

    void order() {                                                             // a whole frame has gone out: which message was it, and is the value right?
        frames++;
        const unsigned stock = out[42 + 27] - '0', level = unsigned((get(out, 42 + 28, 4) - BASE) / TICK);
        if (out.size() != 91 || std::memcmp(&out[42 + 20], "STOCK  ", 7) || stock > 7 || level >= LEVELS) { fail("a strange order"); return; }
        long k = -1;
        for (unsigned i = 0; i < IDS; i++) if (i % 8 == stock && (i / 8 * 29) % LEVELS == level) k = latest[i];
        if (k < 0) { fail("an order without a cause"); return; }
        if (k <= last_cause) fail("order " + std::to_string(k) + " behind order " + std::to_string(last_cause));
        last_cause = k;
        const Cause& x = causes[k];
        if (x.copies.empty()) { fail("order " + std::to_string(k) + " for a second time, or without its message"); return; }
        if (lat_dropped) { seen["clear_in_the_very_cycle"]++; }
        else if (!have_lat) fail("no latency for an order");
        else if (!AB) {
            const u64 want = ((take_t >> 24) - (x.copies[0]->t >> 24)) & MASK;
            truth.push_back(want);
            if (lat != want) fail("order " + std::to_string(k) + " (kind " + std::to_string(x.kind) + "): the design says " + std::to_string(double(lat) / 256) + " ns, the ports say " + std::to_string(double(want) / 256));
        } else {                                                               // the stamp was taken behind the crossing: in which network cycle, and how far behind the edge of the line?
            double got = -1; bool right = false;
            for (auto& o : x.copies) for (auto& [t, e] : o->after)
                if ((((take_t >> 24) - (t >> 24)) & MASK) == lat) {
                    const double dist = (double(e) - double(o->ps)) / 6400;
                    if (x.copies.size() == 1 || !right) got = dist;
                    if (dist > 3 && dist <= 4 + double(o->beat) / 6400) {        // a line that is 1 ps a cycle faster than clk gains so much within its frame
                        right = true; got = dist; seen[o->first_line ? "used_a" : "used_b"]++; break; }
                }
            if (x.copies.size() == 1 && got >= 0) { least = std::min(least, got); most = std::max(most, got); }
            if (!right) fail("order " + std::to_string(k) + ": the design says " + std::to_string(double(lat) / 256) + " ns, which fits a stamp " + std::to_string(got) + " cycles behind the line");
        }
        static const char* const KIND[] = {"by_add", "by_replace", "by_the_end_of_a_halt"};
        seen[KIND[x.kind]]++;
        if (x.damaged) seen["damaged_copy_too"]++;
        if (x.repeated) seen["repeated"]++;
        if (take_wraps != x.wraps) seen["clock_came_round"]++;
        if (n_trims != x.trims) seen["trim_changed"]++;
        if (first_offered != take_c) seen["mac_not_ready"]++;
        if (!AB && take_c - 1 - 0 > 0 && ((take_t - x.copies[0]->t) >> 32) > 640) seen["queued_100_cycles"]++;
        causes.erase(causes.begin(), causes.lower_bound(k));
    }

    void check_stats() {                                                       // nothing on its way, and no clear between a question and its answer
        const bool was_clears = clears; clears = false; run(10);
        auto eq = [&](const char* n, u64 got, u64 want) { if (got != want) fail(std::string(n) + " is " + std::to_string(got) + ", not " + std::to_string(want)); };
        u64 sum = 0, lo = MASK, hi = 0; for (u64 v : kept) { sum += v; lo = std::min(lo, v); hi = std::max(hi, v); }
        eq("lat_cnt", d.lat_cnt, kept.size()); eq("lat_sum", d.lat_sum, sum); eq("lat_max", d.lat_max, hi);
        eq("lat_min", d.lat_min, lo);
        eq("lat_last", d.lat_last, kept.empty() ? 0 : kept.back());
        for (unsigned b = 0; b < 64; b++) {
            const bool was = reads; reads = false;
            while (rd >= 0) cycle();
            d.hist_rd_en = 1; d.hist_rd_bin = CData(b); cycle();
            unsigned n = 0; while (!d.hist_rd_valid && n++ < 20) cycle();
            if (n >= 20) fail("no answer for a bin"); else if (d.hist_rd_cnt != bins[b]) fail("bin " + std::to_string(b) + " is " + std::to_string(d.hist_rd_cnt) + ", not " + std::to_string(bins[b]));
            reads = was;
        }
        clears = was_clears; seen["checked_statistics"]++;
    }

    void network_edge() {                                                      // in front of edge c: everything is settled
        if (!AB) captured(0);
        for (auto& k : filling) k->after.push_back({T, ps});
        filling.erase(std::remove_if(filling.begin(), filling.end(), [](auto& k) { return k->after.size() >= 10; }), filling.end());
        // the value of the order that was taken with the last edge
        if (d.lat_valid != want_lat) fail(want_lat ? "no lat_valid behind an order" : "lat_valid without an order");
        if (d.lat_valid) {
            lat = d.lat_value; have_lat = true; lats++; values.push_back(lat);
            if (pending >= 0) { if (!d.stat_clear) { kept.push_back(lat); bins[bin_of(lat)]++; settling.push_back({c, bin_of(lat)}); } else seen["clear_one_cycle_later"]++; }
        }
        want_lat = false; pending = -1;
        while (!settling.empty() && settling.front().first + 8 < c) { settled[settling.front().second]++; settling.pop_front(); }
        if (rd >= 0 && d.hist_rd_valid) {
            if (last_clear + 12 < rd_at) { const uint32_t v = d.hist_rd_cnt; if (v < rd_low || v > bins[unsigned(rd)]) fail("bin " + std::to_string(rd) + " read as " + std::to_string(v) + " during traffic"); seen["read_during_traffic"]++; }
            rd = -1;
        }
        if (rd >= 0 && c > rd_at + 30) { fail("a read without an answer"); rd = -1; }
        if (d.m_tvalid) {
            if (out.empty() && !offered) { offered = true; first_offered = c; }
            if (d.m_tready) {
                if (out.empty()) {
                    if (clears && chance(25)) { d.stat_clear = 1; d.eval(); }
                    else if (clears && chance(25)) clear_in = int(below(7));
                    take_t = T_before; take_c = c; take_wraps = wraps - wrapped_now; have_lat = false; offered = false;
                    lat_dropped = d.stat_clear; want_lat = !d.stat_clear; pending = d.stat_clear ? -1 : 1;
                }
                for (int i = 0; i < 8; i++) if (d.m_tkeep >> i & 1) out.push_back(uint8_t(d.m_tdata >> 8 * i));
                if (d.m_tlast) { order(); out.clear(); after_last = 2 + int(below(2)); }
            }
        }
        if (d.stat_clear) { kept.clear(); std::fill(bins.begin(), bins.end(), 0); std::fill(settled.begin(), settled.end(), 0); settling.clear(); last_clear = c; seen["clears"]++; }
        // the clock
        const u64 next = d.ptp_set_en ? u64(d.ptp_set_time) : T + inc_q;
        wrapped_now = !d.ptp_set_en && next < T; wraps += wrapped_now;
        T_before = T; T = d.rst ? 0 : next; inc_q = d.rst ? 0 : (u64(d.cfg_ptp_inc) + u64(int64_t(int32_t(d.cfg_ptp_trim)))) & MASK;
    }
    void network_inputs() {
        c++;
        if (d.ptp_time != T) fail("the clock itself");
        if (!AB) line(0);
        d.stat_clear = 0; d.hist_rd_en = 0; d.ptp_set_en = 0; d.ptp_set_time = rng();
        if (clear_in >= 0 && clear_in-- == 0) d.stat_clear = 1;
        if (clears && chance(4000)) d.stat_clear = 1;
        if (trims && chance(150)) { d.cfg_ptp_trim = IData(rng()); n_trims++; }
        if (reads) { d.hist_rd_bin = CData(below(64)); if (rd < 0 && chance(15)) { rd = int(chance(3) ? below(64) : below(20) + 4); d.hist_rd_en = 1; d.hist_rd_bin = CData(rd); rd_at = c; rd_low = settled[unsigned(rd)]; } }
        if (kills) { if (kill_left) { if (!--kill_left) d.risk_kill = 0; } else if (chance(2500)) { d.risk_kill = 1; kill_left = TWO ? 60 : 1 + int(below(40)); seen["kills"]++; } }
        if (random_mac) {
            if (!mac_left--) { mac = int(below(4)); mac_left = 1500 + below(3000); }
            if (after_last) after_last--;
            if (stall) stall--; else if (mac == 3 && chance(900)) stall = 100 + below(1500);
            d.m_tready = mac == 0 ? 1 : mac == 1 ? chance(2) : mac == 2 ? !after_last : !stall;
        }
    }
    void step() {
        int k = 0;
        for (int i = 1; i < 4; i++) if (edge[i] < edge[k]) k = i;
        ps = edge[k]; edge[k] += period[k];
        d.eval();
        if (k == 0) network_edge(); else if (k < 3 && AB) captured(k - 1);
        CData& clk = k == 0 ? d.clk : k == 1 ? d.clk_a : k == 2 ? d.clk_b : d.clk_core;
        clk = 1; d.eval();
        if (k == 0) network_inputs(); else if (k < 3 && AB) line(k - 1);
        d.eval();
        clk = 0; d.eval();
    }
    void cycle() { for (const u64 e = c + 1; c < e;) step(); }
    void run(u64 n) { while (n--) cycle(); }
    void drain() {
        while (!q[0].empty() || !q[1].empty()) cycle();
        for (unsigned quiet = 0; quiet < (AB ? HOLD + 300 : 200u);) { cycle(); quiet = (d.dbg_msgq_count || d.dbg_ordq_count || d.dbg_txq_count || d.m_tvalid || kill_left) ? 0 : quiet + 1; }
    }
    void set_clock(u64 t) { d.ptp_set_en = 1; d.ptp_set_time = t; d.eval(); cycle(); }

    explicit Bench(u64 seed, u64 inc = INC) : rng(seed) {
        std::fill(latest, latest + IDS, -1);
        if (!TWO) edge[3] = NEVER;
        if (!AB) edge[1] = edge[2] = NEVER;
        d.m_tready = 1; d.cfg_md_dport = 26400; d.cfg_en = 1; d.cfg_qty = 100; d.cfg_trading = 0xFF; d.cfg_max_qty = 1000; d.cfg_max_exp = ~0u; d.cfg_ab_hold = HOLD; d.cfg_ptp_inc = inc;
        for (int i = 0; i < 8; i++) {
            d.cfg_base_px[i] = BASE; d.cfg_buy_px[i] = BASE + (LEVELS - 1) * TICK; d.cfg_col_lo[i] = 0; d.cfg_col_hi[i] = ~0u;
            const u64 w = 0x53544F434B202030ull + unsigned(i);                     // "STOCK  0" ...
            d.cfg_watch[2 * i] = uint32_t(w); d.cfg_watch[2 * i + 1] = uint32_t(w >> 32);
        }
        const char* s = "SESSION001"; u64 lo = 0; uint32_t hi = 0;
        for (int i = 0; i < 2; i++) hi = hi << 8 | uint8_t(s[i]);
        for (int i = 2; i < 10; i++) lo = lo << 8 | uint8_t(s[i]);
        d.cfg_session[0] = uint32_t(lo); d.cfg_session[1] = uint32_t(lo >> 32); d.cfg_session[2] = hi;
        d.rst = 0; d.eval(); d.rst = 1; bad.clear();
        for (int i = 0; i < 20; i++) { cycle(); bad.clear(); T = T_before = 0; inc_q = 0; }
        d.rst = 0;
        // the release goes through two flops in some builds: take the design's clock once, from here on it has to agree
        for (int i = 0; i < 8; i++) { cycle(); bad.clear(); T = d.ptp_time; inc_q = (u64(d.cfg_ptp_inc)) & MASK; }
        while (!d.o_ready) cycle();
        run(HOLD + 300);
        cyc[0] = cyc[1] = ps / 6400; seen.clear();
    }
};

// Orders 0, 1, 2 ... go round the 8 stocks; a stock is free again when its offer has been deleted.
struct Feed {
    Bench& b; long k = 0; u64 number = 1, ref = 1;
    struct Script { std::deque<Msg> m; unsigned stock; };
    std::deque<Script> work;
    std::vector<std::shared_ptr<Packet>> old;
    explicit Feed(Bench& x) : b(x) {}
    void script() {
        Script s; const unsigned i = unsigned(k % IDS), level = (i / 8 * 29) % LEVELS; s.stock = i % 8;
        const int kind = b.chance(4) ? 2 : int(b.below(2));
        const u64 r = ref; ref += 3;
        if (kind == 0) s.m.push_back({add(r, 'S', s.stock, level), k});
        if (kind == 1) { s.m.push_back({add(r + 1, 'S', s.stock, LEVELS + unsigned(b.below(16))), -1}); s.m.push_back({replace(r + 1, r, level), k}); }
        if (kind == 2) { s.m.push_back({trading(s.stock, "HPQ"[b.below(3)]), -1}); s.m.push_back({add(r, 'S', s.stock, level), -1}); s.m.push_back({trading(s.stock, 'T'), -1}); s.m.push_back({add(r + 2, 'B', s.stock, 0), k}); }
        s.m.push_back({gone(r), -1});
        if (kind == 2) s.m.push_back({gone(r + 2), -1});
        b.causes[k].kind = kind; k++;
        work.push_back(s);
    }
    std::vector<Msg> messages(size_t n) {
        std::vector<Msg> out;
        while (out.size() < n) {
            if (b.chance(4)) { out.push_back({other(12 + b.below(40)), -1}); continue; }
            bool free = work.size() < 3;
            for (auto& w : work) free &= w.stock != unsigned(k % 8);
            if (work.empty() || (free && b.chance(2))) script();
            const size_t i = b.below(work.size());
            // causes have to come in the order of their numbers
            auto owes = [&](size_t x) { for (auto& m : work[x].m) if (m.cause >= 0) return true; return false; };
            size_t j = i; if (work[i].m.front().cause >= 0) for (j = 0; j < i && !owes(j);) j++;
            out.push_back(work[j].m.front()); work[j].m.pop_front();
            if (work[j].m.empty()) work.erase(work.begin() + long(j));
        }
        return out;
    }
    std::shared_ptr<Packet> next(size_t n) {
        const std::vector<Msg> ms = messages(n);
        if (std::getenv("TRACE")) for (size_t i = 0; i < n; i++) { std::printf("%llu %c cause=%ld ", (unsigned long long)(number + i), ms[i].b[0], ms[i].cause); for (size_t j = 11; j < ms[i].b.size() && ms[i].b[0] != 0x53; j++) std::printf("%02x", ms[i].b[j]); std::puts(""); }
        auto p = packet(number, ms); number += n; return p;
    }
};

int finish(const char* what, Bench& b, long orders) {
    std::printf("RESULT %s orders=%ld frames=%llu lats=%llu", what, orders, (unsigned long long)b.frames, (unsigned long long)b.lats);
    for (auto& [n, v] : b.seen) std::printf(" %s=%llu", n.c_str(), (unsigned long long)v);
    if (AB) std::printf(" least=%.4f most=%.4f apart=%.0f", b.least, b.most, b.apart);
    std::printf(" bad=%zu\n", b.bad.size());
    for (auto& s : b.bad) std::printf("  %s\n", s.c_str());
    return b.bad.empty() ? 0 : 1;
}

int random_run(u64 seed, long orders) {
    static const u64 CORE[] = {5000, 4000, 6399, 6400, 8000, 3334};
    Bench b(seed); Feed feed(b);
    b.period[3] = CORE[seed % 6];
    b.random_mac = b.holes = b.trims = b.clears = b.reads = true; b.kills = seed % 3 == 0;
    u64 t = 0; const int late = int(b.below(2)); const u64 lag = b.below(200);
    while (feed.k < orders && b.bad.empty()) {
        for (int i = 0, burst = 5 + int(b.below(60)); i < burst; i++) {
            const bool dense = b.chance(2);
            auto p = feed.next(1 + b.below(b.chance(4) ? 25 : 4));
            const u64 len = (p->f.size() + 7) / 8 + 4;
            for (int s = 0; s < (AB ? 2 : 1); s++) t = std::max(t, b.cyc[s]);
            if (!AB) {
                while (b.chance(8)) b.q[0].push_back({t, p, DAMAGED});
                b.q[0].push_back({t, p, OK});
                if (b.chance(6)) b.q[0].push_back({t, p, OK});
            } else {
                const u64 x = b.below(20); const Fate f0 = x == 0 ? LOST : x == 1 ? DAMAGED : OK, f1 = x == 2 ? LOST : x == 3 ? DAMAGED : OK;
                b.q[0].push_back({t + (late == 0 ? lag : 0), p, f0}); b.q[1].push_back({t + (late == 1 ? lag : 0), p, f1});
                if (b.chance(10)) { b.q[0].push_back({t, p, OK}); b.q[1].push_back({t, p, OK}); }
            }
            t += len + (dense ? 0 : b.below(80));
            while (b.q[0].size() > (AB ? 2 : 4) || b.q[1].size() > 2) b.cycle();      // docs/ITCH50.md: the lines have to be closer than cfg_ab_hold, and no more than 144 messages may wait.  Here at most 4 packets of 25
        }
        b.drain();
        b.check_stats();
        b.set_clock(b.chance(4) ? b.rng() : 0ull - ((100 + b.below(6000)) * INC));      // only while nothing is in flight; often so that it comes round in the next burst
        b.run(4);
    }
    b.drain();
    if (b.apart >= HOLD) b.fail("the bench itself: the lines are further apart than cfg_ab_hold");
    if (b.d.cnt_ab_lost || b.d.cnt_gap) b.fail("messages are missing");
    if (!b.kills && b.bad.empty() && b.frames + b.d.cnt_ovf != u64(feed.k)) {      // scripts that are not over yet have not caused their order
        long open = 0; for (auto& w : feed.work) for (auto& m : w.m) open += m.cause >= 0;
        if (b.frames + b.d.cnt_ovf + u64(open) != u64(feed.k)) b.fail("orders on the wire: " + std::to_string(b.frames) + ", lost: " + std::to_string(b.d.cnt_ovf) + ", caused: " + std::to_string(feed.k - open));
    }
    return finish("random", b, feed.k);
}

void one_order(Bench& b, long k) { b.causes[k].kind = 0; b.q[0].push_back({b.cyc[0], packet(u64(2 * k + 1), {{add(u64(k + 1), 'S', unsigned(k % 8), (unsigned(k) / 8 * 29) % LEVELS), k}, {gone(u64(k + 1)), -1}}), OK}); if (AB) b.q[1].push_back(b.q[0].back()); }
void report(const char* what, Bench& b, long long x, long long y) {
    auto at = [](const std::vector<u64>& v, size_t i) { return i < v.size() ? (long long)v[i] : -1ll; };
    std::printf("RESULT %s x=%lld y=%lld frames=%llu said0=%lld said1=%lld lat_min=%llu lat_max=%llu lat_sum=%llu lat_cnt=%u last_bin=%u bad=%zu\n", what, x, y, (unsigned long long)b.frames, at(b.values, 0), at(b.values, 1),
                (unsigned long long)b.d.lat_min, (unsigned long long)b.d.lat_max, (unsigned long long)b.d.lat_sum, b.d.lat_cnt, b.bins[63], b.bad.size());
    for (auto& s : b.bad) std::printf("  %s\n", s.c_str());
}
int stepped(unsigned when, long long by) {
    Bench b(1);
    b.set_clock(1ull << 60); b.run(20);
    one_order(b, 0);
    while (!(b.beat[0].v && !b.beat[0].p->ends.empty() && b.beat[0].n == b.beat[0].p->ends[0].first)) b.cycle();      // the cycle that brings the last byte
    b.run(when);
    if (by) { b.d.ptp_set_en = 1; b.d.ptp_set_time = b.T + b.inc_q + (u64(by) << 24); b.d.eval(); }
    b.drain();
    one_order(b, 1); b.drain();
    report("step", b, when, by);
    return 0;
}
int waits(u64 cycles, u64 inc) {
    Bench b(1, inc);
    b.d.m_tready = 0;
    one_order(b, 0);
    b.run(cycles);
    b.d.m_tready = 1;
    b.drain();
    one_order(b, 1); b.drain();
    report("wait", b, (long long)cycles, (long long)inc);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string what = argc == 4 ? argv[1] : "";
    if (what == "random") return random_run(std::strtoull(argv[2], nullptr, 0), std::atol(argv[3]));
    if (what == "step") return stepped(unsigned(std::atoi(argv[2])), std::atoll(argv[3]));
    if (what == "wait") return waits(std::strtoull(argv[2], nullptr, 0), std::strtoull(argv[3], nullptr, 0));
    std::fprintf(stderr, "see the head of latency.cpp\n");
    return 2;
}
