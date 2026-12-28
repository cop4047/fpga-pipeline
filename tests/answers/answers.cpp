// The way back from the exchange: position, open shares and the exposure of the risk gate.  The exchange is written from Nasdaq's "O*U*C*H Version 4.2", section 3, and "UFO (UDP for Orders)
// Version 1.0", section 2; what the design promises about it is in the heads of rtl/mdp_order_track.sv and rtl/mdp_ouch_rx.sv and at the ports of rtl/mdp_itch_top.sv.
//
//   answers random <seed> <packets>    orders, a MAC that is not always ready, a kill switch, full queues, clears; an exchange that answers every order that leaves; a line back that loses, repeats and damages
//   answers wrap <clears> <orders>     order 1 stays open at the exchange, the host clears the exposure <clears> times, <orders> more orders use up the limit of 300 shares; then order 1 is cancelled
//   answers kill <orders> <kill>       the MAC stands still while <orders> orders are decided, then the kill switch (1) or nothing (0); the exchange cancels every order that it gets
//   answers reset <reset>              order 1 is accepted, then a reset with a new prefix (1) or nothing (0); then the exchange fills order 1
//   answers far <ahead>                a heartbeat with a number that is <ahead> too high, then every message of the exchange arrives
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

#include "Vanswers_top.h"
#include "verilated.h"

namespace {
using Bytes = std::vector<uint8_t>;
using u64 = uint64_t;
using ull = unsigned long long;
constexpr int N = 8;
constexpr u64 LATE = 40;                                                         // cycles behind ox_next until a release has to count in the book, also at the slowest core clock
constexpr long QTY = 100;
constexpr unsigned RING = 1024;                                                  // orders that the design says it remembers
constexpr unsigned LAST = 8191;                                                  // from a stock's clear with this number on, the design promises to give nothing back until a reset: too strict, never too loose (docs/ITCH50.md)
constexpr u64 NET = 6400, CORE = TWO ? 5000 : 6400;                              // ps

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
    Vanswers_top d{&ctx};
    struct Line { Bytes f; bool bad; int gap; };
    std::deque<Line> q, back;                                                    // the feed and the way back
    size_t pos = 0, bpos = 0; int gap = 0, bgap = 0; bool hole = false;          // hole: no beat in this cycle, in the middle of a packet
    u64 t_net = NET, t_core = CORE / 2, cycle = 0;
    std::vector<Bytes> hist{Bytes()};                                            // what the exchange has said, number 1 first
    u64 number = 1, ref = 1;
    std::string tok = "DAY-1 ";
    static uint32_t at(const uint32_t* p, int s) { return p[s]; }
    void prefix(const std::string& p) { tok = p; u64 v = 0; for (char c : p) v = v << 8 | uint8_t(c); d.cfg_tok_prefix = v; }
    template <class C, class E> void step(C&& core, E&& net) {                   // one cycle of the network clock.  net() and core() look at what is stable in front of their edge
        for (bool done = false; !done;) {
            const bool k = !TWO || t_core < t_net, n = !TWO || !k;
            if (n) feed();
            d.eval();
            if (k) core();
            if (n) net();
            if (n) d.clk = 1;
            if (k) d.clk_core = 1;
            d.eval();
            if (n) { d.clk = 0; t_net += NET; cycle++; done = true; shift(q, pos, gap, d.s_tvalid); shift(back, bpos, bgap, d.ox_tvalid); }
            if (k) { d.clk_core = 0; t_core += CORE; }
            d.eval();
        }
    }
    void idle(int n) { while (n--) step([] {}, [] {}); }
    void feed() {
        d.s_tvalid = d.s_tlast = d.s_tkeep = 0; d.s_tdata = 0; d.ox_tvalid = d.ox_tlast = d.ox_tuser = d.ox_tkeep = 0; d.ox_tdata = 0;
        auto beat = [](const Line& l, size_t p, auto& data, auto& keep, auto& valid, auto& last) {
            const size_t n = std::min<size_t>(8, l.f.size() - p); u64 v = 0; std::memcpy(&v, &l.f[p], n);
            data = v; keep = uint8_t((1u << n) - 1); valid = 1; last = p + n == l.f.size();
        };
        if (!q.empty() && !gap) beat(q.front(), pos, d.s_tdata, d.s_tkeep, d.s_tvalid, d.s_tlast);
        if (!back.empty() && !bgap && !hole) { beat(back.front(), bpos, d.ox_tdata, d.ox_tkeep, d.ox_tvalid, d.ox_tlast); d.ox_tuser = d.ox_tlast && back.front().bad; }
    }
    static void shift(std::deque<Line>& l, size_t& p, int& g, bool sent) {              // sent: a beat was there in this cycle; net() may have added a packet since
        if (g > 0) { g--; return; }
        if (l.empty() || !sent) return;
        p += 8;
        if (p >= l.front().f.size()) { g = l.front().gap; l.pop_front(); p = 0; }
    }
    void reset(int n) { d.rst = 1; idle(n); d.rst = 0; }
    void ready() { for (int i = 0; i < 20000 && !d.o_ready; i++) idle(1); if (!d.o_ready) die("the design never gets ready"); idle(1100); }
    Bench() {
        for (int s = 0; s < N; s++) { u64 w = 0; for (char c : name(s)) w = w << 8 | uint8_t(c); d.cfg_watch[2 * s] = uint32_t(w); d.cfg_watch[2 * s + 1] = uint32_t(w >> 32); }
        d.m_tready = 1; prefix("DAY-1 "); d.cfg_max_exp = ~0u; d.cfg_ox_first = 1;
        d.rst = 0; d.eval();
        reset(16);
    }
    uint32_t exposure(int s) { return at(&d.o_exp[0], s); }
    uint32_t position(int s) { return at(&d.pos_shares[0], s); }
    uint32_t open(int s) { return at(&d.pos_open[0], s); }
};

// ---------------------------------------------------------------------------------------------------------------- directed cases
struct Desk : Bench {
    int sent = 0, refused = 0, frames = 0;
    std::vector<unsigned> toks; std::vector<int> stocks; Bytes cur;
    void run(int n) {
        while (n--) step([&] { sent += d.o_ord; refused += d.o_rej; }, [&] {
            if (!(d.m_tvalid && d.m_tready)) return;
            for (int i = 0; i < 8; i++) if (d.m_tkeep >> i & 1) cur.push_back(uint8_t(d.m_tdata >> 8 * i));
            if (!d.m_tlast) return;
            if (cur.size() != 91) die("a frame of %zu bytes", cur.size());
            toks.push_back(unsigned(std::strtoul(std::string(cur.begin() + 49, cur.begin() + 57).c_str(), nullptr, 16)));
            stocks.push_back(cur[42 + 20 + 7] - '0'); frames++; cur.clear();
        });
    }
    bool offer(int s, int wait = 120) {                                          // an offer comes and goes: one rise of the condition.  Has an order been sent?
        const int was = sent;
        q.push_back({packet(number, {add(ref, s), gone(ref)}), false, 1}); number += 2; ref++;
        run(wait);
        return sent > was;
    }
    void say(const std::vector<Bytes>& ms) { back.push_back({ufo('S', uint32_t(hist.size()), ms), false, 1}); hist.insert(hist.end(), ms.begin(), ms.end()); run(200); }
    void clear(int mask) { d.risk_exp_clr = uint8_t(mask); run(4); d.risk_exp_clr = 0; run(16); }
};

int do_wrap(int clears, int orders) {
    Desk b; b.d.cfg_max_exp = 300; b.ready();
    if (!b.offer(0) || b.toks != std::vector<unsigned>{1}) die("order 1 does not leave");
    b.say({accepted(token(b.tok, 1), 0, QTY, 'L')});
    for (int i = 0; i < clears; i++) b.clear(1);
    int since = 0;
    for (int i = 0; i < orders; i++) since += b.offer(0);
    const uint32_t before = b.exposure(0);
    b.say({canceled(token(b.tok, 1), QTY, false)});
    const uint32_t after = b.exposure(0);
    int more = 0;
    for (int i = 0; i < 6; i++) more += b.offer(0);
    std::printf("RESULT clears=%d since=%d before=%u after=%u more=%d limit=300 shares_since_clear=%d open=%u pos_err=%u\n", clears, since, before, after, more, int(QTY) * (since + more), b.open(0), unsigned(b.d.pos_err));
    return 0;
}

int do_kill(int orders, bool kill) {
    Desk b; b.ready();
    b.d.m_tready = 0;
    for (int i = 0; i < orders; i++) b.offer(i % N);
    if (kill) { b.d.risk_kill = 1; b.run(200); b.d.risk_kill = 0; b.run(50); }
    b.d.m_tready = 1; b.run(200 + 12 * orders);
    std::vector<Bytes> ms;
    for (size_t i = 0; i < b.toks.size(); i++) ms.push_back(canceled(token(b.tok, b.toks[i]), QTY, false));
    if (!ms.empty()) b.say(ms);
    b.clear(255); b.run(100);
    long open = 0, exposure = 0, pos = 0; for (int s = 0; s < N; s++) { open += b.open(s); exposure += b.exposure(s); pos += b.position(s); }
    std::printf("RESULT decided=%d left=%d cancelled=%zu cnt_kill=%u open=%ld position=%ld exposure=%ld pos_err=%u unk=%u\n", b.sent, b.frames, ms.size(), b.d.cnt_kill, open, pos, exposure, unsigned(b.d.pos_err), b.d.cnt_ox_unk);
    return 0;
}

int do_reset(bool reset) {
    Desk b; b.ready();
    b.offer(0);
    b.say({accepted(token("DAY-1 ", 1), 0, QTY, 'L')});
    if (reset) { b.d.cfg_ox_first = b.d.ox_next; b.reset(16); b.prefix("DAY-2 "); b.ready(); b.number = 1; }
    b.say({executed(token("DAY-1 ", 1), QTY, false)});
    std::printf("RESULT left=%d filled=%ld position=%u open=%u pos_err=%u unk=%u msg=%u gap=%u next=%u\n", b.frames, QTY, b.position(0), b.open(0), unsigned(b.d.pos_err), b.d.cnt_ox_unk, b.d.cnt_ox_msg, unsigned(b.d.ox_gap), b.d.ox_next);
    return 0;
}

int do_far(unsigned ahead) {
    Desk b; b.ready();
    b.offer(0);
    b.say({accepted(token(b.tok, 1), 0, QTY, 'L')});
    b.back.push_back({ufo('S', uint32_t(b.hist.size()) + ahead, {}), false, 1}); b.run(200);
    const unsigned first = b.d.ox_gap;
    for (int i = 0; i < 20; i++) b.say({event()});
    b.say({executed(token(b.tok, 1), QTY, false)});
    b.back.push_back({ufo('S', uint32_t(b.hist.size()), {}), false, 1}); b.run(200);
    std::printf("RESULT ahead=%u gap_at_once=%u said=%zu next=%u position=%u gap=%u\n", ahead, first, b.hist.size() - 1, b.d.ox_next, b.position(0), unsigned(b.d.ox_gap));
    return 0;
}

// ---------------------------------------------------------------------------------------------------------------- random traffic
struct Order { bool met = false; int s = 0; unsigned epoch = 0; long live = QTY; size_t last = 0; };   // last: number of the exchange's last message about it

int do_random(u64 seed, int packets) {
    std::mt19937_64 rng(seed);
    auto roll = [&](int n) { return int(rng() % u64(n)); };
    Bench b;
    const long limit = QTY * (2 + roll(12)) + 50 * roll(2);
    b.d.cfg_max_exp = uint32_t(limit);
    const bool old = seed % 4 == 0;                                              // orders that live longer than the design remembers them
    const bool breaks = seed % 3 == 0;                                           // broken trades
    const int holes = seed % 5 == 0 ? 20 : 0;                                    // % of cycles without a beat in the middle of a packet
    b.ready();

    struct Wait { int s; unsigned epoch; u64 at; bool met; };                    // met: decided in the very cycle of a clear
    std::deque<Wait> wait;                                                       // decided and not yet begun
    std::map<unsigned, Order> ord;                                               // by number, those that have begun to leave
    std::vector<unsigned> open_list;                                             // numbers whose last answer has not arrived
    long truth[N] = {}, fills[N] = {}, add_[N] = {}, due[N] = {};                 // due: freed at the exchange, and the design need not know yet
    struct Due { size_t nr; int s; unsigned epoch; long n; u64 at; };
    u64 met = 0;                                                                 // releases that count, of orders decided in the cycle of a clear
    std::deque<Due> dues;                                                        // at: the cycle in which its message has been taken
    bool zero[N] = {}, broke[N] = {};
    unsigned epoch[N] = {}, rises[N] = {};
    uint32_t recent[N][5] = {}; unsigned early[N] = {}; u64 strict = 0;          // early, bit i: i cycles ago an order and a release met, and without the release there was no room
    u64 cores = 0, orders = 0, frames = 0, dead = 0, lost = 0, refused = 0, full_exp = 0, purged = 0, busy = 0, skipped = 0, loose = 0;
    unsigned token_now = 0;                                                      // number of the last order that has begun
    u64 said_unk = 0, said_rej = 0, said_brk = 0, fill_n = 0, freed = 0, late = 0, aged = 0, capped = 0;      // capped: freed at the exchange, and the design keeps counting them, see LAST

    auto core = [&] {
        cores++;
        for (int s = 0; s < N; s++) {                                            // what the edge before this cycle has done
            const long full_ = (zero[s] ? 0 : long(recent[s][0])) + add_[s];     // the exposure without a release that came in the same cycle: the gate sees that one a cycle later (comment in mdp_itch_book.sv)
            if (zero[s]) truth[s] = due[s] = 0;
            truth[s] += add_[s]; zero[s] = false; add_[s] = 0;
            const long x = b.exposure(s);
            if (x < truth[s]) die("cycle %llu: stock %d: the gate counts %ld shares, %ld are at risk", (ull)b.cycle, s, x, truth[s]);
            if (x > limit) die("cycle %llu: stock %d: the gate counts %ld shares, the limit is %ld", (ull)b.cycle, s, x, limit);
            if (!old && x > truth[s] + due[s]) die("cycle %llu: stock %d: the gate counts %ld shares, %ld are at risk, and the answers for only %ld are on their way", (ull)b.cycle, s, x, truth[s], due[s]);
            loose += x > truth[s];
            for (int i = 4; i; i--) recent[s][i] = recent[s][i - 1];
            recent[s][0] = uint32_t(x); early[s] = early[s] << 1 | (full_ > x && full_ + QTY > limit);
            if (b.d.o_clr >> s & 1) { zero[s] = true; epoch[s]++; }
        }
        if (b.d.o_lost) {                                                        // as in ../send/send.cpp
            size_t i = wait.size();
            while (i && wait[i - 1].at != cores - 1) i--;
            if (i) wait.erase(wait.begin() + long(i) - 1);
            else if (TWO && purged == cores - 1) dead--;
            else die("an order is lost, but none was decided in the cycle before");
            lost++;
        }
        if (b.d.o_ord) { const int s = b.d.o_sym; add_[s] = QTY; wait.push_back({s, epoch[s], cores, bool(b.d.o_clr >> s & 1)}); orders++; }
        if (b.d.o_rej) {
            refused++;
            if (b.d.o_why & 4) {
                full_exp++;
                const long x = *std::max_element(recent[b.d.o_rsym], recent[b.d.o_rsym] + 5);
                if (x + QTY <= limit && early[b.d.o_rsym] & 2) strict++;         // decided in the one cycle in which the release did not count yet
                else if (x + QTY <= limit) die("cycle %llu: stock %d is refused for its exposure, but the last 5 cycles never had more than %ld of %ld", (ull)b.cycle, int(b.d.o_rsym), x, limit);
            }
        }
    };

    // ---- the exchange
    struct Todo { u64 at; unsigned n; bool first; };
    auto later = [](const Todo& a, const Todo& c) { return a.at > c.at; };
    std::vector<Todo> todo;
    auto plan = [&](unsigned n, bool first, u64 wait_) { todo.push_back({b.cycle + wait_, n, first}); std::push_heap(todo.begin(), todo.end(), later); };
    bool ending = false;
    auto free_ = [&](Order& o, long n) { o.live -= n; freed += u64(n); if (o.epoch >= LAST) capped += u64(n); else if (o.epoch == epoch[o.s]) { if (!zero[o.s]) { met += o.met; truth[o.s] -= n; due[o.s] += n; dues.push_back({b.hist.size(), o.s, o.epoch, n, 0}); } } else late++; };     // its message is the next one
    auto say = [&](const Bytes& m, Order* o) { b.hist.push_back(m); if (o) o->last = b.hist.size() - 1; };
    auto exchange = [&] {
        while (!todo.empty() && (todo.front().at <= b.cycle || (ending && !todo.front().first))) {
            const Todo t = todo.front(); std::pop_heap(todo.begin(), todo.end(), later); todo.pop_back();
            Order& o = ord.at(t.n); const std::string tok = token(b.tok, t.n);
            const bool must = ending || (!old && token_now - t.n > 300);         // end it now
            if (t.first) {
                const int x = roll(100);
                if (x < 15) { free_(o, o.live); say(rejected(tok), &o); said_rej++; }
                else if (x < 25) { const long n = o.live; free_(o, n); say(accepted(tok, o.s, n, 'D'), &o); }
                else { if (x < 35) free_(o, 1 + roll(int(o.live) - 1)); say(accepted(tok, o.s, o.live, 'L'), &o); }
            } else {
                const long n = must || roll(2) ? o.live : 1 + roll(int(o.live));
                if (roll(3) == 0) { o.live -= n; fills[o.s] += n; say(executed(tok, n, roll(2)), &o); fill_n++; if (breaks && roll(40) == 0) { say(broken(tok), &o); broke[o.s] = true; said_brk++; } }
                else { free_(o, n); say(canceled(tok, n, roll(2)), &o); }
                aged += token_now - t.n > RING;
            }
            if (roll(12) == 0) { const int k = roll(4); say(k == 0 ? event() : k == 1 ? priority(tok) : k == 2 ? canceled(token("OTHER ", t.n), 50, false) : executed(token("OTHER ", t.n), 50, false), nullptr); said_unk += k > 1; }
            if (o.live) plan(t.n, false, u64(old && roll(3) == 0 ? 20000 + roll(20000) : roll(5) ? roll(500) : roll(6000)));
        }
    };

    // ---- the way back
    size_t cursor = 1; u64 asked = 0, damaged = 0, gone_ = 0, repeats = 0, beats = 0; int loss = 5; int rtt = 0; u64 intact = 0; bool quiet = false;
    auto line = [&] {
        if (!b.back.empty() || quiet) return;
        const size_t end = b.hist.size(); size_t a;
        if (roll(2000) == 0) { static constexpr int L[] = {0, 2, 10, 40}; loss = L[roll(4)]; }
        if (rtt) rtt--;
        if (b.d.ox_gap && !rtt) { a = b.d.ox_next; asked++; rtt = roll(300); }   // the host has asked for what is missing
        else if (cursor < end) a = cursor;
        else if (roll(200) == 0) { a = roll(2) ? end : end - size_t(roll(int(std::min<size_t>(end, 80)))); repeats++; beats += a == end; }      // heartbeat or repeat
        else return;
        std::vector<Bytes> ms; size_t room = 1465, most = size_t(roll(3) && !b.d.ox_gap ? 1 + roll(4) : 200);
        for (size_t i = a; i < end && ms.size() < most && b.hist[i].size() + 2 <= room; i++) { room -= b.hist[i].size() + 2; ms.push_back(b.hist[i]); }
        cursor = std::max(cursor, a + ms.size());
        const int x = roll(100), space = roll(2) ? 0 : roll(30);
        if (x < loss) { gone_++; return; }
        Bytes f = ufo('S', uint32_t(a), ms);
        const bool bad = x < 2 * loss;
        if (bad) {                                                               // some bits or the end are wrong, or only the checksum is
            damaged++;
            const int k = roll(4);
            if (k == 0) f.resize(size_t(1 + roll(int(f.size()))));
            else if (k < 3) for (int n = 1 + roll(3); n--;) f[size_t(roll(k == 1 ? 60 : int(f.size())))] ^= uint8_t(1 << roll(8));
        }
        intact += !bad;
        b.back.push_back({f, bad, space});
    };

    // ---- the wire to the exchange
    bool hist[3] = {false, false, false};
    Bytes cur; bool open = false, cur_met = false; int cur_s = 0; unsigned cur_ep = 0;
    auto net = [&] {
        if (hist[1] && !wait.empty()) { dead += wait.size(); purged = wait.back().at; wait.clear(); }          // what has not begun by now must never begin: see ../send/send.cpp
        const bool v = b.d.m_tvalid, r = b.d.m_tready;
        if (v && !open) {
            open = true; cur.clear();
            if (wait.empty()) die("cycle %llu: a frame begins and no order waits", (ull)b.cycle);
            cur_s = wait.front().s; cur_ep = wait.front().epoch; cur_met = wait.front().met; wait.pop_front();
        }
        if (open) busy = b.cycle;
        if (v && r) {
            for (int i = 0; i < 8; i++) if (b.d.m_tkeep >> i & 1) cur.push_back(uint8_t(b.d.m_tdata >> 8 * i));
            if (b.d.m_tlast) {
                open = false; frames++;
                const unsigned n = unsigned(std::strtoul(std::string(cur.begin() + 49, cur.begin() + 57).c_str(), nullptr, 16));
                if (cur.size() != 91 || std::string(cur.begin() + 43, cur.begin() + 49) != b.tok || n <= token_now || long(get(cur, 58, 4)) != QTY || std::string(cur.begin() + 62, cur.begin() + 70) != name(cur_s))
                    die("cycle %llu: an order that nobody has decided leaves", (ull)b.cycle);
                skipped += n - token_now - 1; token_now = n;
                Order o; o.met = cur_met; o.s = cur_s; o.epoch = cur_ep; ord[n] = o; open_list.push_back(n);
                plan(n, true, u64(roll(3) ? roll(60) : roll(900)));
            }
        }
        hist[1] = hist[0]; hist[0] = b.d.risk_kill;
        for (Due& x : dues) { if (x.nr >= b.d.ox_next) break; if (!x.at) x.at = b.cycle; }
        while (!dues.empty() && dues.front().at && b.cycle > dues.front().at + LATE) {         // booked with ox_next; the rest is the way into the book
            const Due x = dues.front(); dues.pop_front();
            if (x.epoch == epoch[x.s] && !zero[x.s]) due[x.s] -= x.n;
        }
        exchange(); line();
    };

    // ---- MAC, kill switch, clears
    auto age = [&] {                                                             // how far back is the oldest order whose answers have not all arrived?
        std::erase_if(open_list, [&](unsigned n) { const Order& o = ord.at(n); return !o.live && o.last < b.d.ox_next; });
        return open_list.empty() ? 0 : token_now - open_list.front();
    };
    int aim = -1, aim_s = 0;                                                     // cycles until a clear of the stock that the last message of a packet was about
    int pace = 100, kill_left = 0, kill_rate = 0, clear_rate = 5, high = 0, rest = 0; u64 clears = 0, kills = 0; unsigned most_open = 0;      // most_open: clears of a stock while one of its orders is open
    auto drive = [&] {
        b.hole = holes && roll(100) < holes;
        if (roll(1500) == 0) { static constexpr int P[] = {0, 30, 83, 100, 100, 100}; pace = P[roll(6)]; }
        if (roll(4000) == 0) { static constexpr int K[] = {0, 0, 0, 1}; kill_rate = K[roll(4)]; }
        if (roll(3000) == 0) { static constexpr int C[] = {1, 5, 30}; clear_rate = C[roll(3)]; }
        b.d.m_tready = roll(100) < pace;
        if (kill_left) kill_left--; else if (roll(1000) < kill_rate) { kill_left = 20 + roll(60); kills++; }
        b.d.risk_kill = kill_left > 0;
        if (high) { if (!--high) { b.d.risk_exp_clr = 0; rest = seed % 2 || roll(6) ? 4 + roll(20) : roll(8000); } }     // in every other run, now and then a long time without a clear, so that what is wrong has time to show
        else if (rest && aim) rest--;
        else if (!aim || roll(1000) < clear_rate) {
            unsigned mask = !aim ? 1u << aim_s : roll(3) ? 1u << roll(N) : unsigned(roll(256));
            age();
            for (unsigned n : open_list) { const Order& o = ord.at(n); most_open = std::max(most_open, epoch[o.s] - o.epoch); }
            for (int s = 0; s < N; s++) if (mask >> s & 1) { rises[s]++; clears++; }
            b.d.risk_exp_clr = uint8_t(mask); high = 2 + roll(6);
        }
        if (aim >= 0) aim--;
        const size_t left = b.q.size();
        b.step(core, net);
        if (left && b.q.empty() && !high && rest < 20 && roll(4) == 0) aim = roll(12);
    };
    u64 ref[N] = {}; bool dense = false; u64 msgs = 0;
    u64 paused = 0;
    for (int p = 0; p < packets; p++) {
        for (u64 n = 0; !old && age() > 700; n++, paused++) { if (n > 2'000'000) die("the answers do not get through any more: number %u is next", b.d.ox_next); drive(); }                       // the design remembers 1,024 orders: only the runs with `old` go beyond that
        if (roll(100) == 0) dense = !dense;
        std::vector<Bytes> ms;
        for (int n = dense ? 60 : 1 + roll(roll(3) ? 6 : 40); n--;) { const int s = roll(N); if (ref[s]) { ms.push_back(gone(ref[s])); ref[s] = 0; } else { ref[s] = b.ref++; ms.push_back(add(ref[s], s)); } aim_s = s; }
        msgs += ms.size();
        b.q.push_back({packet(b.number, ms), false, 1}); b.number += ms.size();
        while (!b.q.empty()) drive();
        for (int n = roll(3) ? 0 : roll(roll(8) ? 100 : 2000); n--;) drive();
    }
    pace = 100; kill_rate = clear_rate = 0; b.hole = false;
    auto calm = [&](int n) { for (int i = 0; i < n; i++) { b.hole = false; b.d.m_tready = 1; b.d.risk_kill = 0; b.d.risk_exp_clr = 0; b.step(core, net); } };
    calm(4000); ending = true; calm(4000); loss = 0;
    for (int i = 0; i < 400 && (b.d.ox_next != b.hist.size() || !b.back.empty()); i++) calm(1000);
    quiet = true; calm(800);

    // ---- everything has arrived
    if (!wait.empty() || open || !todo.empty()) die("at the end %zu orders wait and %zu answers are due", wait.size(), todo.size());
    if (b.d.ox_next != b.hist.size() || b.d.ox_gap) die("at the end number %u of %zu is next, gap %u", b.d.ox_next, b.hist.size(), unsigned(b.d.ox_gap));
    if (b.d.cnt_ord != orders || b.d.cnt_rej != refused || b.d.cnt_ovf != lost || b.d.cnt_kill != dead || orders != frames + dead + lost || b.d.cnt_drop) die("counters of the orders");
    if (b.d.cnt_ox_msg != b.hist.size() - 1 || b.d.cnt_ox_bad > damaged || b.d.cnt_ox_pkt + b.d.cnt_ox_ahead != intact)
        die("counters of the answers: %u messages of %zu, %u bad packets, %llu damaged, %u used and %u too early of %llu intact", b.d.cnt_ox_msg, b.hist.size() - 1, b.d.cnt_ox_bad, (ull)damaged, b.d.cnt_ox_pkt, b.d.cnt_ox_ahead, (ull)intact);
    const bool forgot = b.d.cnt_ox_unk != said_unk;                              // answers to orders that the design does not remember any more
    if (forgot && !old) die("%u answers about unknown orders, not %llu", b.d.cnt_ox_unk, (ull)said_unk);
    if (!forgot && (b.d.cnt_ox_rej != said_rej || b.d.cnt_ox_brk != said_brk)) die("counters of refusals and broken trades");
    long surplus = 0, stray = 0; int flagged = 0;
    for (int s = 0; s < N; s++) {
        const bool err = b.d.pos_err >> s & 1;
        if (epoch[s] != rises[s]) die("stock %d: %u clears, and %u have arrived", s, rises[s], epoch[s]);
        if (!err && long(b.position(s)) != fills[s]) die("stock %d: position %u without a warning, but %ld shares were bought", s, b.position(s), fills[s]);
        if (!err && broke[s]) die("stock %d: a broken trade without a warning", s);
        if (!forgot && err != broke[s]) die("stock %d: a warning about the position without a reason", s);
        if (!forgot && long(b.position(s)) != fills[s]) die("stock %d: position %u, but %ld shares were bought", s, b.position(s), fills[s]);
        if (!forgot && long(b.exposure(s)) != truth[s]) die("stock %d: every answer is there, the gate counts %u shares, and %ld are at risk", s, b.exposure(s), truth[s]);
        surplus += b.open(s); stray += long(b.exposure(s)) - truth[s]; flagged += err;
    }
    // Nothing is open at the exchange, and orders whose number was used and that never left do not count as open (docs/AUDIT.md, 23, fixed)
    if (!forgot && surplus) die("nothing is open, pos_open says %ld, and %llu numbers never left", surplus, (ull)skipped);
    std::printf("RESULT messages=%llu orders=%llu frames=%llu discarded=%llu lost=%llu refused=%llu full=%llu answers=%zu fills=%llu freed=%llu late=%llu broken=%llu clears=%llu most_clears=%u kills=%llu gone=%llu damaged=%llu asked=%llu repeats=%llu "
                "ahead=%u forgot=%d aged=%llu flagged=%d skipped=%llu most_open=%u stray=%ld loose=%llu paused=%llu met=%llu strict=%llu\n", (ull)msgs, (ull)orders, (ull)frames, (ull)dead, (ull)lost, (ull)refused, (ull)full_exp, b.hist.size() - 1, (ull)fill_n, (ull)freed, (ull)late,
                (ull)said_brk, (ull)clears, *std::max_element(epoch, epoch + N), (ull)kills, (ull)gone_, (ull)damaged, (ull)asked, (ull)repeats, b.d.cnt_ox_ahead, int(forgot), (ull)aged, flagged, (ull)skipped, most_open, stray, (ull)loose, (ull)paused, (ull)met, (ull)strict);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string w = argc > 1 ? argv[1] : "";
    auto n = [&](int i) { return std::atoi(argv[i]); };
    if (w == "random" && argc == 4) return do_random(std::strtoull(argv[2], nullptr, 10), n(3));
    if (w == "wrap" && argc == 4) return do_wrap(n(2), n(3));
    if (w == "kill" && argc == 4) return do_kill(n(2), n(3) != 0);
    if (w == "reset" && argc == 3) return do_reset(n(2) != 0);
    if (w == "far" && argc == 3) return do_far(unsigned(n(2)));
    std::fprintf(stderr, "see the head of answers.cpp\n");
    return 2;
}
