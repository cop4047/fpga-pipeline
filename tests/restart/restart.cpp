// Resets while everything is in flight, with one or two receive lines and one or two clocks: is any fill lost between the runs, and does anything of the old run show up in the new one?
// The exchange, its messages and the comparison of the exposure are those of ../answers/answers.cpp; new are the resets, the second line, other core clocks and the books across the resets.
//
//   restart cut <fills> <wait>        <fills> orders are accepted, then one packet says that all of them are filled.  <wait> cycles behind its last beat the host notes ox_next and pos_shares and
//                                     resets as docs/ITCH50.md asks: cfg_ox_first is that ox_next, the last two characters of the prefix change.  Then the exchange answers every request
//   restart random <seed> <packets> [1]  everything at once, and a reset in any cycle; every third one behind a complete settlement.  1, with two lines: before a settlement each line brings one
//                                     heartbeat, as a real feed does after a second of silence.  A last packet behind a loss waits for it (docs/FIXES.md, 12)
// The last line is RESULT with what was counted.  Exit code 1: a difference, printed.
#include <algorithm>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <random>
#include <string>
#include <vector>

#include "Vrestart_top.h"
#include "verilated.h"

namespace {
using Bytes = std::vector<uint8_t>;
using u64 = uint64_t;
using ull = unsigned long long;
constexpr int N = 8;
constexpr u64 LATE = 40;                                                         // cycles behind ox_next until a release has to count in the book, also at the slowest core clock
constexpr long QTY = 100;
constexpr u64 NET = 6400, NEVER = ~0ull;                                         // ps

[[noreturn]] void die(const char* f, ...) { va_list a; va_start(a, f); std::printf("DIFFERENCE "); std::vprintf(f, a); std::printf("\n"); std::exit(1); }
void put(Bytes& b, u64 v, int n) { while (n--) b.push_back(uint8_t(v >> 8 * n)); }
void text(Bytes& b, const std::string& s) { b.insert(b.end(), s.begin(), s.end()); }
u64 get(const Bytes& b, size_t at, int n) { u64 v = 0; while (n--) v = v << 8 | b[at++]; return v; }
std::string name(int s) { return std::string("STOCK00") + char('0' + s); }

// ---- the feed (docs/ITCH50.md)
Bytes head(char t) { Bytes b; b.push_back(uint8_t(t)); put(b, 1, 2); put(b, 0, 2); put(b, 0, 6); return b; }
Bytes add(u64 ref, int s) { Bytes b = head('A'); put(b, ref, 8); b.push_back('S'); put(b, 100, 4); text(b, name(s)); put(b, 1'001'000, 4); return b; }
Bytes gone(u64 ref) { Bytes b = head('D'); put(b, ref, 8); return b; }
Bytes udp(uint32_t src, uint32_t dst, unsigned sport, unsigned dport, const Bytes& body) {
    Bytes f(12, 1);
    put(f, 0x0800, 2); put(f, 0x4500, 2); put(f, 28 + body.size(), 2); put(f, 0, 4); put(f, 0x4011, 2); put(f, 0, 2); put(f, src, 4); put(f, dst, 4);
    put(f, sport, 2); put(f, dport, 2); put(f, 8 + body.size(), 2); put(f, 0, 2); f.insert(f.end(), body.begin(), body.end());
    while (f.size() < 60) f.push_back(0);
    return f;
}
Bytes packet(u64 number, const std::vector<Bytes>& msgs) {
    Bytes b; text(b, "MDPIPE0001"); put(b, number, 8); put(b, msgs.size(), 2);
    for (const Bytes& m : msgs) { put(b, m.size(), 2); b.insert(b.end(), m.begin(), m.end()); }
    return udp(0x0A000001, 0xE9360C6F, 1, 26477, b);
}

// ---- the exchange's messages, by the tables of the OUCH document
std::string token(const std::string& prefix, unsigned n) { char h[9]; std::snprintf(h, 9, "%08X", n); return prefix + h; }
Bytes ouch(char t, const std::string& tok) { Bytes b; b.push_back(uint8_t(t)); put(b, 34'200'000'000'000, 8); text(b, tok); return b; }
Bytes accepted(const std::string& tok, int s, long n, char state) {
    Bytes b = ouch('A', tok); b.push_back('B'); put(b, u64(n), 4); text(b, name(s)); put(b, 1'001'000, 4); put(b, 99999, 4); text(b, "FIRMY"); put(b, 77, 8); text(b, "PN"); put(b, 0, 4); text(b, "N"); b.push_back(uint8_t(state));
    b.push_back(' '); return b;                                                  // 66 bytes
}
Bytes executed(const std::string& tok, long n, bool ref) {
    Bytes b = ouch(ref ? 'G' : 'E', tok); put(b, u64(n), 4); put(b, 1'001'000, 4); b.push_back('R'); put(b, 5, 8); if (ref) { put(b, 1'001'000, 4); b.push_back('I'); } return b;    // 40, 45
}
Bytes canceled(const std::string& tok, long n, bool aiq) { Bytes b = ouch(aiq ? 'D' : 'C', tok); put(b, u64(n), 4); b.push_back(aiq ? 'Q' : 'U'); if (aiq) { put(b, u64(n), 4); put(b, 1'001'000, 4); text(b, "RA"); } return b; }   // 28, 38
Bytes rejected(const std::string& tok) { Bytes b = ouch('J', tok); b.push_back('H'); return b; }                  // 24
Bytes broken(const std::string& tok) { Bytes b = ouch('B', tok); put(b, 5, 8); b.push_back('E'); return b; }      // 32
Bytes event() { Bytes b; b.push_back('S'); put(b, 1, 8); b.push_back('S'); return b; }                            // 10
Bytes priority(const std::string& tok) { Bytes b = ouch('T', tok); put(b, 1'001'000, 4); b.push_back('Y'); put(b, 78, 8); return b; }      // 36
Bytes ufo(char type, uint32_t number, const std::vector<Bytes>& ms) {
    Bytes b; b.push_back(uint8_t(type)); put(b, number, 4);
    if (type == 'S') { put(b, ms.size(), 2); for (const Bytes& m : ms) { put(b, m.size(), 2); b.insert(b.end(), m.begin(), m.end()); } }
    return udp(0x0A000003, 0x0A000002, 5000, 4000, b);
}

struct Bench {
    VerilatedContext ctx;
    Vrestart_top d{&ctx};
    struct Item { Bytes f; bool bad; u64 at; int gap; };                         // at: not before this time (ps); gap: cycles behind it
    struct Port { std::deque<Item> q; size_t pos = 0; int gap = 0; } in[2], back;  // the receive lines and the way back
    bool hole = false;                                                           // no beat on the way back in this cycle, in the middle of a packet
    u64 period[4] = {NET, 5000, 6399, 6401}, edge[4] = {NET, TWO ? 2500 : NEVER, AB ? 700 : NEVER, AB ? 3100 : NEVER}, ps = 0, cycle = 0;        // network, core, line A, line B
    std::string tok;
    static uint32_t at(const uint32_t* p, int s) { return p[s]; }
    void prefix(int run) { tok = std::string("DAY-") + char('A' + run / 26 % 26) + char('A' + run % 26); u64 v = 0; for (char c : tok) v = v << 8 | uint8_t(c); d.cfg_tok_prefix = v; }
    struct Beat { u64 data = 0; uint8_t keep = 0; bool valid = false, last = false, bad = false; };
    Beat next(Port& p, bool pause) {                                             // behind an edge of the port's clock
        Beat b;
        if (pause || p.q.empty()) return b;
        if (p.gap) { p.gap--; return b; }
        const Item& i = p.q.front();
        if (!p.pos && ps < i.at) return b;
        const size_t n = std::min<size_t>(8, i.f.size() - p.pos);
        std::memcpy(&b.data, &i.f[p.pos], n); b.keep = uint8_t((1u << n) - 1); b.valid = true; p.pos += n; b.last = p.pos == i.f.size(); b.bad = b.last && i.bad;
        if (b.last) { p.gap = i.gap; p.pos = 0; p.q.pop_front(); }
        return b;
    }
    void drive_a() { const Beat b = next(in[0], false); d.s_tdata = b.data; d.s_tkeep = b.keep; d.s_tvalid = b.valid; d.s_tlast = b.last; d.s_tuser = b.bad; }
    void drive_b() { const Beat b = next(in[1], false); d.sb_tdata = b.data; d.sb_tkeep = b.keep; d.sb_tvalid = b.valid; d.sb_tlast = b.last; d.sb_tuser = b.bad; }
    void drive_x() { const Beat b = next(back, hole); d.ox_tdata = b.data; d.ox_tkeep = b.keep; d.ox_tvalid = b.valid; d.ox_tlast = b.last; d.ox_tuser = b.bad; }
    template <class C, class E> void step(C&& core, E&& net) {                   // one cycle of the network clock.  net() and core() look at what is stable in front of their edge
        for (;;) {
            const int k = int(std::min_element(edge, edge + 4) - edge);
            ps = edge[k]; edge[k] += period[k];
            d.eval();
            if (k == 1 || (!TWO && k == 0)) core();
            if (k == 0) net();
            CData& c = k == 0 ? d.clk : k == 1 ? d.clk_core : k == 2 ? d.clk_a : d.clk_b;
            c = 1; d.eval(); c = 0; d.eval();
            if (k == 0) { cycle++; drive_x(); if (!AB) drive_a(); }
            if (k == 2) drive_a();
            if (k == 3) drive_b();
            d.eval();
            if (k == 0) return;
        }
    }
    void idle(int n) { while (n--) step([] {}, [] {}); }
    explicit Bench(u64 core = 5000) {
        period[1] = core;
        for (int s = 0; s < N; s++) { u64 w = 0; for (char c : name(s)) w = w << 8 | uint8_t(c); d.cfg_watch[2 * s] = uint32_t(w); d.cfg_watch[2 * s + 1] = uint32_t(w >> 32); }
        d.m_tready = 1; prefix(0); d.cfg_max_exp = ~0u; d.cfg_ox_first = 1;
        d.rst = 0; d.eval();
        d.rst = 1; idle(16); d.rst = 0;
        for (int i = 0; i < 20000 && !d.o_ready; i++) idle(1);
        if (!d.o_ready) die("the design never gets ready");
    }
    uint32_t exposure(int s) { return at(&d.o_exp[0], s); }
    uint32_t position(int s) { return at(&d.pos_shares[0], s); }
    uint32_t open(int s) { return at(&d.pos_open[0], s); }
};

// ---------------------------------------------------------------------------------------------------------------- one packet of fills and a reset behind it
int do_cut(int fills, int wait) {
    Bench b; std::vector<Bytes> hist{Bytes()};
    int frames = 0; bool asked = false; unsigned request = 0;
    auto run = [&](int n) { while (n--) b.step([] {}, [&] { frames += b.d.m_tvalid && b.d.m_tready && b.d.m_tlast; }); };
    auto send = [&](size_t from) { b.back.q.push_back({ufo('S', uint32_t(from), {hist.begin() + long(from), hist.end()}), false, 0, 1}); while (!b.back.q.empty()) run(1); };
    auto total = [&] { long t = 0; for (int s = 0; s < N; s++) t += b.position(s); return t; };
    std::vector<Bytes> feed; u64 number = 1;
    for (int i = 0; i < fills; i++) {                                            // every offer comes and goes: one order each
        feed = {add(u64(i) + 1, i % N), gone(u64(i) + 1)};
        for (int l = 0; l <= AB; l++) b.in[l].q.push_back({packet(number, feed), false, 0, 4});
        number += 2; run(120);
    }
    if (frames != fills) die("%d orders have left instead of %d", frames, fills);
    for (int i = 0; i < fills; i++) hist.push_back(accepted(token(b.tok, unsigned(i) + 1), i % N, QTY, 'L'));
    for (size_t a = 1; a < hist.size();) { std::vector<Bytes> ms; const size_t from = a; while (a < hist.size() && ms.size() < 20) ms.push_back(hist[a++]); b.back.q.push_back({ufo('S', uint32_t(from), ms), false, 0, 1}); }
    run(600 + 40 * fills);
    const size_t first = hist.size();
    if (b.d.ox_next != first) die("the exchange has said %zu, %u is next", first - 1, b.d.ox_next);
    for (int i = 0; i < fills; i++) hist.push_back(executed(token(b.tok, unsigned(i) + 1), QTY, false));
    send(first);                                                                 // its last beat is on the wires now
    run(1 + wait);                                                               // wait 0: behind the edge that takes it
    const unsigned next = b.d.ox_next; const long before = total(); const unsigned err_before = b.d.pos_err;
    b.d.cfg_ox_first = next; b.prefix(1); b.d.rst = 1; run(16); b.d.rst = 0;
    for (int i = 0; i < 20000 && !b.d.o_ready; i++) run(1);
    b.back.q.push_back({ufo('S', uint32_t(hist.size()), {}), false, 0, 1}); run(100);                     // a heartbeat tells whether something is missing
    if (b.d.ox_gap) { asked = true; request = b.d.ox_next; send(request); }
    run(400);
    std::printf("RESULT fills=%d wait=%d bought=%ld ox_next=%u judged=%d before=%ld err_before=%u asked=%d after=%ld pos_err=%u said=%zu next=%u gap=%u\n", fills, wait, fills * QTY, next, int(next == hist.size()), before, err_before, int(asked), total(),
                unsigned(b.d.pos_err), hist.size() - 1, b.d.ox_next, unsigned(b.d.ox_gap));
    return 0;
}

// ---------------------------------------------------------------------------------------------------------------- random traffic
struct Order { int run = 0; int s = 0; unsigned epoch = 0; long live = QTY; size_t last = 0; };          // last: number of the exchange's last message about it
struct Said { int run = -1; int s = 0; char what = 0; long n = 0; };                                      // run -1: about no order of ours.  what: 'E' fill, 'B' broken trade, 'J' reject, 'x' another record, 0 no record

int do_random(u64 seed, int packets, bool closing) {
    std::mt19937_64 rng(seed);
    auto roll = [&](int n) { return int(rng() % u64(n)); };
    static constexpr u64 CORE[] = {5000, 4003, 7997};
    Bench b(CORE[seed % 3]);
    const long limit = QTY * (2 + roll(12)) + 50 * roll(2);
    b.d.cfg_max_exp = uint32_t(limit);
    const int holes = seed % 5 == 0 ? 20 : 0;                                    // % of cycles without a beat in the middle of a packet
    const int per_run = 40 + roll(120);                                          // packets between two resets, about

    int run = 0;                                                                 // since the last reset
    struct Wait { int s; unsigned epoch; u64 at; };
    std::deque<Wait> wait;                                                       // decided and not yet begun
    std::map<std::pair<int, unsigned>, Order> ord;                               // by run and number, those that have left
    std::vector<unsigned> open_list;                                             // of this run: numbers whose last answer has not arrived
    std::deque<int> expect;                                                      // the stocks of the offers that are on the lines: each one brings a decision, in this order
    long truth[N] = {}, add_[N] = {}, due[N] = {};                               // at risk; decided in this cycle; freed at the exchange, and the design need not know yet
    struct Due { size_t nr; int s; unsigned epoch; long n; u64 at; };
    std::deque<Due> dues;                                                        // at: the cycle in which its message has been taken
    bool zero[N] = {}; unsigned epoch[N] = {};
    uint32_t recent[N][5] = {}; unsigned early[N] = {};
    u64 cores = 0, purged = NEVER;
    u64 orders = 0, frames = 0, dead = 0, lost = 0, refused = 0, skipped = 0;    // of this run
    u64 a_orders = 0, a_frames = 0, a_dead = 0, a_lost = 0, a_refused = 0, a_full = 0, strict = 0, cut_frames = 0, cut_orders = 0;                    // of all runs
    unsigned token_now = 0;                                                      // number of the last order that has left

    std::vector<Bytes> hist{Bytes()}; std::vector<Said> said{Said()};            // what the exchange has said, number 1 first
    size_t booked = 1, first = 1; long pos[N] = {}; unsigned err = 0;            // the design's books are those behind message `booked` - 1; first: cfg_ox_first of this run
    u64 bought = 0, in_books = 0, old_flagged = 0, again = 0, again_resets = 0, compared = 0, late = 0, most_ahead = 0;

    auto core = [&] {
        cores++;
        if (b.d.rst) return;
        for (int s = 0; s < N; s++) {                                            // what the edge before this cycle has done
            const long full_ = (zero[s] ? 0 : long(recent[s][0])) + add_[s];     // the exposure without a release that came in the same cycle: the gate sees that one a cycle later (comment in mdp_itch_book.sv)
            if (zero[s]) truth[s] = due[s] = 0;
            truth[s] += add_[s]; zero[s] = false; add_[s] = 0;
            const long x = b.exposure(s);
            if (x < truth[s]) die("cycle %llu, run %d: stock %d: the gate counts %ld shares, %ld are at risk", (ull)b.cycle, run, s, x, truth[s]);
            if (x > limit) die("cycle %llu, run %d: stock %d: the gate counts %ld shares, the limit is %ld", (ull)b.cycle, run, s, x, limit);
            if (x > truth[s] + due[s]) die("cycle %llu, run %d: stock %d: the gate counts %ld shares, %ld are at risk, and the answers for only %ld are on their way", (ull)b.cycle, run, s, x, truth[s], due[s]);
            for (int i = 4; i; i--) recent[s][i] = recent[s][i - 1];
            recent[s][0] = uint32_t(x); early[s] = early[s] << 1 | (full_ > x && full_ + QTY > limit);
            if (b.d.o_clr >> s & 1) { zero[s] = true; epoch[s]++; }
        }
        if (b.d.o_lost) {                                                        // as in ../send/send.cpp
            size_t i = wait.size();
            while (i && wait[i - 1].at != cores - 1) i--;
            if (i) wait.erase(wait.begin() + long(i) - 1);
            else if (TWO && purged == cores - 1) dead--;
            else die("cycle %llu, run %d: an order is lost, but none was decided in the cycle before", (ull)b.cycle, run);
            lost++;
        }
        auto decided = [&](int s) {
            if (expect.empty() || expect.front() != s) die("cycle %llu, run %d: a decision about stock %d, but the lines have brought %s%d", (ull)b.cycle, run, s, expect.empty() ? "nothing " : "an offer of ", expect.empty() ? 0 : expect.front());
            expect.pop_front();
        };
        if (b.d.o_ord) { const int s = b.d.o_sym; decided(s); add_[s] = QTY; wait.push_back({s, epoch[s], cores}); orders++; }
        if (b.d.o_rej) {
            const int s = b.d.o_rsym;
            decided(s); refused++;
            if (b.d.o_why & 4) {
                a_full++;
                const long x = *std::max_element(recent[s], recent[s] + 5);
                if (x + QTY <= limit && early[s] & 2) strict++;                  // decided in the one cycle in which the release did not count yet
                else if (x + QTY <= limit) die("cycle %llu, run %d: stock %d is refused for its exposure, but the last 5 cycles never had more than %ld of %ld", (ull)b.cycle, run, s, x, limit);
            }
        }
    };

    // ---- the exchange.  It knows nothing of the resets
    struct Todo { u64 at; int run; unsigned n; bool first; };
    auto later = [](const Todo& a, const Todo& c) { return a.at > c.at; };
    std::vector<Todo> todo;
    auto plan = [&](int r, unsigned n, bool first_, u64 wait_) { todo.push_back({b.cycle + wait_, r, n, first_}); std::push_heap(todo.begin(), todo.end(), later); };
    bool ending = false;
    auto free_ = [&](Order& o, long n) {
        o.live -= n;
        if (o.run != run) { late++; return; }
        if (o.epoch == epoch[o.s] && !zero[o.s]) { truth[o.s] -= n; due[o.s] += n; dues.push_back({hist.size(), o.s, o.epoch, n, 0}); }          // its message is the next one
    };
    auto say = [&](const Bytes& m, const Said& x, Order* o) { hist.push_back(m); said.push_back(x); if (o) o->last = hist.size() - 1; };
    auto exchange = [&] {
        while (!todo.empty() && (todo.front().at <= b.cycle || (ending && !todo.front().first))) {
            const Todo t = todo.front(); std::pop_heap(todo.begin(), todo.end(), later); todo.pop_back();
            Order& o = ord.at({t.run, t.n}); const std::string tok = token(std::string("DAY-") + char('A' + t.run / 26 % 26) + char('A' + t.run % 26), t.n);
            const bool must = ending || (t.run == run && token_now - t.n > 300);  // end it now
            if (t.first) {
                const int x = roll(100);
                if (x < 15) { free_(o, o.live); say(rejected(tok), {o.run, o.s, 'J', 0}, &o); }
                else if (x < 25) { const long n = o.live; free_(o, n); say(accepted(tok, o.s, n, 'D'), {o.run, o.s, 'x', 0}, &o); }
                else { if (x < 35) free_(o, 1 + roll(int(o.live) - 1)); say(accepted(tok, o.s, o.live, 'L'), {o.run, o.s, 'x', 0}, &o); }
            } else {
                const long n = must || roll(2) ? o.live : 1 + roll(int(o.live));
                if (roll(2)) { o.live -= n; bought += u64(n); say(executed(tok, n, roll(2)), {o.run, o.s, 'E', n}, &o); if (seed % 4 == 0 && roll(200) == 0) say(broken(tok), {o.run, o.s, 'B', 0}, &o); }
                else { free_(o, n); say(canceled(tok, n, roll(2)), {o.run, o.s, 'x', 0}, &o); }
            }
            if (roll(12) == 0) { const int k = roll(4); say(k == 0 ? event() : k == 1 ? priority(tok) : k == 2 ? canceled(token("OTHER ", t.n), 50, false) : executed(token("OTHER ", t.n), 50, false), {-1, 0, k > 1 ? 'x' : char(0), 0}, nullptr); }
            if (o.live) plan(t.run, t.n, false, u64(roll(8) == 0 ? 5000 + roll(20000) : roll(5) ? roll(500) : roll(6000)));      // some live longer than the run
        }
    };

    // ---- the design's books against what the exchange has said.  All in front of ox_next has to be in them.  They may be ahead of it, by answers of the packets that are being booked, but not
    // ahead of the exchange
    auto book = [&](size_t i, long* p, unsigned& e) {
        const Said& x = said[i];
        if (x.what == 'E' && x.run == run) p[x.s] += x.n;
        if (x.what == 'B' && x.run == run) e |= 1u << x.s;
        if ((x.what == 'E' || x.what == 'B') && x.run >= 0 && x.run != run) e = 255;
    };
    auto same = [&] { if (b.d.pos_err != err) return false; for (int s = 0; s < N; s++) if (long(b.position(s)) != pos[s]) return false; return true; };
    auto books = [&] {
        compared++;
        const size_t next = b.d.ox_next;
        if (next > hist.size() || next < first) die("cycle %llu, run %d: %zu is next, the exchange has said %zu", (ull)b.cycle, run, next, hist.size() - 1);
        while (booked < next || !same()) {
            if (booked >= hist.size()) { std::string t; for (int s = 0; s < N; s++) t += " " + std::to_string(b.position(s)) + "/" + std::to_string(pos[s]); die("cycle %llu, run %d: position and warnings are those behind no message from %zu on, %zu is next: warnings %02x, at the end %02x, positions%s", (ull)b.cycle, run, first, next, unsigned(b.d.pos_err), err, t.c_str()); }
            book(booked++, pos, err);
        }
        u64 ahead = 0; for (size_t i = next; i < booked; i++) ahead += said[i].what != 0;
        most_ahead = std::max(most_ahead, ahead);
    };

    // ---- the way back
    size_t cursor = 1; u64 asked = 0, damaged = 0, gone_ = 0; int loss = 5, rtt = 0; bool quiet = false, whole = false;       // whole: the next packet takes all that fits
    auto line = [&] {
        if (!b.back.q.empty() || quiet) return;
        const size_t end = hist.size(); size_t a;
        if (roll(2000) == 0) { static constexpr int L[] = {0, 2, 10, 40}; loss = L[roll(4)]; }
        if (rtt) rtt--;
        if (b.d.ox_gap && !rtt && !b.d.rst) { a = b.d.ox_next; asked++; rtt = roll(300); }                 // the host has asked for what is missing
        else if (cursor < end) a = cursor;
        else if (roll(200) == 0) a = roll(2) ? end : end - size_t(roll(int(std::min<size_t>(end, 80))));   // heartbeat or repeat
        else return;
        std::vector<Bytes> ms; size_t room = 1465, most = size_t(roll(3) && !b.d.ox_gap && !whole ? 1 + roll(4) : 200);
        for (size_t i = a; i < end && ms.size() < most && hist[i].size() + 2 <= room; i++) { room -= hist[i].size() + 2; ms.push_back(hist[i]); }
        cursor = std::max(cursor, a + ms.size());
        const int x = roll(100), space = roll(2) ? 1 : 1 + roll(30);
        if (x < loss) { gone_++; return; }
        Bytes f = ufo('S', uint32_t(a), ms);
        const bool bad = x < 2 * loss;
        if (bad) {                                                               // some bits or the end are wrong, or only the checksum is
            damaged++;
            const int k = roll(4);
            if (k == 0) f.resize(size_t(1 + roll(int(f.size()))));
            else if (k < 3) for (int n = 1 + roll(3); n--;) f[size_t(roll(k == 1 ? 60 : int(f.size())))] ^= uint8_t(1 << roll(8));
        }
        b.back.q.push_back({f, bad, 0, space});
    };

    // ---- the wire to the exchange
    bool kills_[3] = {false, false, false};
    Bytes cur; bool open = false; int cur_s = 0; unsigned cur_ep = 0;
    auto net = [&] {
        if (b.d.rst) { exchange(); line(); return; }                             // the MAC is reset as well (docs/AUDIT.md, finding 20)
        if (kills_[1] && !wait.empty()) { dead += wait.size(); purged = wait.back().at; wait.clear(); }     // what has not begun by now must never begin: see ../send/send.cpp
        const bool v = b.d.m_tvalid, r = b.d.m_tready;
        if (v && !open) {
            open = true; cur.clear();
            if (wait.empty()) die("cycle %llu, run %d: a frame begins and no order waits", (ull)b.cycle, run);
            cur_s = wait.front().s; cur_ep = wait.front().epoch; wait.pop_front();
        }
        if (v && r) {
            for (int i = 0; i < 8; i++) if (b.d.m_tkeep >> i & 1) cur.push_back(uint8_t(b.d.m_tdata >> 8 * i));
            if (b.d.m_tlast) {
                open = false; frames++;
                if (cur.size() != 91) die("cycle %llu, run %d: a frame of %zu bytes", (ull)b.cycle, run, cur.size());
                const unsigned n = unsigned(std::strtoul(std::string(cur.begin() + 49, cur.begin() + 57).c_str(), nullptr, 16));
                if (std::string(cur.begin() + 43, cur.begin() + 49) != b.tok || n <= token_now || long(get(cur, 58, 4)) != QTY || std::string(cur.begin() + 62, cur.begin() + 70) != name(cur_s))
                    die("cycle %llu, run %d: an order that nobody has decided leaves, number %u behind %u", (ull)b.cycle, run, n, token_now);
                skipped += n - token_now - 1; token_now = n;
                if (skipped > dead) die("cycle %llu, run %d: order %u leaves, but only %llu were discarded", (ull)b.cycle, run, n, (ull)dead);
                Order o; o.run = run; o.s = cur_s; o.epoch = cur_ep; ord[{run, n}] = o; open_list.push_back(n);
                plan(run, n, true, u64(roll(3) ? roll(60) : roll(900)));
            }
        }
        kills_[1] = kills_[0]; kills_[0] = b.d.risk_kill;
        for (Due& x : dues) { if (x.nr >= b.d.ox_next) break; if (!x.at) x.at = b.cycle; }
        while (!dues.empty() && dues.front().at && b.cycle > dues.front().at + LATE) {         // booked with ox_next; the rest is the way into the book
            const Due x = dues.front(); dues.pop_front();
            if (x.epoch == epoch[x.s] && !zero[x.s]) due[x.s] -= x.n;
        }
        exchange(); line();
    };

    // ---- MAC, kill switch, clears
    auto age = [&] {                                                             // how far back is the oldest order of this run whose answers have not all arrived?
        std::erase_if(open_list, [&](unsigned n) { const Order& o = ord.at({run, n}); return !o.live && o.last < b.d.ox_next; });
        return open_list.empty() ? 0 : token_now - open_list.front();
    };
    int aim = -1, aim_s = 0;                                                     // cycles until a clear of the stock that the last message of a packet was about
    int pace = 100, kill_left = 0, kill_rate = 0, clear_rate = 5, high = 0, rest = 0; u64 clears = 0, kills = 0; bool calm = false;
    auto drive = [&] {
        b.hole = !calm && holes && roll(100) < holes;
        if (roll(1500) == 0) { static constexpr int P[] = {0, 30, 83, 100, 100, 100}; pace = P[roll(6)]; }
        if (roll(4000) == 0) { static constexpr int K[] = {0, 0, 0, 1}; kill_rate = K[roll(4)]; }
        if (roll(3000) == 0) { static constexpr int C[] = {1, 5, 30}; clear_rate = C[roll(3)]; }
        b.d.m_tready = calm || roll(100) < pace;
        if (kill_left) kill_left--; else if (!calm && roll(1000) < kill_rate) { kill_left = 20 + roll(60); kills++; }
        b.d.risk_kill = kill_left > 0;
        if (high) { if (!--high) { b.d.risk_exp_clr = 0; rest = seed % 2 || roll(6) ? 4 + roll(20) : roll(8000); } }
        else if (rest && aim) rest--;
        else if (!calm && (!aim || roll(1000) < clear_rate)) { b.d.risk_exp_clr = uint8_t(!aim ? 1u << aim_s : roll(3) ? 1u << roll(N) : unsigned(roll(256))); clears++; high = 2 + roll(6); }
        if (aim >= 0) aim--;
        const size_t left = b.in[0].q.size();
        b.step(core, net);
        if (left && b.in[0].q.empty() && !high && rest < 20 && roll(4) == 0) aim = roll(20);
        if (!b.d.rst && b.cycle % 256 == 0) books();
    };

    // ---- the two receive lines.  Every packet comes intact on one of them at least, and none loses 128 messages in a row (findings 16 to 19 are another matter)
    u64 number = 1, ref_ = 1, ref[N] = {}, wire = 0, msgs = 0, once[2] = {}; int row[2] = {0, 0}; long skew = 0; int drop = 0;
    auto packet_ = [&](int size) {
        std::vector<Bytes> ms;
        for (int n = size; n--;) { const int s = roll(N); if (ref[s]) { ms.push_back(gone(ref[s])); ref[s] = 0; } else { ref[s] = ref_++; ms.push_back(add(ref[s], s)); expect.push_back(s); } aim_s = s; }
        const Bytes f = packet(number, ms); number += ms.size(); msgs += ms.size();
        if (!AB) { b.in[0].q.push_back({f, false, 0, 1 + roll(3)}); return; }
        wire = std::max(wire, b.ps);
        int miss = roll(100) < drop ? roll(2) : -1;
        if (miss >= 0 && row[miss] + size > 100) miss = -1;
        for (int l = 0; l < 2; l++) {
            const u64 at = wire + u64(l == (skew > 0) ? std::labs(skew) : 0);
            if (l != miss) { row[l] = 0; b.in[l].q.push_back({f, false, at, 3}); continue; }
            row[l] += size; once[1 - l] += u64(size);
            if (roll(2)) { Bytes g = f; if (roll(2)) g[size_t(roll(int(g.size())))] ^= uint8_t(1 << roll(8)); b.in[l].q.push_back({g, true, at, 3}); }
        }
        wire += u64((f.size() + 7) / 8 + 4 + size_t(roll(4))) * 6402;
    };

    // ---- the end of a run
    auto settle = [&] {                                                          // nothing new comes, the exchange ends every order and every answer arrives
        calm = true; kill_left = 0;
        if (AB && closing) for (auto& l : b.in) l.q.push_back({packet(number, {}), false, wire + u64(std::labs(skew)), 3});
        for (int i = 0; i < 6000; i++) drive();
        ending = true; loss = 0; for (int i = 0; i < 4000; i++) { loss = 0; drive(); }
        for (int i = 0; i < 400000 && (b.d.ox_next != hist.size() || cursor < hist.size() || !b.back.q.empty()); i++) { loss = 0; drive(); }
        quiet = true; for (int i = 0; i < 800; i++) drive();
        if (!wait.empty() || open || !todo.empty() || !expect.empty() || !b.in[0].q.empty() || !b.in[1].q.empty()) die("run %d, at the end: %zu orders wait, %zu answers are due, %zu offers brought no decision", run, wait.size(), todo.size(), expect.size());
        if (b.d.ox_next != hist.size() || b.d.ox_gap) die("run %d, at the end: number %u of %zu is next, gap %u", run, b.d.ox_next, hist.size(), unsigned(b.d.ox_gap));
        books();
        if (b.d.cnt_ord != orders || b.d.cnt_rej != refused || b.d.cnt_ovf != lost || b.d.cnt_kill != dead || orders != frames + dead + lost || b.d.cnt_drop || b.d.cnt_gap || b.d.cnt_ab_lost)
            die("run %d: counters: %u orders of %llu, %u refused of %llu, %u lost of %llu, %u discarded of %llu, %llu frames, drop %u gap %u lines %llu", run, b.d.cnt_ord, (ull)orders, b.d.cnt_rej, (ull)refused, b.d.cnt_ovf, (ull)lost, b.d.cnt_kill, (ull)dead,
                (ull)frames, b.d.cnt_drop, b.d.cnt_gap, (ull)b.d.cnt_ab_lost);
        if (AB && b.d.cnt_ab_use_a + b.d.cnt_ab_use_b != number - 1) die("run %d: %u messages of line A and %u of line B used, %llu sent", run, b.d.cnt_ab_use_a, b.d.cnt_ab_use_b, (ull)(number - 1));
        u64 unk = 0, rej = 0, brk = 0;
        for (size_t i = first; i < hist.size(); i++) { const Said& x = said[i]; unk += x.what && x.run != run; rej += x.run == run && x.what == 'J'; brk += x.run == run && x.what == 'B'; }
        if (b.d.cnt_ox_msg != hist.size() - first || b.d.cnt_ox_unk != unk || b.d.cnt_ox_rej != rej || b.d.cnt_ox_brk != brk)
            die("run %d: counters of the answers: %u messages of %zu, %u unknown of %llu, %u refused of %llu, %u broken of %llu", run, b.d.cnt_ox_msg, hist.size() - first, b.d.cnt_ox_unk, (ull)unk, b.d.cnt_ox_rej, (ull)rej, b.d.cnt_ox_brk, (ull)brk);
        for (int s = 0; s < N; s++) {
            if (long(b.exposure(s)) != truth[s]) die("run %d: stock %d: every answer is there, the gate counts %u shares, and %ld are at risk", run, s, b.exposure(s), truth[s]);
            if (b.open(s)) die("run %d: stock %d: nothing is open, pos_open says %u", run, s, b.open(s));
        }
        calm = ending = quiet = false; loss = 5;
    };
    u64 resets = 0, settled = 0, busy_resets = 0, tails = 0;
    auto close = [&] {                                                           // the host notes position and warnings: this is what the run leaves behind
        books();
        for (int s = 0; s < N; s++) in_books += b.position(s);
        u64 twice = 0;
        for (size_t i = first; i < b.d.ox_next; i++) if (said[i].what == 'E' && said[i].run >= 0 && said[i].run != run) old_flagged += u64(said[i].n);
        for (size_t i = b.d.ox_next; i < booked; i++) if (said[i].what == 'E' && said[i].run == run) twice += u64(said[i].n);     // booked, and the host will ask for it again: the warning behind the reset says so
        in_books -= twice; again += twice; again_resets += twice != 0;
        a_orders += orders; a_frames += frames; a_dead += dead; a_lost += lost; a_refused += refused;
    };
    auto restart = [&] {
        resets++; busy_resets += !wait.empty() || open || !expect.empty();
        close();
        cut_frames += open; cut_orders += wait.size();
        first = booked = b.d.ox_next; b.d.cfg_ox_first = b.d.ox_next; run++; b.prefix(run);
        std::fill(pos, pos + N, 0); err = 0;
        b.d.rst = 1;
        for (auto& l : b.in) while (l.q.size() > (l.pos ? 1u : 0u)) l.q.pop_back();                       // a packet that has begun goes on to its end, also behind the reset; its first beat comes during it
        for (int i = 4 + roll(roll(2) ? 4 : 40); i--;) drive();                  // three periods of the slowest clock are 3.75 cycles
        for (auto& l : b.in) tails += l.pos != 0;
        b.d.rst = 0;
        wait.clear(); open = false; cur.clear(); open_list.clear(); expect.clear(); dues.clear(); purged = NEVER; token_now = 0;
        for (int s = 0; s < N; s++) { truth[s] = add_[s] = due[s] = 0; zero[s] = false; epoch[s] = 0; early[s] = 0; ref[s] = 0; for (uint32_t& x : recent[s]) x = 0; }
        orders = frames = dead = lost = refused = skipped = 0;
        number = 1; wire = 0; row[0] = row[1] = 0; aim = -1;
        for (int i = 0; !b.d.o_ready || i < 8; i++) { if (i > 20000) die("run %d: the design never gets ready", run); drive(); }
    };

    // A reset while the fills of one packet are being booked is rare by chance: hold the answers back for a while, let them come in one packet, and reset within the time that booking them takes
    auto aimed = [&] {
        const auto clean = [&] { loss = 0; drive(); };
        for (int n = 0; n < 5000 && b.d.ox_gap; n++) clean();                    // with a gap open the packet would not be used
        quiet = true; for (int n = 300 + roll(600); n--;) clean();
        quiet = false; whole = true;
        for (int n = 0; n < 3000 && b.back.q.empty(); n++) clean();
        while (!b.back.q.empty()) clean();
        whole = false;
        if (roll(4)) packet_(20 + roll(40));                                     // and the feed goes on, so that this reset also hits packets and frames
        for (int n = roll(100); n--;) clean();
        loss = 5;
    };

    bool dense = false; u64 paused = 0;
    for (int p = 0; p < packets; p++) {
        for (u64 n = 0; age() > 700; n++, paused++) { if (n > 2'000'000) die("the answers do not get through any more: number %u is next", b.d.ox_next); drive(); }                    // the design remembers 1,024 orders
        if (roll(100) == 0) dense = !dense;
        if (roll(60) == 0) { skew = (roll(201) - 100) * 6400L; static constexpr int D[] = {0, 5, 30, 80}; drop = D[roll(4)]; }
        packet_(dense ? 60 : 1 + roll(roll(3) ? 6 : 40));
        const size_t deep = roll(3) ? 0 : 3;
        while (b.in[0].q.size() > deep || b.in[1].q.size() > deep) drive();
        for (int n = roll(3) ? 0 : roll(roll(8) ? 100 : 2000); n--;) drive();
        if (roll(per_run) == 0) { if (roll(3) == 0) { settle(); settled++; } else if (roll(3) == 0) aimed(); else { if (roll(2)) packet_(20 + roll(40)); for (int n = roll(200); n--;) drive(); } restart(); }
    }
    settle(); settled++;
    close();
    if (bought != in_books + old_flagged) die("the exchange has sold %llu shares: %llu in a position, %llu reported behind a reset", (ull)bought, (ull)in_books, (ull)old_flagged);
    std::printf("RESULT messages=%llu orders=%llu frames=%llu discarded=%llu lost=%llu refused=%llu full=%llu answers=%zu bought=%llu in_books=%llu old_flagged=%llu again=%llu again_resets=%llu most_ahead=%llu late=%llu "
                "resets=%llu settled=%llu busy_resets=%llu tails=%llu cut_frames=%llu cut_orders=%llu clears=%llu kills=%llu gone=%llu damaged=%llu asked=%llu only_a=%llu only_b=%llu compared=%llu paused=%llu strict=%llu cycles=%llu\n",
                (ull)msgs, (ull)a_orders, (ull)a_frames, (ull)a_dead, (ull)a_lost, (ull)a_refused, (ull)a_full, hist.size() - 1, (ull)bought, (ull)in_books, (ull)old_flagged, (ull)again, (ull)again_resets, (ull)most_ahead, (ull)late,
                (ull)resets, (ull)settled, (ull)busy_resets, (ull)tails, (ull)cut_frames, (ull)cut_orders, (ull)clears, (ull)kills, (ull)gone_, (ull)damaged, (ull)asked, (ull)once[0], (ull)once[1], (ull)compared, (ull)paused, (ull)strict, (ull)b.cycle);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string w = argc > 1 ? argv[1] : "";
    if (w == "cut" && argc == 4) return do_cut(std::atoi(argv[2]), std::atoi(argv[3]));
    if (w == "random" && (argc == 4 || argc == 5)) return do_random(std::strtoull(argv[2], nullptr, 10), std::atoi(argv[3]), argc == 5 && std::atoi(argv[4]));
    std::fprintf(stderr, "see the head of restart.cpp\n");
    return 2;
}
