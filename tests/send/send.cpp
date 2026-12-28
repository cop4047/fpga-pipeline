// The way of an order to the MAC: queue, transmitter, TX FIFO, kill switch, reset.  The reference is written from docs/ITCH50.md and knows one sell and one buy order per stock.
//
//   send random <seed> <packets>              random orders, MAC, kill switch, halts, crossed books, a window per stock.  Every order that is decided has to leave whole, in order and once, or be
//                                             counted as lost or as discarded; none that was decided before a kill may begin on m_axis behind it
//   send reset <taken> <mac> <mac reset>      order 1; the design is reset when the MAC has taken <taken> beats of it; then orders 2 and 3 under a new token prefix.
//                                             mac 1: the open-source MAC, 0: a sink that takes every beat and ends a frame at tlast.  mac reset 1: the MAC is reset together with the design
//   send limits <seed> <packets> <core>       the same traffic with a limit on the exposure of every stock and clears of it in the middle.  <core>: period of the core clock in ps (two clocks only)
//   send clear <core> <width> <n>             n times: stock 0 has used up its limit, risk_exp_clr[0] is high for <width> network cycles, then an order is due.  How often is it refused all the same?
//   send kill <core> <width> <n>              n times: an order is due, and risk_kill is high for <width> network cycles around its decision.  How many orders decided before the end of the kill begin behind its start?
// The last line is RESULT with what was counted.  Exit code 1: a difference, printed.
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <random>
#include <string>
#include <vector>

#include "Vsend_top.h"
#include "verilated.h"

namespace {
using Bytes = std::vector<uint8_t>;
using u64 = uint64_t;
constexpr int N = 8;
int thr(int s) { return 34 + s; }                                              // the trigger buys stock s up to this level
int collar(int s) { return 33 - s; }                                           // and the collar refuses more than this one
constexpr u64 NET = 6400;                                                       // ps
u64 CORE = TWO ? 5000 : 6400;                                                   // set once, in main

[[noreturn]] void die(const char* f, ...) { va_list a; va_start(a, f); std::printf("DIFFERENCE "); std::vprintf(f, a); std::printf("\n"); std::exit(1); }
void put(Bytes& b, u64 v, int n) { while (n--) b.push_back(uint8_t(v >> 8 * n)); }
void text(Bytes& b, const std::string& s) { b.insert(b.end(), s.begin(), s.end()); }
uint32_t base(int s) { return 1'000'000u + 300'050u * unsigned(s); }            // every stock has its own window
uint32_t price(int s, int lvl) { return base(s) + 100u * unsigned(lvl); }
std::string name(int s) { return std::string("STOCK00") + char('0' + s); }
Bytes head(char t) { Bytes b; b.push_back(uint8_t(t)); put(b, 1, 2); put(b, 0, 2); put(b, 0, 6); return b; }
Bytes add(u64 ref, char side, int s, int lvl) { Bytes b = head('A'); put(b, ref, 8); b.push_back(uint8_t(side)); put(b, 100, 4); text(b, name(s)); put(b, price(s, lvl), 4); return b; }
Bytes gone(u64 ref) { Bytes b = head('D'); put(b, ref, 8); return b; }
Bytes moved(u64 ref, u64 to, int s, int lvl) { Bytes b = head('U'); put(b, ref, 8); put(b, to, 8); put(b, 100, 4); put(b, price(s, lvl), 4); return b; }
Bytes action(int s, char state) { Bytes b = head('H'); text(b, name(s)); b.push_back(uint8_t(state)); b.push_back(' '); text(b, "    "); return b; }
Bytes packet(u64 number, const std::vector<Bytes>& msgs) {
    Bytes body, f(12, 1);
    for (const Bytes& m : msgs) { put(body, m.size(), 2); body.insert(body.end(), m.begin(), m.end()); }
    put(f, 0x0800, 2); put(f, 0x4500, 2); put(f, 48 + body.size(), 2); put(f, 0, 4); put(f, 0x4011, 2); put(f, 0, 2); put(f, 0x0A000001, 4); put(f, 0xE9360C6F, 4);
    put(f, 1, 2); put(f, 26477, 2); put(f, 28 + body.size(), 2); put(f, 0, 2); text(f, "MDPIPE0001"); put(f, number, 8); put(f, msgs.size(), 2);
    f.insert(f.end(), body.begin(), body.end());
    return f;
}
Bytes order(const std::string& prefix, unsigned nr, int s, int lvl) {           // the 91 bytes that have to leave
    Bytes f; char hex[9]; std::snprintf(hex, 9, "%08X", nr);
    put(f, 0x020000000001, 6); put(f, 0x020000000002, 6); put(f, 0x0800, 2); put(f, 0x4500, 2); put(f, 77, 2); put(f, 0x4000, 4); put(f, 0x4011, 2); put(f, 0x1234, 2);
    put(f, 0x0A000002, 4); put(f, 0x0A000003, 4); put(f, 4000, 2); put(f, 5000, 2); put(f, 57, 2); put(f, 0, 2);
    text(f, "O" + prefix + hex + "B"); put(f, 100, 4); text(f, name(s)); put(f, price(s, lvl), 4); put(f, 0, 4); text(f, "    YPN"); put(f, 0, 4); text(f, "NN");
    return f;
}
uint32_t crc(const Bytes& b) { uint32_t c = ~0u; for (uint8_t x : b) { c ^= x; for (int i = 0; i < 8; i++) c = c >> 1 ^ (c & 1 ? 0xEDB88320u : 0); } return ~c; }

struct Wire {                                                                    // reads the MAC's 64b/66b blocks
    Bytes cur; bool in = false;
    std::vector<Bytes> good; int bad = 0;                                        // frames with a right checksum, without it
    void end() {
        in = false;
        size_t at = 0;
        while (at < cur.size() && cur[at] != 0xD5) at++;
        Bytes f(cur.begin() + long(std::min(at + 1, cur.size())), cur.end());
        uint32_t c = 0;
        if (f.size() > 4) { for (int i = 0; i < 4; i++) c |= uint32_t(f[f.size() - 4 + size_t(i)]) << 8 * i; f.resize(f.size() - 4); }
        if (f.size() >= 60 && crc(f) == c) good.push_back(f); else bad++;
    }
    void block(u64 d, int hdr) {
        auto take = [&](int from, int to) { for (int i = from; i < to; i++) cur.push_back(uint8_t(d >> 8 * i)); };
        if (hdr == 2) { if (in) take(0, 8); return; }
        const int t = int(d & 255);
        constexpr int TERM[8] = {0x87, 0x99, 0xaa, 0xb4, 0xcc, 0xd2, 0xe1, 0xff};
        if (t == 0x78 || t == 0x33) { if (in) bad++; cur.clear(); in = true; take(t == 0x78 ? 1 : 5, 8); return; }
        if (!in) return;
        for (int n = 0; n < 8; n++) if (t == TERM[n]) { take(1, 1 + n); end(); return; }
        in = false; bad++;                                                       // anything else inside a frame, error blocks too
    }
};

struct Bench {
    VerilatedContext ctx;
    Vsend_top d{&ctx};
    std::deque<Bytes> q; size_t pos = 0; int gap = 0;                            // packets to send, idle cycles in front of the next
    u64 t_net = NET, t_core = CORE / 2, cycle = 0;
    Wire wire;
    void set(uint32_t* p, int s, uint32_t v) { p[s] = v; }
    void prefix(const char* p) { u64 v = 0; for (int i = 0; i < 6; i++) v = v << 8 | uint8_t(p[i]); d.cfg_tok_prefix = v; }
    template <class C, class E> void step(C&& core, E&& net) {                   // one cycle of the network clock.  net() and core() look at what is stable in front of their edge
        for (bool done = false; !done;) {
            const bool k = !TWO || t_core < t_net;
            const bool n = !TWO || !k;
            if (n) feed();
            d.eval();
            if (k) core();
            if (n) { net(); if (d.tb_mac) wire.block(d.enc_data, int(d.enc_hdr)); }
            if (n) d.clk = 1;
            if (k) d.clk_core = 1;
            d.eval();
            if (n) { d.clk = 0; t_net += NET; cycle++; done = true; shift(); }
            if (k) { d.clk_core = 0; t_core += CORE; }
            d.eval();
        }
    }
    void idle(int n) { while (n--) step([] {}, [] {}); }
    void feed() {
        d.s_tvalid = 0; d.s_tlast = 0; d.s_tdata = 0; d.s_tkeep = 0;
        if (q.empty() || gap > 0) return;
        const Bytes& f = q.front();
        const size_t n = std::min<size_t>(8, f.size() - pos);
        u64 v = 0; std::memcpy(&v, &f[pos], n);
        d.s_tdata = v; d.s_tkeep = uint8_t((1u << n) - 1); d.s_tvalid = 1; d.s_tlast = pos + n == f.size();
    }
    void shift() {
        if (gap > 0) { gap--; return; }
        if (q.empty()) return;
        pos += 8;
        if (pos >= q.front().size()) { q.pop_front(); pos = 0; gap = 1; }
    }
    void reset(int n, bool mac) { d.rst = 1; d.mac_rst = mac; idle(n); d.rst = 0; d.mac_rst = 0; }
    void ready() { for (int i = 0; i < 20000 && !d.o_ready; i++) idle(1); if (!d.o_ready) die("the design never gets ready"); idle(int(1100 * std::max(CORE, NET) / NET)); }     // the walk over the limits: 1,024 cycles of the core
    Bench() {
        for (int s = 0; s < N; s++) {
            set(&d.cfg_base_px[0], s, base(s)); set(&d.cfg_buy_px[0], s, price(s, thr(s)) + 99); set(&d.cfg_col_hi[0], s, price(s, collar(s)));
            u64 w = 0; for (char c : name(s)) w = w << 8 | uint8_t(c);
            d.cfg_watch[2 * s] = uint32_t(w); d.cfg_watch[2 * s + 1] = uint32_t(w >> 32);
        }
        d.tb_ready = 1; prefix("DAY-1 "); d.cfg_max_exp = ~0u;
        d.rst = 0; d.eval();
        reset(16, true);
    }
};

int do_reset(int taken, bool mac, bool mac_too) {
    Bench b;
    b.d.tb_mac = mac;
    b.ready();
    Bytes cur; std::vector<Bytes> sunk;                                          // the plain sink
    int beats = 0;
    auto sink = [&] {
        if (!(b.d.m_tvalid && b.d.m_tready)) return;
        beats++;
        for (int i = 0; i < 8; i++) if (b.d.m_tkeep >> i & 1) cur.push_back(uint8_t(b.d.m_tdata >> 8 * i));
        if (b.d.m_tlast) { sunk.push_back(cur); cur.clear(); }
    };
    auto run = [&](int n) { while (n--) b.step([] {}, sink); };
    b.q.push_back(packet(1, {add(1, 'S', 0, 10)}));
    if (taken) for (int i = 0; beats < taken; i++) {                             // in the cycle in which beat number `taken` goes over, the reset is high: the edge takes both
        if (i > 1000) die("order 1 never comes");
        const int was = beats;
        b.feed(); b.d.eval();
        if (was == taken - 1 && b.d.m_tvalid && b.d.m_tready) b.d.rst = 1;
        run(1);
    } else b.q.clear();
    const unsigned before = b.d.cnt_ord;
    b.d.rst = 1; b.d.mac_rst = mac_too; run(16);
    if (mac_too) cur.clear();
    b.prefix("DAY-2 ");
    b.d.rst = 0; b.d.mac_rst = 0;
    for (int i = 0; i < 20000 && !b.d.o_ready; i++) run(1);
    run(1100);
    b.q.push_back(packet(1, {add(1, 'S', 1, 11)})); run(400);
    b.q.push_back(packet(2, {add(2, 'S', 2, 12)})); run(400);
    (void)before;
    const std::vector<Bytes>& got = mac ? b.wire.good : sunk;
    const Bytes want[3] = {order("DAY-1 ", 1, 0, 10), order("DAY-2 ", 1, 1, 11), order("DAY-2 ", 2, 2, 12)};
    int n[3] = {0, 0, 0}, other = 0;
    for (const Bytes& f : got) {
        bool known = false;
        for (int i = 0; i < 3; i++) if (f == want[i]) { n[i]++; known = true; }
        if (known) continue;
        other++;
        std::printf("another frame of %zu bytes with a right checksum or end.  Token and price as a receiver reads them, by the IP length: ", f.size());
        if (f.size() >= 91) {
            for (size_t i = 43; i < 57; i++) std::printf("%c", f[i] >= 32 && f[i] < 127 ? f[i] : '.');
            uint32_t p = 0; for (size_t i = 70; i < 74; i++) p = p << 8 | f[i];
            std::printf(" %u; the last bytes that belong to the order:", p);
            for (size_t i = 80; i < 91; i++) std::printf(" %02x", f[i]);
        }
        std::printf("\n");
    }
    std::printf("RESULT order1=%d order2=%d order3=%d other=%d broken=%d cnt_ord=%u lat_cnt=%u cnt_ovf=%u cnt_kill=%u\n", n[0], n[1], n[2], other, mac ? b.wire.bad : 0, b.d.cnt_ord, b.d.lat_cnt, b.d.cnt_ovf, b.d.cnt_kill);
    return 0;
}

int do_random(u64 seed, int packets, bool limits = false) {
    std::mt19937_64 rng(seed);
    auto roll = [&](int n) { return int(rng() % u64(n)); };
    Bench b;
    b.d.cfg_x_guard = seed & 1;
    // The limit on the exposure.  Every order decided counts, also one that is lost or discarded later (docs/ITCH50.md).  One clock: exact.  Two clocks: the document does not say when a clear takes
    // effect, so the reference knows a range, and up to WINDOW core cycles behind the edge both answers are right
    std::mt19937_64 rng2(seed * 7919);                                           // of its own, so that `random` stays the traffic it was
    auto roll2 = [&](int n) { return int(rng2() % u64(n)); };
    const long limit = limits ? 100 * (1 + roll2(6)) + 50 * roll2(2) : 0xFFFFFFFFl;
    const u64 WINDOW = NET / CORE + 6;
    struct Exposure { long now = 0, was1 = 0, was2 = 0; u64 at = ~0ull; long lo = 0, hi = 0, in = 0; bool open = false; u64 until = 0; int high = 0, rest = 0; } ex[N];
    u64 clears = 0, over = 0, either = 0, sure = 0;
    int clear_rate = 0;
    b.d.cfg_max_exp = uint32_t(limit);
    b.ready();
    struct Side { u64 ref = 0; int lvl = 0; };                                   // ref 0: no order
    struct Stock { Side ask, bid; bool trades = true, was = false; int next = 0; } st[N];
    struct Due { int s, lvl; };
    struct Wait { int s, lvl; u64 at; };
    std::deque<Due> due;                                                         // conditions that became true, in the order of the messages
    std::deque<Wait> wait;                                                       // decided and not yet begun
    u64 ref = 1, number = 1, last_kill = 0, busy = 0, orders = 0, frames = 0, dead = 0, lost = 0, refused = 0, held = 0, by_kill = 0, seen_tok = 0, cores = 0, halted = 0, full = 0, purged = 0;
    bool killed = false;                                                         // ever
    bool dense = false;                                                          // for some packets: orders as fast as they can come, without pauses, so that the queue fills up
    auto message = [&]() -> Bytes {
        const int s = roll(N);
        Stock& x = st[s];
        Bytes m;
        if (roll(dense ? 600 : 60) == 0) { x.trades = roll(3) != 0; return action(s, x.trades ? 'T' : "HPQ"[roll(3)]); }
        const int k = roll(dense ? 7 : 10);
        if (k < 7) {                                                             // the sell order: comes, goes or moves
            if (!x.ask.ref) { x.ask = {ref++, x.next++ % (dense ? 26 : 48)}; m = add(x.ask.ref, 'S', s, x.ask.lvl); }           // up to level 47: some are above the threshold, some outside the collar
            else if (roll(5)) { m = gone(x.ask.ref); x.ask.ref = 0; }
            else { const u64 o = x.ask.ref; x.ask = {ref++, x.next++ % (dense ? 26 : 48)}; m = moved(o, x.ask.ref, s, x.ask.lvl); }
        } else if (!x.bid.ref) { x.bid = {ref++, roll(3) ? roll(6) : roll(64)}; m = add(x.bid.ref, 'B', s, x.bid.lvl); }
        else { m = gone(x.bid.ref); x.bid.ref = 0; }
        bool on = x.trades && x.ask.ref && x.ask.lvl <= thr(s);
        halted += !x.trades && x.ask.ref && x.ask.lvl <= thr(s);
        if (on && b.d.cfg_x_guard && x.bid.ref && x.bid.lvl >= x.ask.lvl) { on = false; held++; }
        if (on && !x.was) due.push_back({s, x.ask.lvl});
        x.was = on;
        return m;
    };
    // the MAC: a pace that changes now and then; the kill switch: rare, short or long
    int pace = 100, kill_left = 0, kill_rate = 0;
    bool hist[3] = {false, false, false};                                        // risk_kill of the last cycles
    Bytes cur, want; bool open = false, waiting = false; u64 beat[2] = {0, 0};
    auto core = [&] {
        cores++;
        for (Exposure& x : ex) {
            x.was2 = x.was1; x.was1 = x.now;                                     // one clock: a decision seen now was made one cycle ago, with a limit bit from the exposure one cycle before that
            if (x.at == cores - 1) x.now = 0;
            if (x.open && cores - 1 > x.until) { x.open = false; x.lo = 0; x.hi = x.in; }
        }
        if (b.d.o_lost) {
            if (TWO ? b.d.ordq < 120 : b.d.ordq < 127) die("an order is lost while only %d wait", int(b.d.ordq));
            size_t i = wait.size();                                              // the one that was decided one cycle ago: another one may have come in this cycle, but it is not in the list yet
            while (i && wait[i - 1].at != cores - 1) i--;
            if (i) wait.erase(wait.begin() + long(i) - 1);
            else if (TWO && purged == cores - 1) dead--;                          // two clocks: the kill came between the decision and the report of the loss.  It was never in the queue
            else die("an order is lost, but none was decided in the cycle before");
            lost++;
        }
        if (b.d.o_ord || b.d.o_rej) {
            if (due.empty()) die("cycle %llu: a decision without a reason", (unsigned long long)b.cycle);
            const Due x = due.front(); due.pop_front();
            const int why = b.d.o_rej ? int(b.d.o_why) : 0;
            if ((why & 3) != (x.lvl > collar(x.s) ? 2 : 0)) die("stock %d level %d: reasons %d", x.s, x.lvl, why);
            if (b.d.o_rej && b.d.o_ord) die("sent and refused");
            Exposure& e = ex[x.s];
            const bool no = why & 4;
            const long lo = TWO ? e.lo : e.was2, hi = TWO ? e.hi : e.was2;
            if (no && hi + 100 <= limit) die("cycle %llu: stock %d is refused for its exposure, but has sent at most %ld of %ld since the last clear", (unsigned long long)b.cycle, x.s, hi, limit);
            if (!no && lo + 100 > limit) die("cycle %llu: stock %d is not refused, but has sent at least %ld of %ld since the last clear", (unsigned long long)b.cycle, x.s, lo, limit);
            over += no;
            (lo + 100 > limit || hi + 100 <= limit ? sure : either)++;
            if (!e.open) { if (no) e.lo = std::max(e.lo, limit - 99); else e.hi = std::min(e.hi, limit - 100); }
            if (b.d.o_ord) { e.now += 100; e.hi += 100; if (e.open) e.in += 100; else e.lo += 100; }
            if (b.d.o_rej && !why) die("refused without a reason");
            if (why & 8) { by_kill++; if (b.cycle > last_kill + 400 && b.cycle > busy + 400) die("cycle %llu: the kill is still in force, 400 cycles after the switch and after the last thing in its way", (unsigned long long)b.cycle); }
            if (b.d.o_rej) refused++;
            else { wait.push_back({x.s, x.lvl, cores}); orders++; }
        }
    };
    auto net = [&] {
        // the kill was seen by the edge two cycles ago: what has not begun by now must never begin
        if (hist[1] && !wait.empty()) { dead += wait.size(); purged = wait.back().at; wait.clear(); }
        const bool v = b.d.m_tvalid, r = b.d.m_tready;
        if (waiting && (!v || beat[0] != b.d.m_tdata || beat[1] != (u64(b.d.m_tkeep) << 1 | b.d.m_tlast))) die("cycle %llu: a beat that was not taken has changed", (unsigned long long)b.cycle);
        if (v && !open) {
            open = true;
            if (wait.empty()) die("cycle %llu: a frame begins and no order waits%s", (unsigned long long)b.cycle, killed ? " (one from before a kill?)" : "");
            want = order("DAY-1 ", 0, wait.front().s, wait.front().lvl); wait.pop_front(); cur.clear();
        }
        if (open) busy = b.cycle;                                                // a frame that has begun is in the way of the kill
        if (v && r) {
            for (int i = 0; i < 8; i++) if (b.d.m_tkeep >> i & 1) cur.push_back(uint8_t(b.d.m_tdata >> 8 * i));
            if (b.d.m_tlast) {
                if (cur.size() != 91) die("a frame of %zu bytes", cur.size());
                const u64 tok = std::strtoull(std::string(cur.begin() + 49, cur.begin() + 57).c_str(), nullptr, 16);
                if (tok <= seen_tok || (!killed && tok != frames + 1)) die("token %llu behind %llu", (unsigned long long)tok, (unsigned long long)seen_tok);
                seen_tok = tok; char hex[9]; std::snprintf(hex, 9, "%08X", unsigned(tok)); std::memcpy(&want[49], hex, 8);
                if (cur != want) die("cycle %llu: frame %llu is not the order that is due", (unsigned long long)b.cycle, (unsigned long long)frames);
                frames++; open = false;
            } else if (cur.size() > 88) die("a frame without an end");
        } else if (open && !v) die("a hole in a frame");
        waiting = v && !r; beat[0] = b.d.m_tdata; beat[1] = u64(b.d.m_tkeep) << 1 | b.d.m_tlast;
        full += b.d.ordq == 128;
        if (b.d.risk_kill) last_kill = b.cycle;
        hist[1] = hist[0]; hist[0] = b.d.risk_kill;
    };
    auto drive = [&] {
        if (roll(dense ? 3000 : 400) == 0) { static constexpr int P[] = {0, 5, 30, 60, 83, 95, 100, 100}; pace = P[roll(8)]; }
        if (roll(4000) == 0) { static constexpr int K[] = {0, 0, 1, 4}; kill_rate = K[roll(4)]; }
        b.d.tb_ready = roll(100) < pace;
        if (kill_left) kill_left--;
        else if (roll(1000) < kill_rate) { kill_left = TWO ? 20 + roll(60) : roll(3) ? 1 + roll(3) : roll(60); killed = true; }
        b.d.risk_kill = kill_left > 0;
        if (limits) {
            if (roll2(3000) == 0) { static constexpr int C[] = {0, 1, 5, 30}; clear_rate = C[roll2(4)]; }
            const bool some = roll2(1000) < clear_rate;
            const int which = some ? (roll2(4) ? 1 << roll2(N) : roll2(256)) : 0;
            for (int s = 0; s < N; s++) {
                Exposure& x = ex[s];
                if (x.high) { if (!--x.high) x.rest = TWO ? 20 + roll2(20) : 1 + roll2(20); }        // low for so long: with two clocks until the last clear has arrived for certain
                else if (x.rest) x.rest--;
                else if (which >> s & 1) {
                    x.high = (TWO ? 2 : 1) + roll2(roll2(4) ? 3 : 60); clears++;
                    x.at = cores + 1; x.lo = 0; x.in = 0; x.open = true; x.until = cores + WINDOW;
                }
                b.d.risk_exp_clr = uint8_t((b.d.risk_exp_clr & ~(1 << s)) | (x.high > 0) << s);
            }
        }
        b.step(core, net);
    };
    for (int p = 0; p < packets; p++) {
        if (roll(dense ? 60 : 300) == 0) { dense = !dense; if (dense) { pace = roll(3) ? 0 : 60; kill_rate = 0; } }
        std::vector<Bytes> ms;
        for (int n = dense ? 30 : 1 + roll(roll(3) ? 6 : 40); n--;) ms.push_back(message());
        b.q.push_back(packet(number, ms)); number += ms.size();
        while (!b.q.empty()) drive();
        for (int n = dense || roll(3) ? 0 : roll(roll(8) ? 60 : 1500); n--;) drive();
    }
    pace = 100;
    for (int i = 0; i < 4000; i++) { b.d.tb_ready = 1; b.d.risk_kill = 0; b.step(core, net); }
    if (!due.empty() || !wait.empty() || open) die("at the end %zu conditions and %zu orders are left", due.size(), wait.size());
    if (b.d.cnt_ord != orders || b.d.cnt_rej != refused || b.d.cnt_ovf != lost || b.d.cnt_kill != dead || b.d.lat_cnt != frames || orders != frames + dead + lost || b.d.cnt_drop)
        die("counters: ord %u of %llu, rej %u of %llu, ovf %u of %llu, kill %u of %llu, lat %u of %llu, drop %u", b.d.cnt_ord, (unsigned long long)orders, b.d.cnt_rej, (unsigned long long)refused, b.d.cnt_ovf,
            (unsigned long long)lost, b.d.cnt_kill, (unsigned long long)dead, b.d.lat_cnt, (unsigned long long)frames, b.d.cnt_drop);
    std::printf("RESULT messages=%llu orders=%llu frames=%llu discarded=%llu lost=%llu refused=%llu by_kill=%llu held=%llu halted=%llu full=%llu", (unsigned long long)(number - 1), (unsigned long long)orders,
                (unsigned long long)frames, (unsigned long long)dead, (unsigned long long)lost, (unsigned long long)refused, (unsigned long long)by_kill, (unsigned long long)held, (unsigned long long)halted, (unsigned long long)full);
    if (limits) std::printf(" clears=%llu over=%llu either=%llu sure=%llu", (unsigned long long)clears, (unsigned long long)over, (unsigned long long)either, (unsigned long long)sure);
    std::printf("\n");
    return 0;
}

int do_clear(int width, int n) {
    Bench b;
    b.d.cfg_max_exp = 100;                                                       // room for one order
    b.ready();
    u64 number = 1, ref = 1; int sent = 0, refused = 0, other = 0;
    auto core = [&] { sent += b.d.o_ord; if (b.d.o_rej) { refused += b.d.o_why == 4; other += b.d.o_why != 4; } };
    auto run = [&](int k) { while (k--) b.step(core, [] {}); };
    auto due = [&] {                                                             // the offer goes and a new one comes: the condition changes from false to true
        std::vector<Bytes> m;
        if (ref > 1) m.push_back(gone(ref - 1));
        m.push_back(add(ref++, 'S', 0, 10));
        b.q.push_back(packet(number, m)); number += m.size();
        run(120);
    };
    due(); const int first = sent;                                               // uses up the limit
    due(); const int second = refused;                                           // control: without a clear the next one is refused
    sent = refused = 0;
    for (int i = 0; i < n; i++) {
        b.d.risk_exp_clr = 1; run(width); b.d.risk_exp_clr = 0; run(40 + i % 7);
        due();
    }
    std::printf("RESULT width=%d n=%d first=%d second=%d sent=%d missed=%d other=%d cnt_ord=%u cnt_rej=%u\n", width, n, first, second, sent, refused, other, b.d.cnt_ord, b.d.cnt_rej);
    return 0;
}

int do_kill(int width, int n) {
    Bench b;
    b.ready();
    u64 number = 1, ref = 1, t = 0, rise = ~0ull, fall = ~0ull;
    std::deque<u64> decided; int orders = 0, late = 0, before = 0, frames = 0; bool open = false;
    auto core = [&] { if (b.d.o_ord) { decided.push_back(t); orders++; } };
    auto net = [&] {
        if (b.d.m_tvalid && !open) {
            open = true; frames++;
            if (decided.empty()) die("a frame without an order");
            const u64 at = decided.front(); decided.pop_front();
            if (t > rise + 2 && at <= fall) late++; else if (t <= rise + 2) before++;
        }
        if (b.d.m_tvalid && b.d.m_tlast) open = false;
    };
    for (int i = 0; i < n; i++) {
        std::vector<Bytes> m;
        if (ref > 1) m.push_back(gone(ref - 1));
        m.push_back(add(ref++, 'S', 0, 10));
        b.q.push_back(packet(number, m)); number += m.size();
        const int start = 10 + i % 30;                                           // the packet has 20 beats, and the order is decided a few cycles behind it
        rise = t + u64(start); fall = rise + u64(width);
        for (int k = 0; k < 200; k++) { b.d.risk_kill = t >= rise && t < fall; b.step(core, net); t++; }
        decided.clear();                                                         // discarded
    }
    std::printf("RESULT width=%d n=%d orders=%d frames=%d before=%d late=%d cnt_kill=%u cnt_rej=%u\n", width, n, orders, frames, before, late, b.d.cnt_kill, b.d.cnt_rej);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string what = argc > 1 ? argv[1] : "";
    if (what == "random" && argc == 4) return do_random(std::strtoull(argv[2], nullptr, 10), std::atoi(argv[3]));
    if (what == "limits" && argc == 5) { if (TWO) CORE = std::strtoull(argv[4], nullptr, 10); return do_random(std::strtoull(argv[2], nullptr, 10), std::atoi(argv[3]), true); }
    if ((what == "clear" || what == "kill") && argc == 5) { if (TWO) CORE = std::strtoull(argv[2], nullptr, 10); return (what == "clear" ? do_clear : do_kill)(std::atoi(argv[3]), std::atoi(argv[4])); }
    if (what == "reset" && argc == 5) return do_reset(std::atoi(argv[2]), argv[3][0] == '1', argv[4][0] == '1');
    std::fprintf(stderr, "see the head of send.cpp\n");
    return 2;
}
