// The stored L2 book of rtl/mdp_itch_book.sv against an order book without limits, one message offered in every cycle.
//
//   l2 walk SIDE ORDERS CYCLES SEED   every history of CYCLES consecutive cycles (add, remove, reduce, idle) on a ladder of 0 to 7
//                                     levels with up to ORDERS orders each
//   l2 fives SIDE PART PARTS          every choice of five of the 64 levels: each of the five is put in and taken out
//   l2 nearest SIDE SEED              every (fourth, fifth, sixth) best level: the search for the fifth has to take the nearest
//   l2 stack SIDE                     the whole order table, 16,384 orders of the largest size, on one level with others behind it
//   l2 deep SEED MESSAGES             random traffic for 8 stocks, up to 64 levels a side, all message types, refused messages, full sets of the table
//   l2 moves SIDE REFS CYCLES SEED PLACES   every history of CYCLES consecutive messages or idle cycles about 3 or 4 references that get in each other's
//                                     way in the order table, with 1 or 2 places left for them: replaces of every kind, and everything else around them
//   l2 halts STEPS SEED               every history of STEPS consecutive cycles about two stocks of which one is halted, resumed, and offered below the
//                                     threshold: Trading Actions in front of and behind everything that can make or stop an order
//   l2 feed SEED MESSAGES             only what an exchange can send, with much that the design cannot store: whatever it holds, the exchange has, too
//   l2 real FOLDER                    the messages of a folder made by scripts/replay_itch_pcap.py, and what the design's limits cost
//   l2 tables FOLDER                  the same messages, no RTL: what order tables of other shapes would lose
//   l2 show NAME                      ghost | ghost-order | collision | halt: bugs of the past (docs/AUDIT.md, findings 7 and 9)
//                                     full | window: a level that is missing in the design
//
// Two references, both written here from docs/ITCH50.md and sharing nothing with model/itch50.py:
//   Book   what the exchange has: any price, any number of levels and orders
//   Held   what is left of it under the design's documented limits: 64 ticks, and an order table in which the low 12 bits of a reference pick one of
//          4,096 sets with room for four orders, no two of them with the same low 24 bits.  An order that cannot be stored is missing; one that
//          the exchange has cancelled or replaced always goes
// After every message the design must equal Held in what it stores for that stock: which levels are occupied, their shares and order
// counts, the four cached levels, the size total.  All rows, and zero in every empty level, are compared every 4,096 cycles and at the
// end.  The result pulses (book update, drop reason, order) and which stocks trade are compared in every cycle.  Book is what Held is judged by.
//
// Exit code 0: no difference (show full, show window: the known wrong behaviour is still there).  1: a difference, printed with the messages before it.
#include <algorithm>
#include <array>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <fstream>
#include <functional>
#include <map>
#include <memory>
#include <numeric>
#include <random>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>

#include "Vmdp_itch_book.h"
#include "verilated.h"
#include "view.h"

namespace {
constexpr int N_SYM = 8, N_LVL = 64, BID = 0, ASK = 1;
struct Shape { uint64_t ways, sets, key; };                                  // orders per set, sets, and the modulus under which no two references are equal
constexpr Shape TABLE{4, 1 << 12, 1 << 24};                                  // the design's
constexpr uint64_t N_WAY = TABLE.ways, N_SET = TABLE.sets, N_KEY = TABLE.key, N_ORD = N_WAY * N_SET;
constexpr uint32_t TICK = 100;
using Rng = std::mt19937_64;
uint64_t below(Rng& r, uint64_t n) { return r() % n; }                       // 0 .. n-1; the bias is irrelevant here
bool chance(Rng& r, double p) { return double(r() >> 11) * 0x1p-53 < p; }

// ------------------------------------------------------------------------------------------------ messages
struct Msg { uint16_t len = 0; std::array<uint8_t, 40> b{}; };
void put(uint8_t* p, uint64_t v, int n) { for (int i = n - 1; i >= 0; i--, v >>= 8) p[i] = uint8_t(v); }
uint64_t get(const uint8_t* p, int n) { uint64_t v = 0; for (int i = 0; i < n; i++) v = v << 8 | p[i]; return v; }

Msg start(char type, uint16_t len, uint64_t ref) { Msg m; m.len = len; m.b[0] = uint8_t(type); put(&m.b[11], ref, 8); return m; }
Msg add(uint64_t ref, int side, uint32_t shs, const std::string& stock, uint32_t px, bool mpid = false) {
    Msg m = start(mpid ? 'F' : 'A', mpid ? 40 : 36, ref);
    m.b[19] = side == ASK ? 'S' : 'B';
    put(&m.b[20], shs, 4);
    std::memcpy(&m.b[24], stock.data(), 8);
    put(&m.b[32], px, 4);
    return m;
}
Msg take(char type, uint64_t ref, uint32_t shs) { Msg m = start(type, type == 'E' ? 31 : type == 'C' ? 36 : 23, ref); put(&m.b[19], shs, 4); return m; }
Msg del(uint64_t ref) { return start('D', 19, ref); }
Msg rep(uint64_t old, uint64_t ref, uint32_t shs, uint32_t px) {
    Msg m = start('U', 35, old);
    put(&m.b[19], ref, 8);
    put(&m.b[27], shs, 4);
    put(&m.b[31], px, 4);
    return m;
}

Msg action(const std::string& stock, char state, uint16_t len = 25) {        // Trading Action: H halted, P paused, Q quotation only, T trading
    Msg m;
    m.len = len;
    m.b[0] = 'H';
    std::memcpy(&m.b[11], stock.data(), 8);
    m.b[19] = uint8_t(state);
    std::memcpy(&m.b[20], " LUDP", 5);
    return m;
}

struct Cfg {
    uint32_t base = 1'500'000, buy = 0, edge = 8;
    bool en = false, sig = false;
    std::array<bool, N_SYM> trading{true, true, true, true, true, true, true, true};       // when the reset ends
    std::array<std::string, N_SYM> watch{"AAPL    ", "MSFT    ", "NVDA    ", "TSLA    ", "AMZN    ", "META    ", "GOOGL   ", "AVGO    "};
    uint32_t px(int lvl) const { return base + uint32_t(lvl) * TICK; }
};

struct Fields { char t; int side, sym; uint64_t ref, ref2; uint32_t shs, px; bool known, len_ok; };     // side, sym: -1 = neither
Fields decode(const Msg& m, const Cfg& c) {
    const uint8_t* b = m.b.data();
    Fields f{char(b[0]), -1, -1, get(b + 11, 8), 0, 0, 0, true, false};
    switch (f.t) {
    case 'A': case 'F':
        f.len_ok = m.len == (f.t == 'A' ? 36 : 40);
        f.side = b[19] == 'B' ? BID : b[19] == 'S' ? ASK : -1;
        f.shs = uint32_t(get(b + 20, 4));
        f.px = uint32_t(get(b + 32, 4));
        for (int i = N_SYM - 1; i >= 0; i--) if (!std::memcmp(b + 24, c.watch[size_t(i)].data(), 8)) f.sym = i;
        break;
    case 'E': case 'C': case 'X': f.len_ok = m.len == (f.t == 'E' ? 31 : f.t == 'C' ? 36 : 23); f.shs = uint32_t(get(b + 19, 4)); break;
    case 'D': f.len_ok = m.len == 19; break;
    case 'U':
        f.len_ok = m.len == 35;
        f.ref2 = get(b + 19, 8);
        f.shs = uint32_t(get(b + 27, 4));
        f.px = uint32_t(get(b + 31, 4));
        break;
    default: f.known = false;
    }
    return f;
}
std::string text(const Fields& f, const Cfg& c) {
    char s[160];
    auto lv = [&] { return (double(f.px) - c.base) / TICK; };
    const unsigned long long r = f.ref, r2 = f.ref2;
    if (!f.known) std::snprintf(s, sizeof s, "%c (ignored)", f.t);
    else if (f.t == 'A' || f.t == 'F') std::snprintf(s, sizeof s, "%c #%llu %s %u at level %g, stock %d", f.t, r, f.side == ASK ? "sell" : f.side == BID ? "buy" : "?", f.shs, lv(), f.sym);
    else if (f.t == 'U') std::snprintf(s, sizeof s, "U #%llu becomes #%llu, %u at level %g", r, r2, f.shs, lv());
    else if (f.t == 'D') std::snprintf(s, sizeof s, "D #%llu", r);
    else std::snprintf(s, sizeof s, "%c #%llu %u", f.t, r, f.shs);
    return std::string(s) + (f.len_ok || !f.known ? "" : " (wrong length)");
}

// ------------------------------------------------------------------------------------------------ the two references
struct Order { int sym, side; uint32_t px; uint64_t shs; };
struct Level { uint64_t shs = 0; uint32_t n = 0; bool operator==(const Level&) const = default; };
using Ladder = std::map<uint32_t, Level>;                                    // by price

struct Book {                                                                // the exchange's: no limits
    std::unordered_map<uint64_t, Order> ord;
    Ladder lad[N_SYM][2];
    void insert(uint64_t ref, const Order& o) {
        ord[ref] = o;
        Level& l = lad[o.sym][o.side][o.px];
        l.shs += o.shs;
        l.n++;
    }
    void remove(uint64_t ref, uint64_t shs) {                                // up to the whole order
        const auto it = ord.find(ref);
        Order& o = it->second;
        Ladder& s = lad[o.sym][o.side];
        const auto l = s.find(o.px);
        const uint64_t d = std::min(shs, o.shs);
        l->second.shs -= d;
        o.shs -= d;
        if (o.shs) return;
        if (!--l->second.n) s.erase(l);
        ord.erase(it);
    }
    int apply(const Fields& f) {                                             // stock whose book changed, or -1
        if (!f.known) return -1;
        if (f.t == 'A' || f.t == 'F') {
            if (f.sym >= 0) insert(f.ref, {f.sym, f.side, f.px, f.shs});
            return f.sym;
        }
        const auto it = ord.find(f.ref);
        if (it == ord.end()) return -1;
        const Order o = it->second;
        remove(f.ref, f.t == 'D' || f.t == 'U' ? ~0ull : f.shs);
        if (f.t == 'U') insert(f.ref2, {o.sym, o.side, f.px, f.shs});
        return o.sym;
    }
    // k-th best level, 0 = best
    bool best(int sym, int side, size_t k, uint32_t& px, Level& l) const {
        const Ladder& s = lad[sym][side];
        if (k >= s.size()) return false;
        if (side == ASK) { const auto i = std::next(s.begin(), long(k)); px = i->first; l = i->second; }
        else             { const auto i = std::next(s.rbegin(), long(k)); px = i->first; l = i->second; }
        return true;
    }
};

enum Why { OK = 0, BAD_LEN, BAD_SIDE, NOT_WATCHED, BAD_PRICE, BAD_QTY, COLLISION, DUP_REF, UNK_REF, IGNORED = 15 };

struct Held : Book {                                                         // plus the limits of docs/ITCH50.md
    const Cfg* c = nullptr;
    Shape t = TABLE;
    std::vector<std::vector<uint64_t>> set = std::vector<std::vector<uint64_t>>(TABLE.sets);      // the references in each set
    bool in_window(uint32_t px) const { return px >= c->base && (px - c->base) % TICK == 0 && (px - c->base) / TICK < N_LVL; }
    int full(uint64_t ref, const uint64_t* gone = nullptr) const {           // why the table cannot take this new order, once `gone` has left it
        uint64_t n = 0;
        for (const uint64_t r : set[ref % t.sets]) {
            if (gone && r == *gone) continue;
            if (r % t.key == ref % t.key) return r == ref ? DUP_REF : COLLISION;
            n++;
        }
        return n < t.ways ? OK : COLLISION;
    }
    int refuse(const Fields& f) const {
        if (!f.known) return IGNORED;
        if (!f.len_ok) return BAD_LEN;
        if (f.t == 'A' || f.t == 'F')
            return f.side < 0 ? BAD_SIDE : f.sym < 0 ? NOT_WATCHED : !in_window(f.px) ? BAD_PRICE : !f.shs ? BAD_QTY : full(f.ref);
        if (f.t == 'U' && !ord.count(f.ref)) return UNK_REF;                 // first: the old order tells the stock, and with it the window
        if (f.t == 'U' && !in_window(f.px)) return BAD_PRICE;
        if (f.t != 'D' && !f.shs) return BAD_QTY;
        if (!ord.count(f.ref)) return UNK_REF;
        return f.t == 'U' ? full(f.ref2, &f.ref) : OK;
    }
    void insert(uint64_t ref, const Order& o) { Book::insert(ref, o); set[ref % t.sets].push_back(ref); }
    void remove(uint64_t ref, uint64_t shs) { Book::remove(ref, shs); if (!ord.count(ref)) std::erase(set[ref % t.sets], ref); }
};

// price and microprice condition of docs/ITCH50.md, for either book
struct Trigger {
    std::array<bool, N_SYM> was{}, trading{true, true, true, true, true, true, true, true};
    static void hear(std::array<bool, N_SYM>& trading, const Msg& m, const Cfg& c) {     // every message, in the order of the feed
        if (m.b[0] != 'H' || m.len != 25) return;
        for (size_t i = 0; i < N_SYM; i++) if (!std::memcmp(&m.b[11], c.watch[i].data(), 8)) trading[i] = m.b[19] == 'T';
    }
    static bool wants(const Book& b, const Cfg& c, int sym) {
        uint32_t ap, bp;
        Level a, q;
        if (!c.en || !b.best(sym, ASK, 0, ap, a) || ap > c.buy) return false;
        if (!c.sig) return true;
        if (!b.best(sym, BID, 0, bp, q) || ap <= bp) return false;
        const uint64_t s = (ap - bp) / TICK;
        return s <= 31 && a.shs + q.shs < 1u << 24 && c.edge && 16 * s * a.shs <= c.edge * (a.shs + q.shs);
    }
    bool fires(const Book& b, const Cfg& c, int sym) {                       // after an update of this stock
        const bool now = trading[size_t(sym)] && wants(b, c, sym), f = now && !was[size_t(sym)];
        was[size_t(sym)] = now;
        return f;
    }
};

// ------------------------------------------------------------------------------------------------ design and comparison
struct Stats {
    uint64_t msgs = 0, updates = 0, refused = 0, orders = 0, refills = 0;    // refills: a level of the best four went while more than four were there
    size_t deepest = 0;
};

struct Bench {
    struct Pend { Msg m; Fields f; uint64_t at, no; int why = OK; bool changes = false; };    // why: refused; changes: the book, all the same
    VerilatedContext ctx;
    std::unique_ptr<Vmdp_itch_book> d;
    View v;                                                                  // what the design has stored
    Cfg cfg;
    Held held;
    Trigger trig;
    std::array<bool, N_SYM> trading{};                                       // what the design has to know after the messages that have reached its last stage
    Stats st;
    std::deque<Pend> q;                                                      // accepted, not stored yet
    std::deque<Fields> last;                                                 // for the report
    uint64_t now = 0, full_at = 0;
    bool bubble = false;                                                     // the cycle after a replace takes no message
    // result of the message that was completed at the last edge
    const Pend* done = nullptr;
    Pend done_msg;
    bool sent = false;                                                       // it made the design send an order
    std::function<void(const Pend&)> hook;                                   // called for every completed message; `held` is the book right after it

    explicit Bench(uint64_t seed) {
        ctx.randReset(2);                                                    // registers without a reset start at random values
        ctx.randSeed(int(seed % 1'000'003) + 1);
        d = std::make_unique<Vmdp_itch_book>(&ctx);
        v = view(*d);
    }

    static CData bits(const std::array<bool, N_SYM>& a) { unsigned v = 0; for (size_t i = 0; i < N_SYM; i++) v |= unsigned(a[i]) << i; return CData(v); }
    void clock() { d->clk = 0; d->eval(); d->clk = 1; d->eval(); }

    void reset(const Cfg& c) {
        cfg = c;
        held = Held{};
        held.c = &cfg;
        trig = Trigger{};
        trading = trig.trading = c.trading;
        d->cfg_trading = bits(trading);
        q.clear();
        last.clear();
        bubble = false;
        for (size_t i = 0; i < N_SYM; i++) { d->cfg_base_px[i] = c.base; d->cfg_buy_px[i] = c.buy; d->cfg_col_lo[i] = 0; d->cfg_col_hi[i] = ~0u; }       // one window for all stocks
        d->cfg_x_guard = 0; d->cfg_qty = 100; d->cfg_en = c.en; d->cfg_sig_en = c.sig; d->cfg_sig_edge = CData(c.edge);
        d->cfg_max_qty = d->cfg_max_exp = ~0u;
        d->kill = 0; d->exp_clr = 0; d->in_valid = 0;
        for (size_t i = 0; i < N_SYM; i++) {
            const auto* w = reinterpret_cast<const uint8_t*>(c.watch[i].data());
            d->cfg_watch[2 * i + 1] = IData(get(w, 4));
            d->cfg_watch[2 * i] = IData(get(w + 4, 4));
        }
        d->rst = 1;
        for (int i = 0; i < 4; i++) clock();
        d->rst = 0;
        for (uint64_t i = 0; !d->ready; i++) { clock(); if (i > 2 * N_SET) fail("the book never gets ready"); }
        for (int i = 0; i < 300; i++) clock();                               // tables of prices and thresholds
        everything();
    }

    // one clock cycle with m offered; true if it was accepted
    bool edge(const Msg* m) {
        d->in_valid = m != nullptr;
        if (m) {
            d->in_len = m->len;
            for (int w = 0; w < 9; w++) d->in_data[8 - w] = IData(get(&m->b[size_t(4 * w)], 4));
            d->in_ts = st.msgs & 0xFF'FFFF'FFFF;
        }
        d->clk = 0;
        d->eval();
        if (d->in_ready == bubble) fail(bubble ? "ready in the second slot of a replace" : "not ready for a message");
        const bool took = m && d->in_ready;
        d->clk = 1;
        d->eval();
        now++;
        bubble = false;
        if (took) {
            const Fields f = decode(*m, cfg);
            q.push_back({*m, f, now, st.msgs++});
            bubble = f.t == 'U' && f.len_ok;
            last.push_back(f);
            if (last.size() > 24) last.pop_front();
        }
        settle();
        return took;
    }
    void offer(const Msg& m) { while (!edge(&m)) {} }
    void idle(int n) { while (n--) edge(nullptr); }
    void finish() { idle(8); everything(); }

    // Accepted at edge p: refused or ignored is reported at p + 2, the book is written at p + 3, for a replace in two steps, p + 3 and p + 4.
    // A replace whose new order is refused is both: reported at p + 2, and the old order goes at p + 3.
    void settle() {
        done = nullptr;
        sent = false;
        if (!q.empty() && now >= q.front().at + 3) {
            Pend& p = q.front();
            const Fields& f = p.f;
            bool finished = true;
            if (p.changes) {
                const bool is_add = f.t == 'A' || f.t == 'F';
                Order o;
                if (is_add) o = {f.sym, f.side, f.px, f.shs};
                else if (now == p.at + 3) moving = o = held.ord.at(f.ref);
                else o = moving;
                if (!is_add && now == p.at + 3) {
                    Ladder& l = held.lad[o.sym][o.side];
                    const size_t n = l.size();
                    size_t rank = 0;
                    if (n > 4) { uint32_t px; Level v; while (rank < 4 && held.best(o.sym, o.side, rank, px, v) && px != o.px) rank++; }
                    held.remove(f.ref, f.t == 'D' || f.t == 'U' ? ~0ull : f.shs);
                    if (n > 4 && rank < 4 && l.size() < n) st.refills++;
                    finished = f.t != 'U' || p.why != OK;
                } else {
                    if (!is_add) { o.px = f.px; o.shs = f.shs; }
                    held.insert(is_add ? f.ref : f.ref2, o);
                    st.deepest = std::max(st.deepest, held.lad[o.sym][o.side].size());
                }
                compare(o.sym);
                if (finished) {
                    st.updates++;
                    sent = trig.fires(held, cfg, o.sym);
                    st.orders += sent;
                    pulses(o.sym, p.no);
                }
            }
            if (finished) { Trigger::hear(trig.trading, p.m, cfg); st.refused += p.why != OK && p.why != IGNORED; done_msg = p; done = &done_msg; q.pop_front(); }
        }
        if ((done && done->changes) != bool(d->tob_valid)) fail(d->tob_valid ? "a book update nobody asked for" : "no book update");
        if (sent != bool(d->ord_valid)) fail(sent ? "no order" : "an order nobody asked for");
        if (d->rej_valid) fail("the risk gate refused an order with every limit open");
        int why = OK;
        if (!q.empty() && now == q.front().at + 2) {
            Pend& p = q.front();
            why = p.why = held.refuse(p.f);
            Trigger::hear(trading, p.m, cfg);
            p.changes = why == OK || (p.f.t == 'U' && p.f.len_ok && held.ord.count(p.f.ref));     // on the exchange the old order is gone in any case
        }
        const bool drop = why != OK && why != IGNORED;
        if (drop != bool(d->drop_valid) || (drop && d->drop_reason != why)) fail("refused: expected reason %d, design %d", drop ? why : 0, d->drop_valid ? d->drop_reason : 0);
        if ((why == IGNORED) != bool(d->ign_valid)) fail("ignored message not reported as such");
        if (d->trading != bits(trading)) fail("which stocks trade: expected %02x, design %02x", bits(trading), d->trading);
        if (now >= full_at) everything();
        if (done && hook) hook(*done);
    }
    Order moving{};                                                          // the order a replace is moving

    void pulses(int sym, uint64_t no) {
        uint32_t bp = 0, ap = 0;
        Level l;
        const bool bv = held.best(sym, BID, 0, bp, l), av = held.best(sym, ASK, 0, ap, l);
        if (d->tob_sym != sym || d->tob_bid_vld != bv || d->tob_ask_vld != av || d->tob_bid_px != bp || d->tob_ask_px != ap)
            fail("best prices: expected bid %u ask %u, design bid %u ask %u", bp, ap, d->tob_bid_px, d->tob_ask_px);
        if (sent && (d->ord_sym != sym || cfg.px(d->ord_lvl) != ap || d->ord_ts != (no & 0xFF'FFFF'FFFF) || d->ord_qty != 100)) fail("wrong order");
    }

    static unsigned count(uint32_t n) { return (n == 1) << 14 | (n & (N_ORD - 1)); }        // {exactly one, n}

    void compare(int sym, int side) {
        const int g = 2 * sym + side;
        uint64_t occ = 0;
        int k = 0;
        auto level = [&](uint32_t px, const Level& l) {
            const int lv = int((px - cfg.base) / TICK);
            occ |= 1ull << lv;
            if (v.shares[g][lv] != l.shs || v.orders[g][lv] != count(l.n))
                fail("stock %d %s level %d: expected %llu shares in %u orders, design %llu in %u", sym, side ? "ask" : "bid", lv, (unsigned long long)l.shs, l.n,
                     (unsigned long long)v.shares[g][lv], v.orders[g][lv] & unsigned(N_ORD - 1));
            const bool have = k < 4 && *v.best_vld[k] >> g & 1;
            if (k < 4 && (!have || v.best_lvl[k][g] != lv)) fail("stock %d %s: best level number %d should be %d, design %d%s", sym, side ? "ask" : "bid", k + 1, lv, v.best_lvl[k][g], have ? "" : " (invalid)");
            if (k < 3 && (v.best_shares[k][g] != l.shs || v.best_orders[k][g] != count(l.n)))
                fail("stock %d %s: size of best level number %d should be %llu, design %llu", sym, side ? "ask" : "bid", k + 1, (unsigned long long)l.shs, (unsigned long long)v.best_shares[k][g]);
            k++;
        };
        const Ladder& s = held.lad[sym][side];
        if (side == ASK) for (auto i = s.begin(); i != s.end(); ++i) level(i->first, i->second);
        else             for (auto i = s.rbegin(); i != s.rend(); ++i) level(i->first, i->second);
        for (; k < 4; k++) if (*v.best_vld[k] >> g & 1) fail("stock %d %s: only %zu levels, but best level number %d is %d in the design", sym, side ? "ask" : "bid", s.size(), k + 1, v.best_lvl[k][g]);
        if (v.occupied[g] != occ) fail("stock %d %s: occupancy bits", sym, side ? "ask" : "bid");
    }
    void compare(int sym) {
        uint32_t px;
        Level b, a;
        compare(sym, BID);
        compare(sym, ASK);
        if (held.best(sym, BID, 0, px, b) && held.best(sym, ASK, 0, px, a) && v.best_total[sym] != ((a.shs + b.shs) & 0xFF'FFFF)) fail("stock %d: total of the two best sizes", sym);
    }
    void everything() {
        full_at = now + 4096;
        for (int s = 0; s < N_SYM; s++) {
            compare(s);
            for (const int side : {BID, ASK})
                for (int l = 0; l < N_LVL; l++)
                    if (!held.lad[s][side].count(cfg.px(l)) && (v.shares[2 * s + side][l] || v.orders[2 * s + side][l])) fail("stock %d: empty level %d is not zero", s, l);
        }
    }

    __attribute__((format(printf, 2, 3))) [[noreturn]] void fail(const char* fmt, ...) {
        std::printf("FAIL after %llu messages: ", (unsigned long long)st.msgs);
        va_list a;
        va_start(a, fmt);
        std::vprintf(fmt, a);
        va_end(a);
        std::printf("\n  the last messages, newest at the bottom (the design is up to three behind):\n");
        for (const Fields& f : last) std::printf("    %s\n", text(f, cfg).c_str());
        std::exit(1);
    }
};

std::string commas(uint64_t v) {
    std::string s = std::to_string(v);
    for (int i = int(s.size()) - 3; i > 0; i -= 3) s.insert(size_t(i), ",");
    return s;
}
const char* name(int side) { return side == ASK ? "ask" : "bid"; }
uint64_t new_ref(Rng& g, uint64_t set) { return g() >> 1 << 12 | set; }      // the other bits at random
uint64_t new_ref(Rng& g, uint64_t set, const std::vector<uint64_t>& others) {   // and not the key of any of these
    for (;;) if (const uint64_t r = new_ref(g, set); std::none_of(others.begin(), others.end(), [&](uint64_t x) { return x % N_KEY == r % N_KEY; })) return r;
}

// remove a whole order in one of the five ways a feed (or a damaged one) can do it
Msg gone(Rng& g, uint64_t ref, uint32_t rem) {
    switch (below(g, 5)) {
    case 0: return take('E', ref, rem);
    case 1: return take('C', ref, rem);
    case 2: return take('X', ref, rem);
    case 3: return take('E', ref, rem + 1 + uint32_t(below(g, 9)));          // more than is left: the documented clamp
    default: return del(ref);
    }
}

// ------------------------------------------------------------------------------------------------ walk
// Seven levels: the four cached ones and up to three behind them, so that the search for the next one has something to choose from.  The first and
// the last level of the window are always among them: 0 is also what the search returns when there is no fifth level, so it is what an invalid
// second to fourth level ends up holding.
void walk(Bench& b, int side, int orders, int cycles, uint64_t seed) {
    constexpr int L = 7, OPS = 3 * L + 1, IDLE = 3 * L;                      // op = 3 * level + {0 add, 1 remove, 2 reduce}
    Rng g(seed);
    Cfg c;
    b.reset(c);
    const int sym = int(below(g, N_SYM)), base = orders + 1;
    std::vector<int> inner(N_LVL - 2), at{0, N_LVL - 1};
    std::iota(inner.begin(), inner.end(), 1);
    std::shuffle(inner.begin(), inner.end(), g);
    at.insert(at.end(), inner.begin(), inner.begin() + L - 2);
    std::sort(at.begin(), at.end());
    b.offer(add(new_ref(g, 4000), 1 - side, 777, c.watch[size_t(sym)], c.px(int(below(g, N_LVL)))));       // something on the other side

    std::array<int, L> pw{};
    size_t states = 1;
    for (int i = 0; i < L; i++) { pw[size_t(i)] = int(states); states *= size_t(base); }
    auto cnt = [&](int s, int i) { return s / pw[size_t(i)] % base; };
    auto next = [&](int s, int op) {                                         // state after op, or -1 if it is impossible
        if (op == IDLE) return s;
        const int i = op / 3, n = cnt(s, i);
        if (op % 3 == 0) return n < orders ? s + pw[size_t(i)] : -1;
        return n == 0 ? -1 : op % 3 == 1 ? s - pw[size_t(i)] : s;
    };
    // how many histories exist
    std::vector<uint64_t> ways(states, 1);
    for (int k = 0; k < cycles; k++) {
        std::vector<uint64_t> w(states, 0);
        for (size_t s = 0; s < states; s++) for (int op = 0; op < OPS; op++) if (const int n = next(int(s), op); n >= 0) w[s] += ways[size_t(n)];
        ways = w;
    }
    uint64_t total = 0, seen = 0;
    for (const uint64_t w : ways) total += w;
    size_t span = states;
    for (int k = 0; k < cycles; k++) span *= size_t(OPS);
    std::vector<uint64_t> hit(span / 64 + 1);

    struct O { uint64_t ref; uint32_t rem; };
    std::array<std::vector<O>, L> live;
    int s = 0;
    std::deque<std::pair<int, int>> past(size_t(cycles - 1), {0, IDLE});     // (state before, op)
    const uint64_t first = b.now;
    while (seen < total) {
        size_t pre = size_t(past.empty() ? s : past.front().first);
        for (const auto& p : past) pre = pre * size_t(OPS) + size_t(p.second);
        int fresh[OPS], any[OPS], nf = 0, na = 0;
        for (int op = 0; op < OPS; op++) {
            if (next(s, op) < 0) continue;
            any[na++] = op;
            const size_t i = pre * size_t(OPS) + size_t(op);
            if (!(hit[i / 64] >> (i % 64) & 1)) fresh[nf++] = op;
        }
        const int op = nf ? fresh[below(g, uint64_t(nf))] : any[below(g, uint64_t(na))];
        if (nf) { const size_t i = pre * size_t(OPS) + size_t(op); hit[i / 64] |= 1ull << (i % 64); seen++; }
        past.emplace_back(s, op);
        past.pop_front();
        s = next(s, op);
        if (op == IDLE) { b.edge(nullptr); continue; }
        const int i = op / 3;
        auto& v = live[size_t(i)];
        Msg m;
        if (op % 3 == 0) {                                                   // at most 14 orders in four sets: a place is used again soon
            std::vector<uint64_t> all;
            for (const auto& l : live) for (const O& o : l) all.push_back(o.ref);
            uint64_t set = below(g, 4);
            while (std::count_if(all.begin(), all.end(), [&](uint64_t r) { return r % N_SET == set; }) == int(N_WAY)) set = (set + 1) % 4;
            v.push_back({new_ref(g, set, all), 1000 + uint32_t(below(g, 100'000))});
            m = add(v.back().ref, side, v.back().rem, c.watch[size_t(sym)], c.px(at[size_t(i)]), chance(g, 0.1));
        } else {
            const size_t k = below(g, v.size());
            if (op % 3 == 1) { m = gone(g, v[k].ref, v[k].rem); v.erase(v.begin() + long(k)); }
            else {
                const uint32_t q = 1 + uint32_t(below(g, std::min(7u, v[k].rem - 1)));
                if (v[k].rem < 2) { std::printf("walk: an order ran dry\n"); std::exit(2); }
                m = take("ECX"[below(g, 3)], v[k].ref, q);
                v[k].rem -= q;
            }
        }
        if (!b.edge(&m)) b.fail("a message was not taken in its cycle");
    }
    b.finish();
    std::printf("walk %s, up to %d orders a level: all %s histories of %d cycles on 0 to 7 levels, %s cycles, %s levels refilled from behind the fourth\n",
                name(side), orders, commas(total).c_str(), cycles, commas(b.now - first).c_str(), commas(b.st.refills).c_str());
}

// ------------------------------------------------------------------------------------------------ fives
// Four levels occupied, every fifth one put in and taken out: over all fours that is every five, with each of its members the one that goes.
void fives(Bench& b, int side, uint64_t part, uint64_t parts) {
    Rng g(part * 2 + uint64_t(side) + 100);
    Cfg c;
    b.reset(c);
    constexpr uint64_t FOURS = 635'376;                                      // 64 over 4
    const uint64_t from = FOURS * part / parts, to = FOURS * (part + 1) / parts;
    const int sym = int(part % N_SYM);
    const std::string& w = c.watch[size_t(sym)];
    auto size = [&] { return 1 + uint32_t(below(g, 1'000'000)); };
    std::array<int, 4> t{0, 1, 2, 3}, on{};
    std::array<uint64_t, 4> ref{};
    bool filled = false;
    for (uint64_t n = 0; n < to; n++) {
        if (n >= from) {
            for (size_t i = 0; i < 4; i++) {
                if (!filled) { ref[i] = new_ref(g, i); b.offer(add(ref[i], side, size(), w, c.px(t[i]))); }
                else if (on[i] != t[i]) { const uint64_t r = new_ref(g, i + 8 * below(g, 2)); b.offer(rep(ref[i], r, size(), c.px(t[i]))); ref[i] = r; }
            }
            filled = true;
            on = t;
            for (int x = 0; x < N_LVL; x++) {
                if (x == t[0] || x == t[1] || x == t[2] || x == t[3]) continue;
                const uint64_t r = new_ref(g, uint64_t(100 + x));
                const uint32_t q = size();
                b.offer(add(r, side, q, w, c.px(x)));
                b.offer(gone(g, r, q));
            }
        }
        for (int i = 3; i >= 0; i--)                                         // next four in lexicographic order
            if (t[size_t(i)] < N_LVL - 4 + i) {
                t[size_t(i)]++;
                for (int k = i + 1; k < 4; k++) t[size_t(k)] = t[size_t(k - 1)] + 1;
                break;
            }
    }
    b.finish();
    std::printf("fives %s, part %llu of %llu: %s fours, %s messages, %s levels refilled from behind the fourth\n", name(side), (unsigned long long)part + 1,
                (unsigned long long)parts, commas(to - from).c_str(), commas(b.st.msgs).c_str(), commas(b.st.refills).c_str());
}

// ------------------------------------------------------------------------------------------------ nearest
// All (fourth, fifth, sixth) best levels, with random levels in front and behind.  Two of the first four go: the fifth has to come, then the sixth.
void nearest(Bench& b, int side, uint64_t seed) {
    Rng g(seed);
    Cfg c;
    b.reset(c);
    uint64_t cases = 0;
    for (int p = 3; p < N_LVL; p++) for (int q = p + 1; q < N_LVL; q++) for (int r = q + 1; r < N_LVL; r++) {
        std::vector<int> rank;                                               // 0 = best price of the window
        while (rank.size() < 3) { const int x = int(below(g, uint64_t(p))); if (std::find(rank.begin(), rank.end(), x) == rank.end()) rank.push_back(x); }
        rank.insert(rank.end(), {p, q, r});
        const double fill = double(below(g, 4)) / 4;
        for (int x = r + 1; x < N_LVL; x++) if (chance(g, fill)) rank.push_back(x);
        const std::string& w = c.watch[below(g, N_SYM)];
        std::vector<std::pair<uint64_t, uint32_t>> o;                        // by rank position
        for (size_t i = 0; i < rank.size(); i++) o.emplace_back(new_ref(g, i), 1 + uint32_t(below(g, 1000)));
        std::vector<size_t> in(rank.size());
        for (size_t i = 0; i < in.size(); i++) in[i] = i;
        std::shuffle(in.begin(), in.end(), g);
        for (const size_t i : in) b.offer(add(o[i].first, side, o[i].second, w, c.px(side == ASK ? rank[i] : N_LVL - 1 - rank[i])));
        std::vector<size_t> out(4);
        for (size_t i = 0; i < 4; i++) out[i] = i;
        std::shuffle(out.begin(), out.end(), g);
        for (size_t i = 4; i < in.size(); i++) out.push_back(i);
        std::shuffle(out.begin() + 2, out.end(), g);
        for (const size_t i : out) b.offer(gone(g, o[i].first, o[i].second));
        cases++;
    }
    b.finish();
    std::printf("nearest %s: %s triples of fourth, fifth and sixth level, %s messages, %s levels refilled, up to %zu levels\n", name(side), commas(cases).c_str(),
                commas(b.st.msgs).c_str(), commas(b.st.refills).c_str(), b.st.deepest);
}

// ------------------------------------------------------------------------------------------------ deep
struct Deep {
    struct O { int row = 0, lvl = 0; uint32_t rem = 0; size_t in_live = 0; };
    Rng g;
    const Cfg& c;
    Held h;                                                                  // the design's book once every message so far is through: the next one is chosen to hurt it
    std::unordered_map<uint64_t, O> o;
    std::vector<uint64_t> live;
    std::vector<uint64_t> at[2 * N_SYM][N_LVL];
    int hot = 0;                                                             // the row most messages are about
    double p_hot = 0.8, p_add = 0.5, p_top = 0.5, p_odd = 0.03;
    uint64_t sets = N_SET;                                                   // so many sets of the table are in use: few are full all the time
    int left = 0;
    double p_halt = 0;
    std::array<bool, N_SYM> trading = c.trading;
    uint64_t prev = 0, prev2 = 0;                                            // references of the two messages in front
    Deep(uint64_t seed, const Cfg& cfg) : g(seed), c(cfg) { h.c = &c; }

    void in(uint64_t ref, int row, int lvl, uint32_t q) {
        o[ref] = {row, lvl, q, live.size()};
        live.push_back(ref);
        at[row][lvl].push_back(ref);
        h.insert(ref, {row / 2, row % 2, c.px(lvl), q});
    }
    void out(uint64_t ref) {
        const O x = o.at(ref);
        std::erase(at[x.row][x.lvl], ref);
        live[x.in_live] = live.back();
        o.at(live.back()).in_live = x.in_live;
        live.pop_back();
        o.erase(ref);
        h.remove(ref, ~0ull);
    }
    void note(const Msg& m) {                                                // m is on its way
        const Fields f = decode(m, c);
        const int why = h.refuse(f);
        prev2 = prev;
        prev = f.t == 'U' && why == OK ? f.ref2 : f.ref;
        const int lvl = int((f.px - c.base) / TICK);
        if (f.t == 'A' || f.t == 'F') { if (why == OK) in(f.ref, 2 * f.sym + f.side, lvl, f.shs); return; }
        if (!f.known || !f.len_ok || (f.t != 'U' && why != OK) || !o.count(f.ref)) return;
        const O x = o.at(f.ref);
        if (f.t != 'D' && f.t != 'U' && f.shs < x.rem) { o.at(f.ref).rem -= f.shs; h.remove(f.ref, f.shs); return; }
        out(f.ref);
        if (f.t == 'U' && why == OK) in(f.ref2, x.row, lvl, f.shs);
    }
    int best(int row, int skip = 0) const {                                  // level, -1 if there are not that many
        for (int k = 0; k < N_LVL; k++) { const int l = row % 2 ? k : N_LVL - 1 - k; if (!at[row][l].empty() && skip-- == 0) return l; }
        return -1;
    }
    uint32_t shares() { const uint64_t k = below(g, 20); return k == 0 ? ~0u - uint32_t(below(g, 3)) : k < 4 ? 1 : 1 + uint32_t(below(g, k < 12 ? 100 : 1'000'000)); }
    int row() { return chance(g, p_hot) ? hot : int(below(g, 2 * N_SYM)); }
    int level(int row) {                                                     // half of them close to the best one
        // with the microprice on, bids stay below asks: in a crossed book there is no signal, so nothing would depend on sizes and spread
        const int lo = c.sig && row % 2 ? N_LVL / 2 : 0, hi = c.sig && !(row % 2) ? N_LVL / 2 - 1 : N_LVL - 1, b = best(row);
        if (b < 0 || chance(g, 0.5)) return lo + int(below(g, uint64_t(hi - lo + 1)));
        return std::clamp(b + int(below(g, 13)) - 6, lo, hi);
    }
    uint64_t fresh() {                                                       // a new reference: often next to the messages in front, now and then with a key in use there
        const uint64_t set = chance(g, 0.3) ? (chance(g, 0.5) ? prev : prev2) % N_SET : below(g, sets) * 1365 % N_SET, r = new_ref(g, set);
        const auto& s = h.set[set];
        return !s.empty() && chance(g, 0.05) ? r / N_KEY * N_KEY + s[below(g, s.size())] % N_KEY : r;
    }
    uint64_t victim() {
        if (o.count(prev) && chance(g, 0.15)) return prev;
        const int r = row();
        if (chance(g, p_top)) { const int l = best(r, int(below(g, chance(g, 0.5) ? 1 : 5))); if (l >= 0) return at[r][l][below(g, at[r][l].size())]; }
        return live[below(g, live.size())];
    }
    Msg enter(uint64_t ref) {                                                // a new order; refused if its set is full or has the key
        const int r = row();
        return add(ref, r % 2, shares(), c.watch[size_t(r / 2)], c.px(level(r)), chance(g, 0.1));
    }
    Msg change(uint64_t ref) {                                               // of a stored order
        const O x = o.at(ref);
        const uint64_t k = below(g, 10);
        if (k < 2 && x.rem > 1) return take("ECX"[below(g, 3)], ref, 1 + uint32_t(below(g, x.rem - 1)));              // a part of it
        if (k < 5) {                                                         // replace: the same reference, another one in its set, one that is in use, or any
            const uint64_t to = chance(g, 0.1) ? ref : chance(g, 0.3) ? new_ref(g, ref % N_SET) : chance(g, 0.1) ? live[below(g, live.size())] : fresh();
            return rep(ref, to, shares(), c.px(chance(g, 0.2) ? x.lvl : level(x.row)));
        }
        return x.rem > ~0u - 10 ? del(ref) : gone(g, ref, x.rem);
    }
    Msg about(uint64_t ref) {                                                // whether the table has it or not
        switch (below(g, 6)) {
        case 0: case 1: return enter(ref);
        case 2: return del(ref);
        case 3: return take("ECX"[below(g, 3)], ref, 1);
        case 4: return take('X', ref, 0);
        default: return rep(ref, fresh(), 5, c.px(level(row())));
        }
    }
    Msg refused() {                                                          // for a reason other than the table; needs a live order
        const std::string& w = c.watch[below(g, N_SYM)];
        const uint64_t ref = o.count(prev) && chance(g, 0.3) ? prev : live[below(g, live.size())];
        Msg m;
        switch (below(g, 14)) {
        case 0: return add(ref, ASK, 5, w, c.px(3));                                             // same reference again
        case 1: return add(ref ^ 1ull << (24 + below(g, 40)), BID, 5, w, c.px(4));               // its set and key, another reference
        case 2: return add(fresh(), ASK, 5, w, c.px(N_LVL + int(below(g, 9))));                  // outside the window
        case 3: return add(fresh(), BID, 5, w, c.px(9) + 1 + uint32_t(below(g, 99)));            // between two ticks
        case 4: return add(fresh(), BID, 0, w, c.px(9));
        case 5: return add(fresh(), BID, 5, "IBM     ", c.px(9));
        case 6: m = add(fresh(), BID, 5, w, c.px(9)); m.b[19] = 'X'; return m;
        case 7: return take('E', ref, 0);
        case 8: return del(ref ^ 1ull << (12 + below(g, 52)));
        case 9: {                                                                                // the old order goes, no new one comes
            const uint64_t r = new_ref(g, ref % N_SET);
            return std::array{rep(ref, r, 5, c.px(N_LVL)), rep(ref, r, 5, c.px(9) + 1 + uint32_t(below(g, 99))), rep(ref, r, 0, c.px(5))}[below(g, 3)];
        }
        case 10: m = del(ref); m.len = 20; return m;                                             // wrong lengths
        case 11: m = rep(ref, new_ref(g, ref % N_SET), 5, c.px(5)); m.len = chance(g, 0.5) ? 34 : 36; return m;
        case 12: m = take('E', ref, 1); m.len = 30; return m;
        default: return rep(ref ^ 1ull << (12 + below(g, 52)), fresh(), 5, c.px(5));
        }
    }
    Msg halt() {                                                             // ends one more often than it begins one, and one in four must change nothing
        const size_t s = chance(g, 0.6) ? size_t(hot / 2) : size_t(below(g, N_SYM));
        Msg m = action(c.watch[s], chance(g, trading[s] ? 0.3 : 0.6) ? 'T' : chance(g, 0.7) ? "HPQ"[below(g, 3)] : char('T' ^ 1 << below(g, 8)));       // or not quite a T
        switch (below(g, 16)) {
        case 0: m.len = 24; break;
        case 1: m.len = 26; break;
        case 2: m.b[11 + below(g, 8)] ^= uint8_t(1 << below(g, 8)); break;       // another stock, only just
        case 3: m.b[0] = "hRPI"[below(g, 4)]; break;
        default: break;
        }
        return m;
    }
    Msg next() {
        if (left-- <= 0) {                                                   // another phase: filling, emptying from the top, churning
            left = 20 + int(below(g, 1500));
            hot = int(below(g, 2 * N_SYM));
            p_hot = 0.5 + 0.5 * double(below(g, 11)) / 10;
            p_add = std::array<double, 5>{0.9, 0.7, 0.5, 0.3, 0.05}[below(g, 5)];
            p_top = double(below(g, 11)) / 10;
            sets = std::array<uint64_t, 4>{3, 40, 700, N_SET}[below(g, 4)];
            p_halt = std::array<double, 4>{0, 0.002, 0.02, 0.2}[below(g, 4)];
        }
        const Msg m = chance(g, p_halt) ? halt() : pick();
        note(m);
        Trigger::hear(trading, m, c);
        return m;
    }
    Msg pick() {
        if (chance(g, 0.06)) return about(chance(g, 0.7) ? prev : prev2);
        if (!live.empty() && chance(g, p_odd)) return refused();
        if (chance(g, 0.01)) return start("SRPQ"[below(g, 4)], 12, g());
        return live.empty() || (live.size() < 12'000 && chance(g, p_add)) ? enter(fresh()) : change(victim());
    }
};

void deep(Bench& b, uint64_t seed, uint64_t messages) {
    Cfg c;
    Rng g(seed);
    c.en = true;
    c.sig = seed % 2;
    c.buy = c.px(c.sig ? N_LVL - 1 : int(below(g, N_LVL)));
    c.edge = 1 + uint32_t(below(g, 15));
    for (bool& x : c.trading) x = chance(g, 0.5);
    b.reset(c);
    Deep t(seed * 7919, c);
    double gaps = 0;
    for (uint64_t i = 0; i < messages; i++) {
        if (i % 5000 == 0) gaps = below(g, 3) ? 0 : 0.3;
        while (gaps > 0 && chance(g, gaps)) b.edge(nullptr);
        b.offer(t.next());
    }
    // everything goes, best level first or in any order: the design has to be empty again
    while (!t.live.empty()) {
        const int row = int(below(g, 2 * N_SYM)), l = t.best(row);
        const Msg m = del(l >= 0 && seed % 3 ? t.at[row][l][0] : t.live[below(g, t.live.size())]);
        t.note(m);
        b.offer(m);
    }
    b.finish();
    if (!b.held.ord.empty()) b.fail("the book is not empty at the end");
    std::printf("deep %llu: %s messages, %s updates, %s refused, %s orders sent, %s levels refilled from behind the fourth, up to %zu levels\n", (unsigned long long)seed,
                commas(b.st.msgs).c_str(), commas(b.st.updates).c_str(), commas(b.st.refused).c_str(), commas(b.st.orders).c_str(), commas(b.st.refills).c_str(), b.st.deepest);
}

// ------------------------------------------------------------------------------------------------ tour
// A walk through every history of N consecutive steps, out of O kinds, from every state that can be reached.
struct Tour {
    size_t O, N;
    std::vector<size_t> pw, run;                                             // pw[k]: O to the power of k; run[k]: the state k steps ago and the steps since
    std::vector<uint64_t> hit;
    std::vector<std::vector<uint32_t>> left;                                 // [k][a state and k steps]: how many histories that begin like this are still to come
    uint64_t seen = 0;
    // the last N - 1 steps have been of kind 0 and have left the state as it is
    Tour(size_t kinds, size_t steps, size_t states, size_t now) : O(kinds), N(steps), pw(N + 1, 1), run(N, now), left(N) {
        for (size_t k = 1; k <= N; k++) pw[k] = pw[k - 1] * O;
        hit.resize(states * pw[N] / 64 + 1);
        for (size_t k = 0; k < N; k++) { left[k].assign(states * pw[k], uint32_t(pw[N - k])); run[k] *= pw[k]; }
    }
    // the next step: one that is new here, if there is one, and of those the one behind which most is still to come.  after(step): the state it leads to
    template <class F> size_t next(size_t from, F after) {
        const bool open = left[N - 1][run[N - 1]] > 0;
        std::array<uint32_t, 8> best{};
        size_t op = O;
        for (size_t i = 0; i < O; i++) {
            const size_t x = (from + i) % O, h = run[N - 1] * O + x;
            if (open && (hit[h / 64] >> (h % 64) & 1)) continue;
            std::array<uint32_t, 8> rest{};
            for (size_t k = N - 1; k > 0; k--) rest[N - 1 - k] = left[k][run[k - 1] * O + x];
            rest[N - 1] = ~0u;
            if (op < O && rest < best) continue;
            rest[N - 1] = left[0][after(x)];
            if (op == O || rest > best) { best = rest; op = x; }
        }
        if (open) {
            const size_t h = run[N - 1] * O + op;
            hit[h / 64] |= 1ull << (h % 64);
            for (size_t k = 0; k < N; k++) left[k][h / pw[N - k]]--;
            seen++;
        }
        for (size_t k = N - 1; k > 0; k--) run[k] = run[k - 1] * O + op;
        run[0] = after(op);
        return op;
    }
};

// ------------------------------------------------------------------------------------------------ moves
// Replaces among all other messages about the same few orders: every history of CYCLES consecutive steps from every state of the table.  A message meets at
// most the three slots in front of it in the pipeline, so CYCLES = 4 has everything that the last one can meet there.  Sizes are random.
//   REFS 3   one set of the table: two references with the same key and one with another; one refused kind of new order, the reason at random
//   REFS 4   and a fourth in a set of its own; a price that does not fit and 0 shares apart
//   PLACES   of the four places in that set 1 or 2 are left for them, orders of another stock have the rest.  With 1, each shuts out the other two
// One stock and one side with two levels.  Sell orders: the better level is below the threshold.  Buy orders: the microprice against one large sell order.
void moves(Bench& b, int side, int refs, int cycles, uint64_t seed, int places) {
    struct Op { char t; int ref, to, what; };                                // what: 0, 1 = level of the new order, 2 = refused (REFS 4: its price), 3 = 0 shares
    struct Slot { int ref = -1, lvl = 0; uint32_t rem = 0; };
    Rng g(seed);
    Cfg c;
    c.en = true;
    c.sig = side == BID;
    c.buy = c.px(c.sig ? N_LVL - 1 : 30);
    b.reset(c);
    const int sym = int(below(g, N_SYM)), at[2] = {side == ASK ? 20 : 40, side == ASK ? 40 : 20};
    const std::string& w = c.watch[size_t(sym)];
    if (side == BID) b.offer(add(new_ref(g, 4000), ASK, 20'000, w, c.px(41)));
    const uint64_t first_ref = new_ref(g, below(g, N_SET / 2));              // they differ in one bit each: of the tag behind the key, of the key, of the set
    const std::array<uint64_t, 4> ref{first_ref, first_ref ^ 1ull << (24 + below(g, 40)), first_ref ^ 1ull << (12 + below(g, 12)), first_ref ^ 1ull << below(g, 11)};
    std::vector<uint64_t> others(ref.begin(), ref.end());
    for (uint64_t i = 0; i < N_WAY; i++) { others.push_back(new_ref(g, first_ref % N_SET, others)); b.offer(add(others.back(), below(g, 2) ? ASK : BID, 9, c.watch[size_t(sym + 1) % N_SYM], c.px(9))); }
    std::shuffle(others.begin() + 4, others.end(), g);                       // so that any of the places may be free
    for (int i = 0; i < places; i++) b.offer(del(others[size_t(4 + i)]));

    std::vector<Op> ops{{'-', 0, 0, 0}};
    for (int r = 0; r < refs; r++) {
        for (const int l : {0, 1}) ops.push_back({'A', r, 0, l});
        ops.push_back({'D', r, 0, 0});
        ops.push_back({'X', r, 0, 0});                                       // one share less
        for (int to = 0; to < refs; to++) for (int k = 0; k < refs; k++) ops.push_back({'U', r, to, k});     // 3 or 4 kinds
    }
    using State = std::array<Slot, 3>;                                       // the order with the first key, with the second one, in the other set
    const size_t O = ops.size(), N = size_t(cycles), states = size_t((places == 1 ? 7 : 15) * (refs == 3 ? 1 : 3)), CODES = 45;
    State now{};
    auto at_ref = [](int r) { return size_t(r < 2 ? 0 : r - 1); };
    auto fits = [&](const State& s, int r) { return s[at_ref(r)].ref < 0 && (r == 3 || (s[0].ref >= 0) + (s[1].ref >= 0) < places); };
    auto step = [&](State& s, const Op& x, uint32_t q) {                     // what the design has to store
        Slot& o = s[at_ref(x.ref)];
        if (x.t == 'A') { if (fits(s, x.ref)) o = {x.ref, x.what, q}; return; }
        if (x.t == '-' || o.ref != x.ref) return;
        if (x.t == 'X') { o.rem--; return; }
        o.ref = -1;
        if (x.t == 'U' && x.what < 2 && fits(s, x.to)) s[at_ref(x.to)] = {x.to, x.what, q};
    };
    auto code = [&](const State& s) {
        auto one = [](const Slot& o, int first) { return size_t(o.ref < 0 ? 0 : 1 + 2 * (o.ref - first) + o.lvl); };
        return 9 * one(s[0], 0) + 3 * one(s[1], 2) + one(s[2], 3);
    };
    Tour tour(O, N, CODES, 0);
    const uint64_t total = states * tour.pw[N];
    for (int k = 1; k < cycles; k++) b.edge(nullptr);
    const uint64_t first = b.now;
    while (tour.seen < total) {
        const Op& x = ops[tour.next(below(g, O), [&](size_t i) { State then = now; step(then, ops[i], 0); return code(then); })];
        const uint32_t q = 1000 + uint32_t(below(g, 60'000));
        const Slot& o = now[at_ref(x.ref)];
        if (x.t == 'X' && o.ref == x.ref && o.rem < 3) { std::printf("moves: an order ran dry\n"); std::exit(2); }
        step(now, x, q);
        const uint64_t r = ref[size_t(x.ref)], to = ref[size_t(x.to)];
        if (x.t == '-') { if (b.bubble) b.edge(nullptr); b.edge(nullptr); }  // the second slot of a replace is no idle cycle
        else if (x.t == 'A') b.offer(add(r, side, q, w, c.px(at[x.what])));
        else if (x.t == 'D') b.offer(del(r));
        else if (x.t == 'X') b.offer(take('X', r, 1));
        else if (x.what < 2) b.offer(rep(r, to, q, c.px(at[x.what])));
        else {
            const uint64_t why = x.what == 3 ? 0 : refs == 4 ? 1 + below(g, 3) : below(g, 4);
            const uint32_t px = why < 1 ? c.px(at[0]) : why < 2 ? c.px(N_LVL + int(below(g, 9))) : why < 3 ? c.px(-1 - int(below(g, 9))) : c.px(at[0]) + 1 + uint32_t(below(g, 99));
            b.offer(rep(r, to, why ? q : 0, px));
        }
    }
    b.finish();
    std::printf("moves %s, %d references, %d places: all %s histories of %d consecutive steps from %zu states, %s cycles, %s orders sent\n", name(side), refs, places, commas(total).c_str(), cycles, states,
                commas(b.now - first).c_str(), commas(b.st.orders).c_str());
}

// ------------------------------------------------------------------------------------------------ halts
// Every history of STEPS consecutive cycles from every state, with 14 things that can happen in a cycle: nothing, a Trading Action for the stock or for
// another one, and everything that makes, moves or takes away a sell order below the threshold.  A Trading Action meets at most the three slots in front
// of it and behind it, so STEPS = 4 has everything that can happen between them.  Who trades is known here from the messages alone.
void halts(Bench& b, int steps, uint64_t seed) {
    enum { IDLE, STOP, GO, STOP2, GO2, CHEAP, DEAR, MOVE, PART, LOST, CHEAP2, SKIP, WRONG, NEAR, OPS };
    Rng g(seed);
    Cfg c;
    c.en = true;
    c.buy = c.px(30);
    b.reset(c);
    const size_t s1 = below(g, N_SYM), s2 = (s1 + 1 + below(g, N_SYM - 1)) % N_SYM;
    // state: the first stock's order (0 none, 1 below the threshold, 2 above), whether it trades; the second one's order (0 none, 1 below), whether it trades;
    // and for both whether the condition was true after the last update, which decides about the next order
    struct S { int o1 = 0, t1 = 1, f1 = 0, o2 = 0, t2 = 1, f2 = 0; };
    auto code = [](const S& s) { return size_t(((((s.o1 * 2 + s.t1) * 2 + s.f1) * 2 + s.o2) * 2 + s.t2) * 2 + s.f2); };
    constexpr size_t CODES = 96;
    auto after = [](S s, int op) {
        switch (op) {
        case STOP: s.t1 = 0; break;
        case GO: s.t1 = 1; break;
        case STOP2: s.t2 = 0; break;
        case GO2: s.t2 = 1; break;
        case CHEAP: s.o1 = s.o1 == 1 ? 0 : 1; s.f1 = s.o1 == 1 && s.t1; break;     // comes, goes, or takes the place of the dear one
        case DEAR: s.o1 = s.o1 == 2 ? 0 : 2; s.f1 = 0; break;
        case MOVE: if (s.o1) s.f1 = s.o1 == 1 && s.t1; break;                       // a replace on the same side of the threshold: one result, not one for each of its two steps
        case PART: if (s.o1) s.f1 = s.o1 == 1 && s.t1; break;
        case LOST: if (s.o1) { s.o1 = 0; s.f1 = 0; } break;                         // a replace whose new order cannot be stored
        case CHEAP2: s.o2 = !s.o2; s.f2 = s.o2 && s.t2; break;
        default: break;
        }
        return s;
    };
    // which states can be reached, and so how many histories there are
    std::vector<S> todo{S{}};
    std::vector<bool> known(CODES);
    known[code(S{})] = true;
    for (size_t i = 0; i < todo.size(); i++)
        for (int op = 0; op < OPS; op++) if (const S n = after(todo[i], op); !known[code(n)]) { known[code(n)] = true; todo.push_back(n); }

    S now;
    Tour tour(OPS, size_t(steps), CODES, code(now));
    const uint64_t total = todo.size() * tour.pw[size_t(steps)];
    uint64_t r1 = 0, r2 = 0, sent = 0, held_back = 0;
    for (int k = 1; k < steps; k++) b.edge(nullptr);
    const uint64_t first = b.now, orders = b.st.orders;
    while (tour.seen < total) {
        const int op = int(tour.next(below(g, OPS), [&](size_t x) { return code(after(now, int(x))); }));
        const std::string &w1 = c.watch[s1], &w2 = c.watch[s2];
        const uint32_t q = 1000 + uint32_t(below(g, 60'000));
        auto cheap = [&] { return c.px(int(below(g, 31))); };
        auto dear = [&] { return c.px(31 + int(below(g, N_LVL - 31))); };
        const S then = after(now, op);
        const uint64_t f = new_ref(g, 10 + below(g, 3), {r1, r2});
        switch (op) {
        case IDLE: if (b.bubble) b.edge(nullptr); b.edge(nullptr); break;
        case STOP: b.offer(action(w1, "HPQ"[below(g, 3)])); break;
        case GO: b.offer(action(w1, 'T')); break;
        case STOP2: b.offer(action(w2, "HPQ"[below(g, 3)])); break;
        case GO2: b.offer(action(w2, 'T')); break;
        case CHEAP: case DEAR:
            if (!now.o1) { r1 = f; b.offer(add(r1, ASK, q, w1, op == CHEAP ? cheap() : dear())); }
            else if (!then.o1) b.offer(del(r1));
            else { b.offer(rep(r1, f, q, op == CHEAP ? cheap() : dear())); r1 = f; }
            break;
        case MOVE: b.offer(rep(r1 ? r1 : f, now.o1 ? f : f ^ 1ull << 40, q, now.o1 == 1 ? cheap() : dear())); if (now.o1) r1 = f; break;
        case PART: b.offer(take("ECX"[below(g, 3)], now.o1 ? r1 : f, 1)); break;
        case LOST: b.offer(rep(now.o1 ? r1 : f, f ^ 1ull << 41, q, c.px(N_LVL))); break;
        case CHEAP2: if (now.o2) b.offer(del(r2)); else { r2 = f; b.offer(add(r2, ASK, q, w2, cheap())); } break;
        case SKIP: b.offer(start("SRYPQBIN"[below(g, 8)], 12, g())); break;
        case WRONG: { Msg m = action(w1, now.t1 ? 'H' : 'T', chance(g, 0.5) ? 24 : 26); if (chance(g, 0.3)) { m.len = 25; m.b[0] = 'h'; } b.offer(m); break; }
        case NEAR: { Msg m = action(chance(g, 0.5) ? w1 : w2, "THPQ"[below(g, 4)]); m.b[11 + below(g, 8)] ^= uint8_t(1 << below(g, 8)); b.offer(m); break; }
        }
        sent += (then.f1 && !now.f1) + (then.f2 && !now.f2);
        held_back += (op == CHEAP || op == MOVE) && then.o1 == 1 && !then.t1;
        now = then;
        if (!now.o1) r1 = 0;
    }
    b.finish();
    if (b.st.orders - orders != sent) b.fail("expected %llu orders, sent %llu", (unsigned long long)sent, (unsigned long long)(b.st.orders - orders));
    std::printf("halts: all %s histories of %d consecutive cycles from %zu states, %s cycles, %s orders sent and %s held back in a halt\n", commas(total).c_str(), steps, todo.size(),
                commas(b.now - first).c_str(), commas(sent).c_str(), commas(held_back).c_str());
}

// ------------------------------------------------------------------------------------------------ feed
// What an exchange can send, with plenty that the design cannot store: prices that drift out of the window and back, prices between its ticks, another
// stock, references that share their set or their key.  The design may lack orders, but each one it holds has to be on the exchange, with the same stock,
// side, price and shares.  So no level is larger than the real one, no best price is better, and nothing is left when the exchange's book is empty.
void feed(Bench& b, uint64_t seed, uint64_t messages) {
    struct Live { uint64_t ref; int sym, side; uint32_t rem; };              // sym 8: a stock that is not watched
    Cfg c;
    Rng g(seed * 104'729);
    c.en = true;
    c.sig = seed % 2;
    c.buy = c.px(c.sig ? N_LVL - 1 : 20 + int(below(g, 30)));
    c.edge = 1 + uint32_t(below(g, 15));
    b.reset(c);
    Book full;
    uint64_t alone = 0, have = 0, real = 0, serial = 0;                      // alone: old orders that went without a new one
    b.hook = [&](const Bench::Pend& p) {
        const int s = full.apply(p.f);
        alone += p.changes && p.why != OK;
        have += b.held.ord.size();
        real += full.ord.size();
        for (const uint64_t ref : {p.f.ref, p.f.ref2}) {
            const auto h = b.held.ord.find(ref), e = full.ord.find(ref);
            if (h != b.held.ord.end() && (e == full.ord.end() || h->second.sym != e->second.sym || h->second.side != e->second.side || h->second.px != e->second.px || h->second.shs != e->second.shs))
                b.fail("order #%llu of the design is not the exchange's", (unsigned long long)ref);
        }
        if (s < 0) return;
        for (const int side : {BID, ASK})
            for (const auto& [px, l] : b.held.lad[s][side]) {
                const auto e = full.lad[s][side].find(px);
                if (e == full.lad[s][side].end() || e->second.shs < l.shs || e->second.n < l.n) b.fail("stock %d %s: the design has more at price %u than the exchange", s, side ? "ask" : "bid", px);
            }
    };
    const uint64_t sets = std::array<uint64_t, 4>{12, 300, 2500, N_SET}[seed % 4], most = std::array<uint64_t, 4>{60, 1200, 2500, 4000}[seed % 4], keys = seed % 8 < 4 ? 4096 : 9;
    const double far = seed % 8 < 4 ? 52 : 14;                               // how far the middle of the prices drifts from the middle of the window
    const uint64_t moves = std::array<uint64_t, 4>{5, 2, 5, 1}[seed / 2 % 4]; // replaces, in tenths of what happens to an order
    std::vector<Live> live;
    std::array<double, N_SYM + 1> mid;
    mid.fill(32);
    auto fresh = [&] { return ++serial << 24 | below(g, keys) << 12 | below(g, sets); };           // never used twice
    auto size = [&] { return 1 + uint32_t(below(g, chance(g, 0.5) ? 200 : 50'000)); };
    auto price = [&](int sym, int side) {
        double& m = mid[size_t(sym)];
        m = std::clamp(m + double(below(g, 2001)) / 2000 - 0.5, 32 - far, 32 + far);
        const int k = int(below(g, 24));
        return c.px(int(m) + (side == ASK ? 1 + k : -k)) + (chance(g, 0.02) ? 1 + uint32_t(below(g, 99)) : 0);
    };
    double gaps = 0;
    for (uint64_t i = 0; i < messages; i++) {
        if (i % 5000 == 0) gaps = below(g, 3) ? 0 : 0.3;
        while (gaps > 0 && chance(g, gaps)) b.edge(nullptr);
        if (live.empty() || chance(g, live.size() < most ? 0.5 : 0.15)) {
            const Live x{fresh(), int(below(g, N_SYM + 1)), int(below(g, 2)), size()};
            live.push_back(x);
            b.offer(add(x.ref, x.side, x.rem, x.sym < N_SYM ? c.watch[size_t(x.sym)] : "IBM     ", price(x.sym, x.side), chance(g, 0.1)));
            continue;
        }
        const size_t k = below(g, live.size());
        Live& x = live[k];
        const uint64_t op = below(g, 10);
        if (op < moves) {
            const uint64_t old = x.ref;
            x.ref = fresh();
            x.rem = size();
            b.offer(rep(old, x.ref, x.rem, price(x.sym, x.side)));
        } else if (op < moves + 2 && x.rem > 1) {
            const uint32_t q = 1 + uint32_t(below(g, x.rem - 1));
            x.rem -= q;
            b.offer(take("ECX"[below(g, 3)], x.ref, q));
        } else {
            b.offer(chance(g, 0.5) ? del(x.ref) : take("ECX"[below(g, 3)], x.ref, x.rem));
            x = live.back();
            live.pop_back();
        }
    }
    std::shuffle(live.begin(), live.end(), g);
    for (const Live& x : live) b.offer(del(x.ref));
    b.finish();
    if (!full.ord.empty() || !b.held.ord.empty()) b.fail("%zu orders left on the exchange and %zu in the design", full.ord.size(), b.held.ord.size());
    std::printf("feed %llu: %s messages, %s updates, %s refused, %s old orders went without a new one, %s orders sent; the design held %.0f %% of the exchange's orders and nothing else\n",
                (unsigned long long)seed, commas(b.st.msgs).c_str(), commas(b.st.updates).c_str(), commas(b.st.refused).c_str(), commas(alone).c_str(), commas(b.st.orders).c_str(),
                100 * double(have) / double(real));
}

// ------------------------------------------------------------------------------------------------ stack
// The order count of a level is kept modulo 16,384 next to a flag "exactly one".  The levels behind must come up when the last order goes, not earlier.
void stack(Bench& b, int side) {
    Rng g(uint64_t(side) + 5);
    Cfg c;
    for (const int behind : {0, 1, 6}) {
        b.reset(c);
        const std::string& w = c.watch[2];
        auto px = [&](int rank) { return c.px(side == ASK ? 5 + 9 * rank : 58 - 9 * rank); };
        std::vector<uint64_t> top;
        auto place = [&](uint64_t i) { return (g() >> 1 << 10 | below(g, 1 << 10)) << 14 | i / N_SET << 12 | i % N_SET; };       // four orders in every set, no two with the same key
        for (int i = 0; i < behind; i++) b.offer(add(place(uint64_t(i)), side, uint32_t(i + 1), w, px(1 + i)));
        for (uint64_t i = uint64_t(behind); i < N_ORD; i++) { top.push_back(place(i)); b.offer(add(top.back(), side, ~0u, w, px(0))); }
        b.offer(add(new_ref(g, below(g, N_SET)), side, 1, w, px(0)));        // one too many
        b.idle(5);
        if (b.held.ord.size() != N_ORD) b.fail("the table is not full");
        std::shuffle(top.begin(), top.end(), g);
        for (size_t i = 0; i < top.size(); i++) {
            b.offer(i % 2 ? del(top[i]) : take('E', top[i], ~0u));
            if (i % 512 == 0) { b.offer(add(top[i], side, 9, w, px(0))); b.offer(del(top[i])); }
        }
        b.finish();
        if (b.held.lad[2][side].size() != size_t(behind)) b.fail("wrong number of levels left");
    }
    std::printf("stack %s: 16,384 orders of 4,294,967,295 shares on one level, with 0, 1 and 6 levels behind it, %s messages\n", name(side), commas(b.st.msgs).c_str());
}

// ------------------------------------------------------------------------------------------------ real
template <class T> T load(const std::string& p) {
    std::ifstream f(p, std::ios::binary | std::ios::ate);
    if (!f) { std::fprintf(stderr, "cannot open %s\n", p.c_str()); std::exit(2); }
    T v(size_t(f.tellg()), 0);
    f.seekg(0);
    f.read(reinterpret_cast<char*>(v.data()), std::streamsize(v.size()));
    return v;
}
std::string from_hex(const std::string& h) { std::string s; for (size_t i = 0; i < h.size(); i += 2) s += char(std::stoi(h.substr(i, 2), nullptr, 16)); return s; }

bool same(const Book& a, const Book& b, int sym, size_t depth, bool sizes) {
    for (const int side : {BID, ASK})
        for (size_t k = 0; k < depth; k++) {
            uint32_t p = 0, q = 0;
            Level l, m;
            const bool x = a.best(sym, side, k, p, l), y = b.best(sym, side, k, q, m);
            if (x != y || p != q || (sizes && !(l == m))) return false;
        }
    return true;
}

struct Window {                                                              // a replay folder
    Cfg c;
    std::string name;
    size_t open_frames = 0;                                                  // the opening book: from here on it counts
    std::vector<std::array<uint32_t, 5>> tob;                                // of the golden model (model/itch50.py)
    std::vector<std::pair<std::string, uint32_t>> ord;                       // stock and price of its orders
    std::vector<uint8_t> raw;
    explicit Window(const std::string& dir) : name(dir.substr(dir.find_last_of('/') + 1)) {
        std::ifstream f(dir + "/expected.txt");
        for (std::string l; std::getline(f, l);) {
            std::istringstream is(l);
            std::string t, k, v;
            is >> t;
            if (t == "TOB") { std::array<uint32_t, 5> x{}; for (auto& e : x) is >> e; tob.push_back(x); }
            else if (t == "ORD") { is >> v; ord.emplace_back(from_hex(v.substr(2 * 62, 16)), uint32_t(std::stoul(v.substr(2 * 70, 8), nullptr, 16))); }
            else if (t == "OPEN") is >> open_frames;
            else if (t == "CFG") {
                is >> k >> v;
                if (k == "base_px") c.base = uint32_t(std::stoul(v));
                if (k == "buy_px") c.buy = uint32_t(std::stoul(v));
                if (k == "en") c.en = v == "1";
                if (k == "sig_en") c.sig = v == "1";
                if (k == "sig_edge") c.edge = uint32_t(std::stoul(v));
                if (k == "trading") for (size_t i = 0; i < N_SYM; i++) c.trading[i] = std::stoul(v) >> i & 1;
                if (k.rfind("watch", 0) == 0) c.watch[size_t(k[5] - '0')] = from_hex(v);
            }
        }
        if (tob.empty()) { std::fprintf(stderr, "%s: no replay folder\n", dir.c_str()); std::exit(2); }
        raw = load<std::vector<uint8_t>>(dir + "/frames.bin");
    }
    template <class F> void each(F f) const {                                // f(message, behind the opening book?)
        size_t frames = 0;
        for (size_t p = 0; p < raw.size(); frames++) {
            uint32_t len;
            std::memcpy(&len, &raw[p], 4);
            const uint8_t* e = &raw[p + 4];
            const auto blocks = get(e + 60, 2);
            for (size_t k = 0, at = 62; k < blocks; k++) {
                Msg m;
                m.len = uint16_t(get(e + at, 2));
                std::memcpy(m.b.data(), e + at + 2, std::min<size_t>(m.len, m.b.size()));
                at += 2u + m.len;
                f(m, frames >= open_frames);
            }
            p += 4 + len;
        }
    }
};

// Every message of the folder's frames goes in at one message per cycle, denser than any wire.  Counted from the end of the opening book on, for
// the messages that change the exchange's book of a watched stock.
void real(Bench& b, const std::string& dir) {
    const Window win(dir);
    const Cfg& c = win.c;
    const auto& tob = win.tob;
    const auto& ord = win.ord;

    b.reset(c);
    Book full;
    Trigger full_trig;
    full_trig.trading = c.trading;
    size_t nt = 0, no = 0;
    uint64_t from = ~0ull;                                                   // first message that counts: none before the opening book is in
    struct { uint64_t watched, best_px, best, four_px, four, phantom, ghosts, sent, right, elsewhere, late, better, nothing, wanted, missed; } n{};
    std::array<bool, N_SYM> owed{};                                          // the exchange's book has asked for an order that did not come, and still would
    b.hook = [&](const Bench::Pend& p) {
        uint32_t px = 0;
        Level l;
        if (p.changes) {                                                     // the golden model has to say the same
            const int s = p.f.t == 'A' || p.f.t == 'F' ? p.f.sym : b.moving.sym;
            std::array<uint32_t, 5> x{uint32_t(s), 0, 0, 0, 0};
            x[1] = b.held.best(s, BID, 0, x[2], l);
            x[3] = b.held.best(s, ASK, 0, x[4], l);
            if (nt >= tob.size() || tob[nt] != x) b.fail("best prices number %zu differ from the golden model's", nt);
            nt++;
            if (b.sent && (no >= ord.size() || ord[no] != std::pair{c.watch[size_t(s)], x[4]})) b.fail("order number %zu differs from the golden model's", no);
            no += b.sent;
        }
        const bool stale = p.f.t == 'U' && p.why != OK && b.held.ord.count(p.f.ref);     // the exchange no longer has this order: does the design keep it?
        const int s = full.apply(p.f);
        Trigger::hear(full_trig.trading, p.m, c);
        const bool want = s >= 0 && full_trig.fires(full, c, s);
        if (b.sent && s < 0) b.fail("an order after a message that changes nothing on the exchange");
        if (p.no < from) return;
        n.ghosts += stale;
        n.wanted += want;
        if (s >= 0) owed[size_t(s)] = full_trig.was[size_t(s)] && (owed[size_t(s)] || (want && !b.sent));
        if (b.sent) {
            n.sent++;
            uint32_t mine = 0;
            b.held.best(s, ASK, 0, mine, l);
            const bool any = full.best(s, ASK, 0, px, l);
            if (!any || px > mine) n.nothing++;                              // no share for sale at the order's price or below
            else if (px < mine) n.better++;                                  // the exchange has a lower price than the design knows of
            else if (want) n.right++;
            else {                                                           // right price, but the condition had been true before:
                n.elsewhere++;
                n.late += owed[size_t(s)];                                   // a missed order after all, or one too many
                owed[size_t(s)] = false;
            }
        }
        n.missed += want && !b.sent;
        if (s < 0) return;
        n.watched++;
        n.best_px += same(b.held, full, s, 1, false);
        n.best += same(b.held, full, s, 1, true);
        n.four_px += same(b.held, full, s, 4, false);
        n.four += same(b.held, full, s, 4, true);
        bool phantom = false;                                                // one of the design's best prices has not a single order on the exchange
        for (const int side : {BID, ASK}) phantom |= b.held.best(s, side, 0, px, l) && !full.lad[s][side].count(px);
        n.phantom += phantom;
    };
    win.each([&](const Msg& m, bool on) {
        if (on && from == ~0ull) from = b.st.msgs;
        b.offer(m);
    });
    b.finish();
    if (nt != tob.size() || no != ord.size()) b.fail("%zu of %zu book updates and %zu of %zu orders of the golden model", nt, tob.size(), no, ord.size());
    uint64_t left = 0;                                                       // orders in the design that the exchange does not have, at the end
    for (const auto& [ref, o] : b.held.ord) left += !full.ord.count(ref);
    std::printf("real %s messages=%llu refills=%llu deepest=%zu held=%zu ghosts_left=%llu", win.name.c_str(), (unsigned long long)(b.st.msgs - from),
                (unsigned long long)b.st.refills, b.st.deepest, b.held.ord.size(), (unsigned long long)left);
    for (const auto& [k, v] : std::initializer_list<std::pair<const char*, uint64_t>>{{"watched", n.watched}, {"best_px", n.best_px}, {"best", n.best}, {"four_px", n.four_px},
             {"four", n.four}, {"phantom", n.phantom}, {"ghosts", n.ghosts}, {"sent", n.sent}, {"right", n.right}, {"elsewhere", n.elsewhere}, {"late", n.late},
             {"better", n.better}, {"nothing", n.nothing}, {"wanted", n.wanted}, {"missed", n.missed}})
        std::printf(" %s=%llu", k, (unsigned long long)v);
    std::printf("\n");
}

// ------------------------------------------------------------------------------------------------ tables
// Which order table would do?  The same messages as `real`, the design's rules without the RTL, one book per shape of the table.
void tables(const std::string& dir) {
    const Window w(dir);
    struct Try { const char* name; Shape t; Held h{}; Trigger trig{}; uint64_t fresh = 0, lost = 0, right = 0, sent = 0, on_time = 0; };
    std::vector<Try> all{{"1x4096", {1, 1 << 12, 1 << 12}}, {"1x16384", {1, 1 << 14, 1 << 14}}, {"1x65536", {1, 1 << 16, 1 << 16}}, {"2x4096", {2, 1 << 12, 1 << 24}}, {"2x8192", {2, 1 << 13, 1 << 25}},
                         {"4x2048", {4, 1 << 11, 1 << 23}}, {"4x4096", TABLE}, {"4x4096-key8", {4, 1 << 12, 1 << 20}}, {"4x4096-no-key", {4, 1 << 12, ~0ull}}, {"8x2048", {8, 1 << 11, 1 << 23}}, {"no-limit", {1ull << 40, 1 << 12, ~0ull}}};
    for (Try& x : all) { x.h.c = &w.c; x.h.t = x.t; x.h.set.assign(x.t.sets, {}); x.trig.trading = w.c.trading; }
    Book full;
    Trigger full_trig;
    full_trig.trading = w.c.trading;
    uint64_t watched = 0, wanted = 0;
    w.each([&](const Msg& m, bool on) {
        const Fields f = decode(m, w.c);
        Trigger::hear(full_trig.trading, m, w.c);
        for (Try& x : all) Trigger::hear(x.trig.trading, m, w.c);
        const int s = full.apply(f);
        if (s < 0) return;                                                   // then no table has the order either
        const bool want = full_trig.fires(full, w.c, s);
        watched += on;
        wanted += on && want;
        for (Try& x : all) {
            const int why = x.h.refuse(f);
            const bool add = f.t == 'A' || f.t == 'F', known = !add && x.h.ord.count(f.ref);
            bool sent = false;
            x.fresh += on && (add || (f.t == 'U' && known)) && (why == OK || why == COLLISION);        // orders that only the table can refuse
            x.lost += on && why == COLLISION;
            if (add ? why == OK : known) {
                Order o{f.sym, f.side, f.px, f.shs};
                if (!add) { o = x.h.ord.at(f.ref); x.h.remove(f.ref, f.t == 'D' || f.t == 'U' ? ~0ull : f.shs); }
                if (f.t == 'U') { o.px = f.px; o.shs = f.shs; }
                if (why == OK && (add || f.t == 'U')) x.h.insert(add ? f.ref : f.ref2, o);
                sent = x.trig.fires(x.h, w.c, s);
            }
            if (!on) continue;
            uint32_t p = 0, q = 1;
            Level l;
            x.right += same(x.h, full, s, 1, false);
            x.sent += sent;
            x.on_time += sent && want && x.h.best(s, ASK, 0, p, l) && full.best(s, ASK, 0, q, l) && p == q;
        }
    });
    for (const Try& x : all)
        std::printf("tables %s shape=%s watched=%llu wanted=%llu fresh=%llu lost=%llu right=%llu sent=%llu on_time=%llu\n", w.name.c_str(), x.name, (unsigned long long)watched, (unsigned long long)wanted,
                    (unsigned long long)x.fresh, (unsigned long long)x.lost, (unsigned long long)x.right, (unsigned long long)x.sent, (unsigned long long)x.on_time);
}

// ------------------------------------------------------------------------------------------------ show
struct Step { std::string what; Msg m; };

void show(Bench& b, const std::string& which) {
    Cfg c;
    c.en = true;
    c.buy = c.px(32);
    const std::string& w = c.watch[0];
    auto sell = [&](uint64_t ref, uint32_t q, int l) { return Step{"add #" + std::to_string(ref) + ", sell " + std::to_string(q) + " at " + std::to_string(l), add(ref, ASK, q, w, c.px(l))}; };
    auto buy = [&](uint64_t ref, uint32_t q, int l) { return Step{"add #" + std::to_string(ref) + ", buy " + std::to_string(q) + " at " + std::to_string(l), add(ref, BID, q, w, c.px(l))}; };
    auto away = [&](uint64_t ref) { return Step{"delete #" + std::to_string(ref), del(ref)}; };
    auto move = [&](uint64_t old, uint64_t ref, uint32_t q, int l) {
        return Step{"replace #" + std::to_string(old) + " by #" + std::to_string(ref) + ", " + std::to_string(q) + " at " + std::to_string(l), rep(old, ref, q, c.px(l))};
    };
    std::vector<Step> s;
    std::string claim;
    bool open = true;                                                        // a limit that is still there, or one that must not come back
    size_t want_orders = 0, sent_orders = 0;                                 // what this case has to show
    if (which == "ghost") {
        open = false;
        claim = "the design cannot store #11, but #1 is gone; until 2026-12-24 it stayed at level 30 for good and hid both later offers from the trigger";
        s = {sell(1, 100, 30), sell(2, 100, 41), sell(3, 100, 42), sell(4, 100, 43), sell(5, 100, 44), sell(6, 100, 45), move(1, 11, 100, 70), away(11), away(2), away(3), away(4),
             away(5), away(6), sell(7, 100, 31), away(7), sell(8, 100, 25)};
        want_orders = 3; sent_orders = 3;
    } else if (which == "ghost-order") {
        c.sig = true;
        open = false;
        claim = "nothing is for sale, and nothing is bought; until 2026-12-24 #2 stayed in the design, which then bought at level 30";
        s = {buy(1, 100, 29), sell(2, 1000, 30), move(2, 12, 1000, 70), buy(3, 5000, 29)};
        want_orders = 0; sent_orders = 0;
    } else if (which == "collision") {
        open = false;
        claim = "#5002 and #906 share the low 12 bits of the reference; until 2026-12-24 the best offer was therefore never stored";
        s = {sell(5001, 100, 41), sell(5002, 100, 42), sell(5003, 100, 43), sell(5004, 100, 44), sell(5005, 100, 45), sell(906, 100, 30), away(5001), away(5002), away(5003), away(5004), away(5005)};
        want_orders = 1; sent_orders = 1;
    } else if (which == "halt") {
        open = false;
        claim = "no order while the stock is paused, and one on the first message after it; until 2026-12-24 it was the other way round";
        s = {sell(1, 100, 40), {"trading action: paused", action(w, 'P')}, sell(2, 100, 30), {"trading action: trading", action(w, 'T')}, sell(3, 100, 29)};
        want_orders = 1; sent_orders = 1;
    } else if (which == "full") {
        claim = "five orders with the same low 12 bits of the reference, places for four: the best offer is never stored, and with the others gone the design sees no seller";
        s = {sell(5002, 100, 41), sell(9098, 100, 42), sell(13194, 100, 43), sell(17290, 100, 44), sell(906, 100, 30), away(5002), away(9098), away(13194), away(17290)};
        want_orders = 1; sent_orders = 0;
    } else if (which == "window") {
        claim = "an order that starts outside the 64 ticks stays invisible when it moves into them";
        s = {sell(1, 100, 41), sell(2, 100, 42), sell(3, 100, 43), sell(4, 100, 44), sell(5, 100, 45), sell(6, 100, 64), away(1), away(2), away(3), away(4), away(5), move(6, 16, 100, 20)};
        want_orders = 1; sent_orders = 0;
    } else { std::fprintf(stderr, "show ghost | ghost-order | collision | halt | full | window\n"); std::exit(2); }

    b.reset(c);
    Book full;
    Trigger ft;
    size_t wanted = 0, sent = 0;
    auto asks = [&](const Book& k) {
        std::string t;
        for (const auto& [p, l] : k.lad[0][ASK]) t += (t.empty() ? "" : " ") + std::to_string((p - c.base) / TICK);
        return t.empty() ? std::string("none") : t;
    };
    std::printf("%s: buy when the best ask is at level 32 or below%s; levels with sell orders after each message\n", which.c_str(), c.sig ? " and the microprice agrees" : "");
    std::printf("  %-38s | %-22s | %-22s |\n", "message", "exchange", "design");
    for (const Step& x : s) {
        bool now_sent = false;
        b.hook = [&](const Bench::Pend&) { now_sent = b.sent; };
        b.offer(x.m);
        b.idle(6);
        const Fields f = decode(x.m, c);
        const int sym = full.apply(f);
        Trigger::hear(ft.trading, x.m, c);
        const bool want = sym >= 0 && ft.fires(full, c, sym);
        wanted += want;
        sent += now_sent;
        const std::string e = asks(full), d = asks(b.held);
        std::string note = e == d ? "" : " differs";
        if (want || now_sent) note += std::string(note.empty() ? " " : ", ") + (!now_sent ? "ORDER MISSED" : want ? "order sent" : "order sent WITHOUT REASON");
        std::printf("  %-38s | %-22s | %-22s |%s\n", x.what.c_str(), e.c_str(), d.c_str(), note.c_str());
    }
    b.finish();
    if (wanted != want_orders || sent != sent_orders) b.fail("expected %zu orders by the exchange's book and %zu by the design, got %zu and %zu", want_orders, sent_orders, wanted, sent);
    std::printf("  %s: %s\n\n", open ? "REPRODUCED" : "RIGHT", claim.c_str());
}
}  // namespace

int main(int argc, char** argv) {
    const std::vector<std::string> a(argv + 1, argv + argc);
    auto num = [&](size_t i, uint64_t dflt) { return i < a.size() ? std::stoull(a[i]) : dflt; };
    auto side = [&] { return a.size() > 1 && a[1] == "bid" ? BID : ASK; };
    if (a.empty()) { std::fprintf(stderr, "see the head of l2.cpp\n"); return 2; }
    if (a[0] == "walk") { Bench b(num(4, 1)); walk(b, side(), int(num(2, 2)), int(num(3, 3)), num(4, 1)); }
    else if (a[0] == "fives") { Bench b(num(2, 0) + 1); fives(b, side(), num(2, 0), num(3, 1)); }
    else if (a[0] == "nearest") { Bench b(num(2, 1)); nearest(b, side(), num(2, 1)); }
    else if (a[0] == "stack") { Bench b(3); stack(b, side()); }
    else if (a[0] == "real" && a.size() > 1) { Bench b(1); real(b, a[1]); }
    else if (a[0] == "show" && a.size() > 1) { Bench b(1); show(b, a[1]); }
    else if (a[0] == "deep") { Bench b(num(1, 1)); deep(b, num(1, 1), num(2, 1'000'000)); }
    else if (a[0] == "moves") { Bench b(num(4, 1)); moves(b, side(), int(num(2, 3)), int(num(3, 4)), num(4, 1), int(num(5, 2))); }
    else if (a[0] == "halts") { Bench b(num(2, 1)); halts(b, int(num(1, 4)), num(2, 1)); }
    else if (a[0] == "tables" && a.size() > 1) tables(a[1]);
    else if (a[0] == "feed") { Bench b(num(1, 1)); feed(b, num(1, 1), num(2, 1'000'000)); }
    else { std::fprintf(stderr, "unknown mode %s\n", a[0].c_str()); return 2; }
    return 0;
}
