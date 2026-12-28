// Random traffic through the whole pipeline (rtl/mdp_itch_top.sv, Verilator), the C++ port (baseline/cpu_itch50.cpp) and a reference that is
// written here from docs/ITCH50.md: by price instead of by level, with a list of orders per price instead of totals and masks.
// Replace: the old order goes in any case, the new one is refused if it cannot be stored (commit 6e9c536).
// Order table: the low bits of a reference pick a set of four places.  A new order is refused if its set is full, or if an order there has the same
// key, the next 12 bits (commit e813672).
//
//   storm run SEED MESSAGES [FOLDER]   episodes of random configuration and traffic.  With FOLDER every episode is also written there for the Python model
//   storm burst GAP CORE CUT ...       the densest possible orders (two Deletes each) in packets of CUT messages, GAP idle cycles between the packets.
//                                      CORE: period of the core clock in ps, ignored with one clock
//   storm worst GAP CORE ORDERS        the same with the packets that are hardest for the queue, out of all ways to cut a burst of so many orders
//
// Traffic: messages that mostly depend on one of the last four, on the front of the book or on a few order-table slots; the table filled to its last
// slot and worked on there; every reason to refuse a message.  Packets are cut at random, some come damaged first.  Some episodes end with a reset in
// the middle of the traffic.
// Compared: every book update, refusal, risk reject and order frame, and the counters.  On one clock the cycle of each is predicted and compared, too, and with it
// which orders a full queue loses.  With two clocks (P_ASYNC) only what comes out, and in which order.
// Exit code 0: no difference.  1: a difference, printed with the messages in front of it.
#include <array>
#include <climits>
#include <cstdarg>
#include <deque>
#include <filesystem>
#include <map>
#include <memory>
#include <random>
#include <unordered_map>

#include "Vmdp_itch_top.h"
#include "verilated.h"

#define main cpu_itch50_main                 // the port itself, not a copy of it.  Other sizes: a copy with its constants changed, see Makefile
#include PORT
#undef main

namespace {
constexpr int SYMS = 1 << P_SYM_W, SETS = 1 << P_ORD_AW, WAYS = 4, ROOM = SETS * WAYS, LEVELS = 64, PLACES = 1 << P_ORDQ_AW, BID = 0, ASK = 1;
constexpr uint32_t STEP = P_TICK;
constexpr uint64_t KEYS = uint64_t(SETS) << 12;                              // no two orders in the table are equal modulo KEYS
constexpr bool TWO = P_ASYNC != 0;
static_assert(SYMS == N_SYM && SETS == N_SET && WAYS == N_WAY && KEYS == KEY + 1 && LEVELS == N_LVL && STEP == TICK);
using Rng = std::mt19937_64;
using Bytes = std::vector<uint8_t>;
using OrderFrame = std::array<uint8_t, 91>;

uint8_t* put(uint8_t* p, uint64_t v, int n) { for (int i = n - 1; i >= 0; i--, v >>= 8) p[i] = uint8_t(v); return p + n; }
uint64_t get(const uint8_t* p, int n) { uint64_t v = 0; while (n--) v = v << 8 | *p++; return v; }

// ------------------------------------------------------------------------------------------------ messages
struct Msg { int len = 0; std::array<uint8_t, 64> b{}; };
int want_len(char t) { return t == 'A' ? 36 : t == 'F' ? 40 : t == 'E' ? 31 : t == 'C' ? 36 : t == 'X' ? 23 : t == 'D' ? 19 : t == 'U' ? 35 : 0; }

std::string text(const Msg& m) {
    const uint8_t* b = m.b.data();
    const char t = char(b[0]);
    char s[200];
    auto ref = [&](int at) { static char h[2][40]; static int i; i ^= 1; const uint64_t v = get(b + at, 8); std::snprintf(h[i], 40, "%llx:%llx", (unsigned long long)(v / SETS), (unsigned long long)(v % SETS)); return h[i]; };
    auto n = [&](int at) { return unsigned(get(b + at, 4)); };
    if (!want_len(t)) std::snprintf(s, sizeof s, "type 0x%02x", b[0]);
    else if (t == 'A' || t == 'F') std::snprintf(s, sizeof s, "%c %s side %c, %u at %u, stock %016llx", t, ref(11), b[19] > 32 && b[19] < 127 ? b[19] : '?', n(20), n(32), (unsigned long long)get(b + 24, 8));
    else if (t == 'U') std::snprintf(s, sizeof s, "U %s -> %s, %u at %u", ref(11), ref(19), n(27), n(31));
    else if (t == 'D') std::snprintf(s, sizeof s, "D %s", ref(11));
    else std::snprintf(s, sizeof s, "%c %s, %u", t, ref(11), n(19));
    return std::string(s) + (want_len(t) && m.len != want_len(t) ? " (" + std::to_string(m.len) + " bytes)" : "");
}

// ------------------------------------------------------------------------------------------------ the reference
enum What : uint8_t { TAKEN, BAD_LEN, BAD_SIDE, NOT_WATCHED, BAD_PRICE, BAD_QTY, COLLISION, DUP_REF, UNK_REF, IGNORED };
struct Out {                                                                 // what one message has to cause
    uint8_t what = TAKEN;                                                    // or why it is refused
    uint16_t also = 0;                                                       // coverage only: bit k set, reason k would have been given if the first one did not hold
    bool moved = false;                                                      // the book changes.  Refused and moved: a replace that only takes the old order out
    int slots = 1, sym = 0, side = 0;
    bool bid = false, ask = false, whole = false;                            // whole: an E, C or X that takes the whole order
    uint32_t bpx = 0, apx = 0, px = 0, px2 = 0;                              // best prices; price of the order; U: its new price
    int why = -1;                                                            // -1: no decision.  0: an order at apx.  else: the reasons of the risk gate
    bool elsewhere = false;                                                  // coverage only: refused for its price, which is a level of another stock
    bool held = false;                                                       // coverage only: the guard against a locked or crossed book held an order back
    int others = 0;                                                          // coverage only: how many orders were in the set of a new one
};

struct Ref {
    struct Order { int sym, side; uint32_t px, shs; size_t at, nr; };        // at: index in Level::who.  nr: in `all`
    struct Level { uint64_t shs = 0; std::vector<uint64_t> who; };           // who: the orders there
    const Cfg& c;
    std::unordered_map<uint64_t, Order> live;                                // by the whole reference
    std::map<uint32_t, Level> book[SYMS][2];                                 // by price
    std::vector<uint64_t> all;                                               // the references of all orders
    std::vector<std::vector<uint64_t>> sets = std::vector<std::vector<uint64_t>>(size_t(SETS));   // the same by their low bits
    std::vector<int> open, spot;                                             // sets with a free place, and where each of them is in that list
    bool was[SYMS] = {};
    uint64_t sent[SYMS] = {};

    explicit Ref(const Cfg& cfg) : c(cfg) { for (int i = 0; i < SETS; i++) { open.push_back(i); spot.push_back(i); } }

    void insert(uint64_t ref, int sym, int side, uint32_t px, uint32_t shs) {
        Level& l = book[sym][side][px];
        live[ref] = {sym, side, px, shs, l.who.size(), all.size()};
        l.who.push_back(ref);
        l.shs += shs;
        all.push_back(ref);
        const size_t s = ref % SETS;
        sets[s].push_back(ref);
        if (sets[s].size() < WAYS) return;
        open[size_t(spot[s])] = open.back();
        spot[size_t(open.back())] = spot[s];
        open.pop_back();
    }
    bool take(uint64_t ref, uint32_t shs) {                                  // true: nothing is left of the order
        Order& o = live.at(ref);
        auto& side = book[o.sym][o.side];
        Level& l = side.at(o.px);
        const uint32_t d = std::min(shs, o.shs);
        l.shs -= d;
        o.shs -= d;
        if (o.shs) return false;
        l.who[o.at] = l.who.back();
        live.at(l.who.back()).at = o.at;
        l.who.pop_back();
        if (l.who.empty()) side.erase(o.px);
        all[o.nr] = all.back();
        live.at(all.back()).nr = o.nr;
        all.pop_back();
        const size_t s = ref % SETS;
        if (sets[s].size() == WAYS) { spot[s] = int(open.size()); open.push_back(int(s)); }
        std::erase(sets[s], ref);
        live.erase(ref);
        return true;
    }
    int taken(uint64_t ref) const { int x; return taken(ref, ~ref, x); }
    int taken(uint64_t ref, uint64_t gone, int& others) const {              // why the table cannot take a new order with this reference, once the order `gone` has left
        int why = TAKEN;
        others = 0;
        for (const uint64_t x : sets[ref % SETS]) {
            if (x == gone) continue;
            others++;
            if (x % KEYS == ref % KEYS) why = x == ref ? DUP_REF : COLLISION;
        }
        return why == TAKEN && others == WAYS ? COLLISION : why;
    }
    bool in_window(int s, uint32_t px) const { const uint32_t b = c.base_px[size_t(s)]; return px >= b && (px - b) % STEP == 0 && (px - b) / STEP < uint32_t(LEVELS); }
    bool nowhere(uint32_t px) const { for (int s = 0; s < SYMS; s++) if (in_window(s, px)) return false; return true; }        // coverage only, for a message whose stock is not known

    bool wants(int s) const {                                                // the trigger's condition
        const auto &a = book[s][ASK], &b = book[s][BID];
        if (!c.en || a.empty() || a.begin()->first > c.buy_px[size_t(s)]) return false;
        if (c.x_guard && !b.empty() && b.rbegin()->first >= a.begin()->first) return false;                // the own book is locked or crossed
        if (!c.sig_en) return true;
        if (b.empty() || b.rbegin()->first >= a.begin()->first) return false;
        const uint64_t ticks = (a.begin()->first - b.rbegin()->first) / STEP, as = a.begin()->second.shs, sum = as + b.rbegin()->second.shs;
        return ticks <= 31 && sum < 1u << 24 && c.sig_edge && 16 * ticks * as <= c.sig_edge * sum;
    }
    void after(Out& o) {                                                     // best prices and trigger behind an update
        const auto &a = book[o.sym][ASK], &b = book[o.sym][BID];
        if ((o.bid = !b.empty())) o.bpx = b.rbegin()->first;
        if ((o.ask = !a.empty())) o.apx = a.begin()->first;
        const bool now = wants(o.sym);
        if (now && !was[o.sym]) {
            o.why = (c.qty == 0 || c.qty > c.max_qty || c.qty >= 1'000'000 ? 1 : 0) | (o.apx < c.col_lo[size_t(o.sym)] || o.apx > std::min(c.col_hi[size_t(o.sym)], 1'999'999'900u) ? 2 : 0) |
                    (sent[o.sym] + c.qty > c.max_exp ? 4 : 0) | (c.kill ? 8 : 0);
            if (!o.why) sent[o.sym] += c.qty;
        }
        o.held = c.x_guard && !now && o.bid && o.ask && o.bpx >= o.apx && c.en && !c.sig_en && o.apx <= c.buy_px[size_t(o.sym)];
        was[o.sym] = now;
    }
    Out apply(const Msg& m) {
        const uint8_t* b = m.b.data();
        const char t = char(b[0]);
        Out o;
        auto refuse = [&](int why) { o.what = uint8_t(why); return o; };
        if (!want_len(t)) return refuse(IGNORED);
        if (m.len != want_len(t)) return refuse(BAD_LEN);
        if (t == 'U') o.slots = 2;
        const uint64_t ref = get(b + 11, 8);
        if (t == 'A' || t == 'F') {
            const uint32_t shs = uint32_t(get(b + 20, 4)), px = uint32_t(get(b + 32, 4));
            int sym = SYMS;
            while (--sym >= 0 && c.watch[sym] != get(b + 24, 8)) {}
            const int full = taken(ref, ~ref, o.others);
            for (int i = 0; i < sym; i++) if (c.watch[i] == c.watch[sym]) sym = i;               // listed twice: the first counts, and its window
            const bool no_level = sym < 0 ? nowhere(px) : !in_window(sym, px);
            o.also = uint16_t((sym < 0) << NOT_WATCHED | no_level << BAD_PRICE | !shs << BAD_QTY | (full ? 1 << full : 0));
            if (b[19] != 'B' && b[19] != 'S') return refuse(BAD_SIDE);
            if (sym < 0) return refuse(NOT_WATCHED);
            if (no_level) { o.elsewhere = !nowhere(px); return refuse(BAD_PRICE); }
            if (!shs) return refuse(BAD_QTY);
            if (full) return refuse(full);
            o.moved = true;
            o.sym = sym;
            o.side = b[19] == 'S';
            o.px = px;
            insert(ref, sym, o.side, px, shs);
            after(o);
            return o;
        }
        const uint32_t shs = t == 'D' ? 0 : uint32_t(get(b + (t == 'U' ? 27 : 19), 4)), px2 = t == 'U' ? uint32_t(get(b + 31, 4)) : 0;
        const uint64_t ref2 = get(b + 19, 8);
        const auto it = live.find(ref);
        const int full = t == 'U' ? taken(ref2, ref, o.others) : 0;
        const bool no_level = t == 'U' && (it == live.end() ? nowhere(px2) : !in_window(it->second.sym, px2));
        o.also = uint16_t((t != 'D' && !shs) << BAD_QTY | no_level << BAD_PRICE | (it == live.end()) << UNK_REF | (full ? 1 << full : 0));
        if (t == 'U' && it == live.end()) o.what = UNK_REF;                  // first: only the old order tells the stock, and with it the window
        else if (no_level) { o.what = BAD_PRICE; o.elsewhere = !nowhere(px2); }
        else if (t != 'D' && !shs) o.what = BAD_QTY;
        else if (it == live.end()) o.what = UNK_REF;
        else o.what = uint8_t(full);
        if (it == live.end() || (o.what && t != 'U')) return o;
        o.moved = true;
        o.sym = it->second.sym;
        o.side = it->second.side;
        o.px = it->second.px;
        if (t == 'U') {
            take(ref, ~0u);
            if (!o.what) { o.px2 = px2; insert(ref2, o.sym, o.side, px2, shs); }
        } else {
            o.whole = take(ref, t == 'D' ? ~0u : shs);
        }
        after(o);
        return o;
    }
};

uint16_t ip_sum(const Cfg& c) {
    uint32_t s = 0x4500 + 77 + 0x4000 + 0x4011 + (c.src_ip >> 16) + (c.src_ip & 0xFFFF) + (c.dst_ip >> 16) + (c.dst_ip & 0xFFFF);
    while (s >> 16) s = (s & 0xFFFF) + (s >> 16);
    return uint16_t(~s);
}
OrderFrame order_frame(const Cfg& c, uint32_t token, int sym, uint32_t px) {
    OrderFrame f{};
    char hex[12];
    std::snprintf(hex, sizeof hex, "%08X", token);
    uint8_t* p = put(put(put(f.data(), c.dst_mac, 6), c.src_mac, 6), 0x0800, 2);
    p = put(put(put(put(put(p, 0x4500, 2), 77, 2), 0x00004000, 4), 0x4011, 2), ip_sum(c), 2);
    p = put(put(put(put(put(put(p, c.src_ip, 4), c.dst_ip, 4), c.sport, 2), c.o_dport, 2), 57, 2), 0, 2);
    *p++ = 'O';
    p = std::copy(c.ouch, c.ouch + 6, p);
    p = std::copy(hex, hex + 8, p);
    *p++ = 'B';
    p = put(put(put(put(p, c.qty, 4), c.watch[sym], 8), px, 4), c.tif, 4);
    p = std::copy(c.ouch + 6, c.ouch + 13, p);
    p = put(p, c.min_qty, 4);
    std::copy(c.ouch + 13, c.ouch + 15, p);
    return f;
}

// ------------------------------------------------------------------------------------------------ what the traffic has covered
// Which messages met in the book's pipeline, d cycles apart.  Order table: who wrote to a set, who looks there.  Levels: two steps on the same or on neighbouring ones.
struct Cover {
    static constexpr const char *WRITER = "APWDONZH", *READER = "ARDON", *STEPS = "apw", *TYPES = "AFECXDU";
    static constexpr const char* NEAR[5] = {"level", "better", "worse", "opposite", "stock"};
    static constexpr const char *SAME[3] = {"set", "key", "same"}, *WHO = "ANO";
    // writers: Add, Partly executed, Wholly executed, Deleted, Old and New order of a replace, Z refused, H old order of a replace without a new one.
    // readers: Add, Reduce, Delete, Old, New.  half: such replaces by reason.  fire: orders and risk rejects by type, the last one for H.  risk: rejects by reason
    // both: refused, although for a second reason as well.  By type, the reason given and the second one
    // set: new orders by how many others are in their set, and by what becomes of them: taken, same reference, same key, set full.
    // last: about the last place of a set.  0: an order gets it d cycles after it was given back.  1: an order is refused d cycles after it was taken.
    // WHO: an Add, the new order of a replace, the same with the old one in the same set
    uint64_t set[3][5][4] = {}, last[2][3][4] = {};
    uint64_t slot[8][5][3][4] = {}, level[3][3][5][4] = {}, reason[7][10] = {}, full[7][10] = {}, both[7][10][10] = {}, half[10] = {}, fire[8] = {}, risk[4] = {}, run[8] = {}, window[2] = {}, guard = 0, ignored = 0;
    struct Write { long t; int kind; uint64_t ref; };
    struct Step { long t; int kind, sym, side; uint32_t px; };
    std::deque<Write> writes;
    std::deque<Step> steps;
    long hits = 0;

    void read(long t, int who, uint64_t ref) {
        for (const Write& w : writes)
            if (t - w.t >= 1 && t - w.t <= 4 && w.ref % SETS == ref % SETS) slot[w.kind][who][w.ref == ref ? 2 : w.ref % KEYS == ref % KEYS][t - w.t - 1]++;
    }
    void place(long t, int who, uint64_t ref, const Out& o) {                // of a new order that nothing but the table can refuse
        const bool key = o.what == COLLISION && o.others < WAYS;             // a full set is counted as such, although the key may be in use as well
        set[who][o.others][o.what == TAKEN ? 0 : o.what == DUP_REF ? 1 : key ? 2 : 3]++;
        const bool in = o.what == TAKEN && o.others == WAYS - 1, out = o.what == COLLISION && !key;
        for (const Write& w : writes) if ((in || out) && t - w.t >= 1 && t - w.t <= 4 && w.ref % SETS == ref % SETS && std::strchr(in ? "WDOH" : "AN", WRITER[w.kind])) last[out][who][t - w.t - 1]++;
    }
    void step(long t, int kind, const Out& o, uint32_t px) {
        for (const Step& s : steps) {
            if (t - s.t < 1 || t - s.t > 4) continue;
            const bool front = o.side == ASK ? px < s.px : px > s.px;
            level[s.kind][kind][s.sym != o.sym ? 4 : s.side != o.side ? 3 : s.px == px ? 0 : front ? 1 : 2][t - s.t - 1]++;
        }
        const bool again = !steps.empty() && steps.back().t == t - 1 && steps.back().sym == o.sym && steps.back().side == o.side && steps.back().px == px;
        if (again) hits++; else end_run();
        steps.push_back({t, kind, o.sym, o.side, px});
        if (steps.size() > 6) steps.pop_front();
    }
    void end_run() { int k = 0; for (long h = hits; h > 1; h >>= 1) k++; if (hits) run[std::min(k, 7)]++; hits = 0; }    // 2, 3-4, 5-8, ... in a row
    void message(long t, const Msg& m, const Out& o, bool was_full) {
        const char* ty = std::strchr(TYPES, m.b[0]);
        if (!ty || !m.b[0]) { ignored++; return; }
        const int k = int(ty - TYPES);
        const uint64_t ref = get(&m.b[11], 8), ref2 = get(&m.b[19], 8);
        reason[k][o.what]++;
        if (was_full) full[k][o.what]++;
        if (o.what > BAD_LEN) for (int w = 0; w < 10; w++) if (w != o.what && o.also >> w & 1) both[k][o.what][w]++;
        if (o.what != BAD_LEN) {
            read(t, k < 2 ? 0 : k < 5 ? 1 : k == 5 ? 2 : 3, ref);
            if (k == 6) read(t, 4, ref2);
        }
        if (o.why >= 0) fire[o.what ? 7 : k]++;
        for (int i = 0; i < 4; i++) risk[i] += o.why > 0 && o.why >> i & 1;
        if (o.elsewhere) window[k == 6]++;
        if (o.held) guard++;
        const bool asked = o.what == TAKEN || o.what == COLLISION || o.what == DUP_REF;
        if (k < 2 && asked) place(t, 0, ref, o);
        auto wrote = [&](long at, int kind, uint64_t x) { writes.push_back({at, kind, x}); };
        if (k == 6 && asked) {                                               // looked up one cycle later, with the old order already gone
            writes.push_back({t, 4, ref});
            place(t + 1, ref % SETS == ref2 % SETS ? 2 : 1, ref2, o);
            writes.pop_back();
        }
        if (o.what && o.moved) { half[o.what]++; wrote(t, 7, ref); wrote(t + 1, 6, ref2); step(t, 2, o, o.px); }
        else if (o.what) { wrote(t, 6, ref); if (k == 6) wrote(t + 1, 6, ref2); }
        else if (k < 2) { wrote(t, 0, ref); step(t, 0, o, o.px); }
        else if (k < 5) { wrote(t, o.whole ? 2 : 1, ref); step(t, o.whole ? 2 : 1, o, o.px); }
        else if (k == 5) { wrote(t, 3, ref); step(t, 2, o, o.px); }
        else { wrote(t, 4, ref); wrote(t + 1, 5, ref2); step(t, 2, o, o.px); step(t + 1, 0, o, o.px2); }
        while (writes.size() > 12) writes.pop_front();
    }
    void print() const {
        for (int a = 0; a < 8; a++) for (int b = 0; b < 5; b++) for (int s = 0; s < 3; s++) for (int d = 0; d < 4; d++)
            std::printf("slot %c %c %s %d %llu\n", WRITER[a], READER[b], SAME[s], d + 1, (unsigned long long)slot[a][b][s][d]);
        for (int a = 0; a < 3; a++) for (int i = 0; i < 5; i++) for (int w = 0; w < 4; w++) std::printf("set %c %d %d %llu\n", WHO[a], i, w, (unsigned long long)set[a][i][w]);
        for (int x = 0; x < 2; x++) for (int a = 0; a < 3; a++) for (int d = 0; d < 4; d++) std::printf("last %d %c %d %llu\n", x, WHO[a], d + 1, (unsigned long long)last[x][a][d]);
        for (int a = 0; a < 3; a++) for (int b = 0; b < 3; b++) for (int s = 0; s < 5; s++) for (int d = 0; d < 4; d++)
            std::printf("level %c %c %s %d %llu\n", STEPS[a], STEPS[b], NEAR[s], d + 1, (unsigned long long)level[a][b][s][d]);
        for (int a = 0; a < 7; a++) for (int w = 0; w < 9; w++) {
            std::printf("reason %c %d %llu\n", TYPES[a], w, (unsigned long long)reason[a][w]);
            std::printf("full %c %d %llu\n", TYPES[a], w, (unsigned long long)full[a][w]);
        }
        for (int a = 0; a < 7; a++) for (int v = BAD_SIDE; v < IGNORED; v++) for (int w = NOT_WATCHED; w < IGNORED; w++)
            std::printf("both %c %d %d %llu\n", TYPES[a], v, w, (unsigned long long)both[a][v][w]);
        for (int w = BAD_PRICE; w < UNK_REF; w++) std::printf("half %d %llu\n", w, (unsigned long long)half[w]);
        for (int a = 0; a < 8; a++) std::printf("fire %c %llu\n", a < 7 ? TYPES[a] : 'H', (unsigned long long)fire[a]);
        for (int i = 0; i < 4; i++) std::printf("risk %d %llu\n", i, (unsigned long long)risk[i]);
        for (int i = 0; i < 8; i++) std::printf("run %d %llu\n", 1 << (i + 1), (unsigned long long)run[i]);
        std::printf("window A %llu\nwindow U %llu\nguard held %llu\n", (unsigned long long)window[0], (unsigned long long)window[1], (unsigned long long)guard);
        std::printf("count ignored %llu\n", (unsigned long long)ignored);
    }
};

// ------------------------------------------------------------------------------------------------ the order queue on one clock
// A frame takes 12 cycles.  An order decided in cycle g starts its frame in g if the transmitter is free, otherwise it is written to the queue in g + 1 and read in
// the cycle after its start.  It is lost if all places are taken in the cycle in which it would be written, even if one is freed in that same cycle.
struct Queue {
    long last = -1000;
    std::deque<long> in, out;                                                // cycles in which the waiting orders are written and read
    int peak = 0;
    long offer(long g) {                                                     // start cycle, or -1: lost
        while (!out.empty() && out.front() <= g) { out.pop_front(); in.pop_front(); }
        const long s = std::max(g, last + 12);
        if (s > g) {
            const int waiting = int(std::upper_bound(in.begin(), in.end(), g) - in.begin());
            if (waiting >= PLACES) return -1;
            peak = std::max(peak, waiting + (out.empty() || out.front() > g + 1));       // one may be read while this one is written
            in.push_back(g + 1);
            out.push_back(s + 1);
        }
        return last = s;
    }
};

// ------------------------------------------------------------------------------------------------ the three side by side
struct Sink {                                                                // results of the C++ port
    struct Tob { int sym; bool bid; uint32_t bpx; bool ask; uint32_t apx; };
    std::vector<Tob> tob;
    std::vector<int> drop;
    std::vector<std::pair<int, int>> rej;
    std::vector<OrderFrame> ord;
    void on_tob(unsigned s, bool bv, uint32_t bp, bool av, uint32_t ap) { tob.push_back({int(s), bv, bp, av, ap}); }
    void on_drop(unsigned r) { drop.push_back(int(r)); }
    void on_reject(unsigned s, unsigned why) { rej.emplace_back(int(s), int(why)); }
    void on_order(const uint8_t* f) { OrderFrame o; std::copy(f, f + 91, o.begin()); ord.push_back(o); }
    void clear() { tob.clear(); drop.clear(); rej.clear(); ord.clear(); }
};

struct Bench {
    VerilatedContext ctx;
    Vmdp_itch_top d{&ctx};
    uint64_t seed;
    Rng junk;                                                                // values on wires that nobody may look at
    Cover cover;
    long now = 0, free_at = 0;                                               // free_at: first cycle in which the book can take the next message
    int episode = 0;
    uint64_t messages = 0, frames = 0, orders = 0, lost = 0, rejects = 0, full_for = 0, cycles = 0, resets = 0, busy_resets = 0;
    uint64_t crowd = 0, heavy = 0;                                           // most orders and most shares on one level
    int peak = 0, held = 0, waiting = 0;                                     // most waiting orders, most waiting messages; waiting: orders, in this episode

    // of the current episode
    Cfg c;
    std::unique_ptr<Ref> ref;
    std::unique_ptr<Pipeline<Sink>> port;
    Sink sink;
    Queue q;
    uint64_t seq = 1;
    struct { uint32_t good, hb, fcs, msgs, ign, drop, ord, rej, sent, lost, bad, eos, gap, dup, cut, far; } n{}; // the last six stay 0 here: tests/mold/line.cpp has traffic for them
    template <class T> struct Due { long at; T v; };
    std::deque<Due<Out>> tob, rej;
    std::deque<Due<int>> drop;
    std::deque<Due<Out>> ord;
    OrderFrame got{};
    int beat = 0;
    long first = 0, core = 0, core_period = 6400, edge = 0;                  // two clocks: time in ps
    struct Past { Msg m; Out o; long at; };
    std::deque<Past> past;
    std::vector<std::string> log;                                            // for FOLDER

    explicit Bench(uint64_t s) : seed(s), junk(s * 77 + 5) { ctx.randReset(2); ctx.randSeed(int(s % 1000000 + 1)); d.eval(); }

    [[noreturn]] void fail(const char* fmt, ...) {
        va_list a;
        va_start(a, fmt);
        std::printf("FAIL seed %llu, episode %d, cycle %ld: ", (unsigned long long)seed, episode, now);
        std::vprintf(fmt, a);
        std::printf("\n");
        va_end(a);
        std::printf("qty %u en %d signal %d edge %u limits %u %u kill %d guard %d\n", c.qty, c.en, c.sig_en, c.sig_edge, c.max_qty, c.max_exp, c.kill, c.x_guard);
        for (size_t s = 0; s < size_t(SYMS); s++) std::printf("  stock %zu: base %u buy %u collar %u..%u\n", s, c.base_px[s], c.buy_px[s], c.col_lo[s], c.col_hi[s]);
        for (const Past& p : past) {
            std::printf("  cycle %ld: %s ->", p.at, text(p.m).c_str());
            if (p.o.what) std::printf(p.o.moved ? " new order refused %d" : " refused %d", p.o.what);
            if (p.o.moved) std::printf(" stock %d, decision %d", p.o.sym, p.o.why);
            std::printf("\n");
        }
        std::fflush(stdout);
        std::_Exit(1);
    }

    // one cycle of the network clock.  Inputs are set before the call; outputs are read just before the rising edge.
    void taps() {
        if (d.tap_tob_valid) {
            if (tob.empty()) fail("RTL: a book update that nobody asked for");
            const auto [at, o] = tob.front();
            if (!TWO && at != now) fail("RTL: book update %ld cycles late", now - at);
            if (d.tap_tob_sym != o.sym || d.tap_tob_bid_vld != o.bid || d.tap_tob_ask_vld != o.ask || (o.bid && d.tap_tob_bid_px != o.bpx) || (o.ask && d.tap_tob_ask_px != o.apx))
                fail("RTL: stock %d bid %d/%u ask %d/%u, expected stock %d bid %d/%u ask %d/%u", d.tap_tob_sym, d.tap_tob_bid_vld, d.tap_tob_bid_px, d.tap_tob_ask_vld, d.tap_tob_ask_px, o.sym, o.bid, o.bpx, o.ask, o.apx);
            tob.pop_front();
        } else if (!TWO && !tob.empty() && tob.front().at <= now) fail("RTL: a book update is missing");
        if (d.tap_drop_valid) {
            if (drop.empty()) fail("RTL: refused with reason %d, nothing to refuse", d.tap_drop_reason);
            if (!TWO && drop.front().at != now) fail("RTL: refusal %ld cycles late", now - drop.front().at);
            if (d.tap_drop_reason != drop.front().v) fail("RTL: refused with reason %d, expected %d", d.tap_drop_reason, drop.front().v);
            drop.pop_front();
        } else if (!TWO && !drop.empty() && drop.front().at <= now) fail("RTL: a refusal is missing, reason %d", drop.front().v);
        if (d.tap_rej_valid) {
            if (rej.empty()) fail("RTL: a risk reject that nobody asked for");
            if (!TWO && rej.front().at != now) fail("RTL: risk reject %ld cycles late", now - rej.front().at);
            if (d.tap_rej_sym != rej.front().v.sym || d.tap_rej_reason != rej.front().v.why)
                fail("RTL: risk reject of stock %d for %d, expected stock %d for %d", d.tap_rej_sym, d.tap_rej_reason, rej.front().v.sym, rej.front().v.why);
            rej.pop_front();
        } else if (!TWO && !rej.empty() && rej.front().at <= now) fail("RTL: a risk reject is missing");
    }
    void wire() {
        if (!d.m_tvalid) {
            if (beat) fail("RTL: order frame with a hole behind beat %d", beat - 1);
            if (!TWO && !ord.empty() && ord.front().at <= now) fail("RTL: an order is missing");
            return;
        }
        if (!beat) first = now;
        for (int i = 0; i < 8 && beat * 8 + i < 91; i++) got[size_t(beat * 8 + i)] = uint8_t(d.m_tdata >> (8 * i));
        if (d.m_tlast != (beat == 11) || d.m_tkeep != (beat == 11 ? 7 : 255)) fail("RTL: beat %d of an order frame: tlast %d tkeep %02x", beat, d.m_tlast, d.m_tkeep);
        if (++beat < 12) return;
        beat = 0;
        if (ord.empty()) fail("RTL: an order that nobody asked for");
        if (!TWO && ord.front().at != first) fail("RTL: order %ld cycles late", first - ord.front().at);
        n.sent++;
        for (;;) {                                                           // two clocks: orders may be missing, as long as cnt_ovf says how many
            const OrderFrame f = order_frame(c, n.sent, ord.front().v.sym, ord.front().v.apx);
            if (f == got) break;
            if (TWO && ord.size() > 1) { ord.pop_front(); n.lost++; continue; }
            size_t i = 0;
            while (f[i] == got[i]) i++;
            fail("RTL: order frame, byte %zu is %02x, expected %02x (stock %d at %u)", i, got[i], f[i], ord.front().v.sym, ord.front().v.apx);
        }
        ord.pop_front();
    }
    void cycle() {
        d.clk = 0;
        d.eval();
        if (TWO) for (edge += 6400; core <= edge; core += core_period) {
            d.clk_core = 0;
            d.eval();
            if (!d.rst) taps();
            d.clk_core = 1;
            d.eval();
        }
        if (!d.rst) {
            if (!TWO) taps();
            wire();
            held = std::max(held, int(d.dbg_msgq_count));
            waiting = std::max(waiting, int(d.dbg_ordq_count));
        }
        d.clk = 1;
        d.eval();
        now++;
        cycles++;
    }
    void idle(long k) {
        for (; k > 0; k--) {
            d.s_tvalid = 0;
            d.s_tdata = junk();
            d.s_tkeep = CData(junk());
            d.s_tlast = junk() & 1;
            d.s_tuser = junk() & 1;
            cycle();
        }
    }

    void start(const Cfg& cfg) {
        c = cfg;
        episode++;
        ref = std::make_unique<Ref>(c);
        port = std::make_unique<Pipeline<Sink>>(c);
        q = Queue{};
        waiting = 0;
        n = {};
        seq = 1;                                                             // other numbers: tests/mold/line.cpp
        past.clear();
        tob.clear();
        drop.clear();
        rej.clear();
        ord.clear();
        [](auto& x) { if constexpr (requires { x.cfg_trading; }) x.cfg_trading = CData((1 << SYMS) - 1); }(d);      // commit a77cf2e gives the design trading halts.  This traffic has none
        d.m_tready = 1;                                                      // a MAC that takes every beat at once
        const auto prices = [](auto& port, const PerStock& v) { if constexpr (requires { port[0]; }) for (size_t i = 0; i < size_t(SYMS); i++) port[i] = v[i]; else port = QData(v[1]) << 32 | v[0]; };    // 2 stocks: 64 bits, not an array
        prices(d.cfg_base_px, c.base_px); prices(d.cfg_buy_px, c.buy_px); prices(d.cfg_col_lo, c.col_lo); prices(d.cfg_col_hi, c.col_hi); d.cfg_x_guard = c.x_guard;
        d.cfg_md_dport = c.md_dport; d.cfg_qty = c.qty; d.cfg_en = c.en; d.cfg_sig_en = c.sig_en; d.cfg_sig_edge = CData(c.sig_edge);
        d.cfg_max_qty = c.max_qty; d.cfg_max_exp = c.max_exp; d.risk_kill = c.kill; d.risk_exp_clr = 0;
        d.cfg_dst_mac = c.dst_mac; d.cfg_src_mac = c.src_mac; d.cfg_src_ip = c.src_ip; d.cfg_dst_ip = c.dst_ip; d.cfg_sport = c.sport; d.cfg_odport = c.o_dport; d.cfg_ip_csum = ip_sum(c);
        d.cfg_session[0] = IData(get(c.session + 6, 4)); d.cfg_session[1] = IData(get(c.session + 2, 4)); d.cfg_session[2] = IData(get(c.session, 2));
        for (int i = 0; i < SYMS; i++) { d.cfg_watch[2 * i] = IData(c.watch[i]); d.cfg_watch[2 * i + 1] = IData(c.watch[i] >> 32); }
        d.cfg_tok_prefix = get(c.ouch, 6); d.cfg_firm = IData(get(c.ouch + 6, 4)); d.cfg_display = c.ouch[10]; d.cfg_capacity = c.ouch[11]; d.cfg_iso = c.ouch[12];
        d.cfg_cross = c.ouch[13]; d.cfg_customer = c.ouch[14]; d.cfg_tif = c.tif; d.cfg_min_qty = c.min_qty;
        d.cfg_ptp_inc = 0x666666666ull; d.cfg_ptp_trim = 0; d.ptp_set_en = 0; d.stat_clear = 0; d.hist_rd_en = 0;
        d.rst = 1;
        beat = 0;
        idle(8);
        d.rst = 0;
        for (int i = 0; !d.o_ready; i++) { idle(1); if (i > 4 * SETS + 100) fail("o_ready never came"); }
        idle(TWO ? 400 : 140);                                               // the tables of prices and thresholds
        free_at = now;
    }
    // the results of a packet that is complete in this cycle
    void expect(const std::vector<Msg>& ms, const std::vector<Out>& os, long commit) {
        for (size_t i = 0; i < ms.size(); i++) {
            const Out& o = os[i];
            const long t = std::max(commit, free_at), u = o.what == TAKEN ? o.slots - 1 : 0;
            free_at = t + o.slots;
            past.push_back({ms[i], o, t});
            if (past.size() > 14) past.pop_front();
            if (o.what == IGNORED) n.ign++;
            else if (o.what) { drop.push_back({t + 3, o.what}); n.drop++; }
            if (o.moved) {
                tob.push_back({t + 4 + u, o});
                if (o.why > 0) { rej.push_back({t + 4 + u, o}); n.rej++; }
                if (o.why == 0) {
                    n.ord++;
                    const long s = TWO ? 0 : q.offer(t + 3 + u);
                    if (s < 0) n.lost++; else ord.push_back({s + 1, o});
                }
            }
        }
    }
    void compare_port(const Bytes& f, const std::vector<Out>& os) {
        sink.clear();
        port->frame(f.data(), f.size() - 64, sink);                          // 64 bytes of slack behind the frame, as in the port's own loader
        size_t t = 0, r = 0, x = 0, k = 0;
        uint32_t token = port->k.orders - uint32_t(sink.ord.size());
        for (const Out& o : os) {
            if (o.what && o.what != IGNORED && (r >= sink.drop.size() || sink.drop[r++] != o.what)) fail("C++: message refused with another reason, or not at all; expected %d", o.what);
            if (!o.moved) continue;
            if (t >= sink.tob.size()) fail("C++: a book update is missing");
            const auto& s = sink.tob[t++];
            if (s.sym != o.sym || s.bid != o.bid || s.ask != o.ask || (o.bid && s.bpx != o.bpx) || (o.ask && s.apx != o.apx))
                fail("C++: stock %d bid %d/%u ask %d/%u, expected stock %d bid %d/%u ask %d/%u", s.sym, s.bid, s.bpx, s.ask, s.apx, o.sym, o.bid, o.bpx, o.ask, o.apx);
            if (o.why > 0 && (x >= sink.rej.size() || sink.rej[x++] != std::pair(o.sym, o.why))) fail("C++: risk reject differs, expected stock %d for %d", o.sym, o.why);
            if (o.why == 0 && (k >= sink.ord.size() || sink.ord[k++] != order_frame(c, ++token, o.sym, o.apx))) fail("C++: order differs, expected stock %d at %u", o.sym, o.apx);
        }
        if (t != sink.tob.size() || r != sink.drop.size() || x != sink.rej.size() || k != sink.ord.size()) fail("C++: more results than expected");
    }
    void send(const uint8_t* f, size_t len, bool bad, double gaps, const std::vector<Msg>& ms, const std::vector<Out>& os, size_t stop = ~size_t(0)) {
        for (size_t at = 0; at < len; at += 8) {
            if (at / 8 == stop) return;                                      // the reset comes in the middle of this packet
            while (gaps > 0 && double(junk() >> 11) * 0x1p-53 < gaps) idle(1);
            const size_t k = std::min<size_t>(8, len - at);
            uint64_t x = junk();
            std::memcpy(&x, f + at, k);
            d.s_tvalid = 1; d.s_tdata = x; d.s_tkeep = CData((1u << k) - 1); d.s_tlast = at + 8 >= len;
            d.s_tuser = d.s_tlast ? bad : junk() & 1;                        // the verdict counts with the last beat only
            if (d.s_tlast && !bad) expect(ms, os, now + 1);
            cycle();
        }
        d.s_tvalid = 0;
        if (bad) n.fcs++; else { n.good++; n.hb += ms.empty(); n.msgs += uint32_t(ms.size()); }
        frames++;
    }
    Bytes packet(const std::vector<Msg>& ms, int tail) {                     // with 64 bytes of slack behind it
        size_t len = 62 + size_t(tail);
        for (const Msg& m : ms) len += 2 + size_t(m.len);
        Bytes f(len + 64);
        for (size_t i = 0; i < len; i++) f[i] = uint8_t(junk());             // addresses, lengths and checksums are not looked at
        put(&f[12], 0x080045, 3);
        f[23] = 17;
        put(&f[36], c.md_dport, 2);
        std::copy(c.session, c.session + 10, &f[42]);
        uint8_t* p = put(put(&f[52], seq, 8), ms.size(), 2);
        for (const Msg& m : ms) { p = put(p, uint64_t(m.len), 2); p = std::copy(m.b.begin(), m.b.begin() + m.len, p); }
        seq += ms.size();
        return f;
    }
    void account() {                                                         // for the totals of the run.  What a reset has cut off is not counted as compared
        messages += n.msgs - std::min<uint64_t>(n.msgs, tob.size() + drop.size());
        orders += n.sent;
        lost += n.lost;
        rejects += n.rej;
        peak = std::max(peak, waiting);
    }
    void finish() {
        for (int quiet = 0, i = 0; quiet < (TWO ? 300 : 24); i++) {
            idle(1);
            quiet = tob.empty() && drop.empty() && rej.empty() && ord.empty() && !d.m_tvalid ? quiet + 1 : 0;
            if (i > 14 * (PLACES + 200) + 4000) {                            // two clocks: the last orders of a full queue may be lost without one behind them
                if (!TWO || !tob.empty() || !drop.empty() || !rej.empty()) fail("results are missing: %zu updates, %zu refusals, %zu rejects, %zu orders", tob.size(), drop.size(), rej.size(), ord.size());
                n.lost += uint32_t(ord.size());
                ord.clear();
            }
        }
        const std::pair<const char*, std::array<uint32_t, 2>> v[] = {
            {"cnt_frm_good", {d.cnt_frm_good, n.good}}, {"cnt_frm_bad", {d.cnt_frm_bad, n.bad}}, {"cnt_fcs", {d.cnt_fcs, n.fcs}}, {"cnt_hb", {d.cnt_hb, n.hb}}, {"cnt_eos", {d.cnt_eos, n.eos}},
            {"cnt_gap", {d.cnt_gap, n.gap}}, {"cnt_dup", {d.cnt_dup, n.dup}}, {"cnt_trunc", {d.cnt_trunc, n.cut}}, {"cnt_msg", {d.cnt_msg, n.msgs}}, {"cnt_ign", {d.cnt_ign, n.ign}},
            {"cnt_drop", {d.cnt_drop, n.drop}}, {"cnt_ord", {d.cnt_ord, n.ord}}, {"cnt_rej", {d.cnt_rej, n.rej}}, {"cnt_ovf", {d.cnt_ovf, n.lost}}, {"cnt_kill", {d.cnt_kill, 0}},
            {"lat_cnt", {d.lat_cnt, n.sent}}, {"orders on the wire", {n.sent + n.lost, n.ord}}, {"C++ messages", {port->k.msgs, n.msgs}}, {"C++ ignored", {port->k.ignored, n.ign}},
            {"C++ drops", {port->k.drops, n.drop}}, {"C++ orders", {port->k.orders, n.ord}}, {"C++ rejects", {port->k.rejects, n.rej}}, {"C++ frames", {port->k.frm_good, n.good}}, {"C++ heartbeats", {port->k.heartbeats, n.hb}},
            {"C++ bad frames", {port->k.frm_bad, n.bad}}, {"C++ ends of session", {port->k.eos, n.eos}}, {"C++ gaps", {port->k.gaps, n.gap}}, {"C++ duplicates", {port->k.dups, n.dup}},
            {"C++ cut packets", {port->k.trunc, n.cut}}, {"cnt_far", {d.cnt_far, n.far}}, {"C++ packets far ahead", {port->k.far, n.far}}};
        for (const auto& [name, x] : v) if (x[0] != x[1]) fail("%s is %u, expected %u", name, x[0], x[1]);
        if (!TWO && q.peak != waiting) fail("the queue held %d orders at most, expected %d", waiting, q.peak);
        account();
    }
};

// ------------------------------------------------------------------------------------------------ random configuration and traffic
struct Gen {
    Rng& r;
    const Cfg& c;
    Ref& k;
    enum Style { MIX, HOT, FULL, FIRE, TOUCH } style = MIX;                  // see next() and touch()
    struct Named { uint64_t ref, ref2; int sym, side; uint32_t px; };
    std::array<Named, 4> last{};                                             // what the last four messages named, newest first
    long left = 0;
    int pair[SYMS] = {}, empty[SYMS] = {};                                   // touch(): 1 + side whose best level goes next, 1 + side that is being emptied
    int target = 0, sym = 0, sym2 = 0, width = 32, scale = 0, run = 0;
    int mid[SYMS], levels[SYMS];
    bool filling = false, stack = false, tiny = false, wear = false;         // stack: the whole table on one level.  tiny: a packet of the shortest messages.  wear: orders of one stock, without end
    bool restart = false;                                                    // goes on after a reset where the last episode was cut off: same setup, same prices
    std::array<uint64_t, 28> hot{};                                          // four sets, seven references each
    uint64_t few = 0, few_at = 0;                                            // half of the new orders go to so many neighbouring sets, which are full most of the time
    uint32_t run_px = 0;
    int run_sym = 0, run_side = 0;

    Gen(Rng& rng, const Cfg& cfg, Ref& ref) : r(rng), c(cfg), k(ref) {
        for (int s = 0; s < SYMS; s++) { levels[s] = int(std::min<uint64_t>(LEVELS, (0xFFFFFFFFull - c.base_px[size_t(s)]) / STEP + 1)); mid[s] = 32; }           // prices above 2^32 do not exist
        for (Named& x : last) x = {r(), r(), 0, 0, c.base_px[0]};
    }
    uint64_t n(uint64_t m) { return r() % m; }
    bool p(int percent) { return n(100) < uint64_t(percent); }
    uint32_t px(int s, int lvl) const { return c.base_px[size_t(s)] + uint32_t(std::clamp(lvl, 0, levels[s] - 1)) * STEP; }
    int lvl(int s, uint32_t x) const { return int((x - c.base_px[size_t(s)]) / STEP); }
    int turn(int s) const { return lvl(s, std::max(c.buy_px[size_t(s)], c.base_px[size_t(s)])); }       // the level where the trigger turns

    int first(int s) const { for (int i = 0; i < s; i++) if (c.watch[i] == c.watch[s]) return i; return s; }      // a stock listed twice has the first place only
    void phase(long budget) {
        const int s = int(n(100));
        style = s < 35 ? MIX : s < 60 ? HOT : s < 85 ? FIRE : FULL;
        const int free_places = ROOM - int(k.all.size());
        if (free_places < ROOM / 4 && p(65)) style = FULL;                   // filling takes most of the messages, so a table that is nearly full is used again
        if (style == FULL && budget < free_places + 1000) style = MIX;
        filling = style == FULL;
        if ((style == FIRE || restart) && c.sig_en && c.sig_edge && p(80)) style = TOUCH;
        restart = false;
        if (wear) style = FIRE;
        left = 100 + long(n(style == FULL ? 9000 : style >= FIRE ? 3500 : 1200));         // counted from when the table is full
        target = style == FULL ? ROOM : int(p(70) ? 20 + n(100) : n(uint64_t(ROOM)));
        few = p(60) ? 1ull << n(7) : 0;
        few_at = r();
        sym = first(p(40) ? 0 : int(n(SYMS)));
        sym2 = first(p(40) ? 0 : int(n(SYMS)));
        for (int i = 0; i < SYMS; i++) pair[i] = empty[i] = 0;
        width = p(40) ? 3 + int(n(4)) : 32;
        for (int s = 0; s < SYMS; s++) mid[s] = std::clamp(p(60) ? turn(s) - 2 + int(n(4)) : int(n(64)), 1, std::max(levels[s] - 1, 1));
        scale = int(n(5));
        stack = filling && p(35);
        run = 0;
        if (stack) {
            run_sym = sym;
            const int top = std::clamp(turn(run_sym), 2, std::max(levels[run_sym] - 2, 2));
            run_side = int(n(2));
            run_px = p(70) ? px(run_sym, top - (run_side == ASK ? 0 : 1)) : price(run_sym, run_side);
            scale = p(75) ? 3 : 0;
        }
        for (size_t s = 0; s < 4; s++) {
            uint64_t* h = &hot[7 * s];
            h[0] = s == 1 ? hot[0] ^ 1ull << n(P_ORD_AW) : s == 3 ? last[0].ref : r();                // the second set is one address bit away from the first
            for (int i = 1; i < 5; i++) h[i] = p(50) ? h[n(uint64_t(i))] ^ 1ull << (P_ORD_AW + n(12)) : r() / SETS * SETS + h[0] % SETS;      // another key, often one bit away
            h[5] = h[0] ^ 1ull << (P_ORD_AW + 12 + n(52 - P_ORD_AW));                                 // the same key, the bits above it differ
            h[6] = h[1] % KEYS + h[5] / KEYS * KEYS;                                                  // the key of one order and the bits above it of another one
        }
    }
    uint64_t other(uint64_t ref) {                                           // in the same set: one bit away, same key or not, or anything
        return p(60) ? ref ^ 1ull << (P_ORD_AW + (p(40) ? n(12) : n(64 - P_ORD_AW))) : r() / SETS * SETS + ref % SETS;
    }
    int stock() { return p(50) ? last[n(2)].sym : p(50) ? sym : int(n(SYMS)); }
    uint32_t shares(int s, int side, uint32_t x) {                           // for an order on this level
        const auto& opp = k.book[s][1 - side];
        const auto it = k.book[s][side].find(x);
        const int64_t here = it == k.book[s][side].end() ? 0 : int64_t(it->second.shs);
        int64_t want = 0;
        if (c.sig_en && c.sig_edge && !opp.empty() && p(12)) {               // where the microprice condition turns: at 2^24 shares on both sides together, or at its threshold
            const auto& o = side == ASK ? *opp.rbegin() : *opp.begin();
            const int64_t other = int64_t(o.second.shs), ticks = std::abs(int64_t(x) - int64_t(o.first)) / STEP, rest = 16 * ticks - int64_t(c.sig_edge);
            want = (rest <= 0 || p(40) ? (1 << 24) - other : side == ASK ? c.sig_edge * other / rest : other * rest / c.sig_edge) + int64_t(n(3)) - 1 - here;
        } else if (here >> 31) {                                             // a total just above a power of two, which a narrower register would take for a small one
            int64_t top = 1ll << 32;
            while (top <= here) top *= 2;
            if (p(stack && top - here <= 0xFFFFFFFFll ? 70 : 6)) want = top - here + int64_t(n(side == ASK ? 40 : 1 << 23));
        }
        if (want > 0 && want <= 0xFFFFFFFFll) return uint32_t(want);
        switch (p(90) ? scale : int(n(5))) {
        case 0: return uint32_t(1 + n(6));
        case 1: return uint32_t(1 + n(1000));
        case 2: return uint32_t((1u << 22) + n(1u << 23));                   // two of these are close to 2^24, where the signal ends
        case 3: return uint32_t(0xFFFFFFFFu - n(4));
        default: return uint32_t(r() >> (32 + n(31))) | 1;
        }
    }
    uint32_t price(int s, int side) {
        const auto& b = k.book[s][side];
        const int how = int(n(100));
        const auto as = [&](const Named& x) { return lvl(x.sym, x.px); };    // the same level, if it was another stock
        if (how < 30) return px(s, as(last[n(4)]));
        if (how < 40) return px(s, as(last[n(2)]) + int(n(5)) - 2);
        if (how < 65 && !b.empty()) {                                        // one of the best levels, or next to the best
            const int step = int(n(7)) - 3;
            if (p(50)) return px(s, lvl(s, side == ASK ? b.begin()->first : b.rbegin()->first) + step);
            return best(s, side, n(5));
        }
        const int away = int(n(uint64_t(width)));
        return p(88) ? px(s, side == ASK ? mid[s] + away : mid[s] - 1 - away) : px(s, int(n(64)));
    }
    uint32_t best(int s, int side, uint64_t i) {                             // price of the i-th best level, or of the last one there is
        const auto& b = k.book[s][side];
        i = std::min<uint64_t>(i, b.size() - 1);
        return side == ASK ? std::next(b.begin(), long(i))->first : std::next(b.rbegin(), long(i))->first;
    }
    uint64_t at_price(int s, int side, uint32_t x) { const auto& w = k.book[s][side].at(x).who; return w[n(w.size())]; }
    uint64_t resting() {                                                     // an order that exists, if there is one
        const int s = stock(), side = int(n(2));
        if (p(65) && !k.book[s][side].empty()) return at_price(s, side, best(s, side, p(50) ? 0 : n(5)));
        return k.all.empty() ? r() : k.all[n(k.all.size())];
    }
    uint64_t free_ref() {                                                    // for an order that the table can take
        for (;;) {
            const uint64_t ref = r() / SETS * SETS + uint64_t(k.open[n(k.open.size())]);
            if (!k.taken(ref)) return ref;
        }
    }
    uint64_t recent() { const Named& x = last[n(4)]; return p(70) ? x.ref : x.ref2; }
    uint64_t old_ref() {                                                     // for messages about an existing order
        if (style == HOT) return hot[n(hot.size())];
        const int how = int(n(100));
        if (how < 35) return recent();
        if (how < 88) return resting();
        if (how < 92 && !k.open.empty()) return free_ref();
        return other(how < 96 ? resting() : recent());                       // in the set of another order
    }
    uint64_t new_ref(uint64_t old) {
        if (style == HOT) return hot[n(hot.size())];
        const int how = int(n(100));
        if (how < 50 && few) return r() / SETS * SETS + (few_at + n(few)) % SETS;
        if (how < 60 && !k.open.empty()) return free_ref();
        if (how < 70) return other(old);
        if (how < 72) return old;
        return how < 82 ? recent() : how < 92 ? other(recent()) : r();
    }
    Msg blank(char t, int len) {
        Msg m;
        m.len = len;
        for (int i = 0; i < 64; i += 8) { const uint64_t x = r(); std::memcpy(&m.b[size_t(i)], &x, 8); }     // the fields nobody uses
        m.b[0] = uint8_t(t);
        return m;
    }
    Msg add(uint64_t ref, int s, int side, uint32_t shs, uint32_t x) {
        const char t = p(75) ? 'A' : 'F';
        Msg m = blank(t, want_len(t));
        put(put(&m.b[11], ref, 8), side == ASK ? 'S' : 'B', 1);
        put(put(put(&m.b[20], shs, 4), c.watch[s], 8), x, 4);
        return m;
    }
    Msg reduce(uint64_t ref) {
        const char t = "ECX"[n(3)];
        Msg m = blank(t, want_len(t));
        const auto it = k.live.find(ref);
        const uint32_t rem = it == k.live.end() ? 1 + uint32_t(n(9)) : it->second.shs;
        const int how = int(n(100));
        const uint32_t part = rem > 1 ? 1 + uint32_t(n(rem - 1)) : 1;
        put(put(&m.b[11], ref, 8), how < 50 ? part : how < 58 ? std::max(rem - 1, 1u) : how < 85 ? rem : how < 92 ? (rem == ~0u ? rem : rem + 1) : how < 97 ? ~0u : 0, 4);
        return m;
    }
    Msg del(uint64_t ref) { Msg m = blank('D', 19); put(&m.b[11], ref, 8); return m; }
    Msg replace(uint64_t ref, uint64_t ref2, uint32_t shs, uint32_t x) { Msg m = blank('U', 35); put(put(put(put(&m.b[11], ref, 8), ref2, 8), shs, 4), x, 4); return m; }

    uint32_t off(uint32_t x) {                                               // a price near x that has no level, if not by accident
        const size_t s = p(60) ? size_t(last[0].sym) : n(SYMS), other = n(SYMS);
        const uint32_t base = c.base_px[s], beyond = base + uint32_t(n(LEVELS)) * STEP;      // the window may end at 2^32: the levels behind that do not exist, and their prices must not be taken for small ones
        const uint32_t bad[] = {x + 1, x - 1, x ^ 1u << n(32), base - STEP, base - 1, base + LEVELS * STEP, uint32_t(r()), 0, 0xFFFFFFFF, beyond,
                                c.base_px[other] + uint32_t(n(LEVELS)) * STEP, c.base_px[other] + uint32_t(n(LEVELS)) * STEP, x - base + c.base_px[other]};      // a level of another stock
        return bad[n(13)];
    }
    Msg misfit(Msg m) {                                                      // a replace whose new order cannot be stored
        if (p(25)) put(&m.b[27], 0, 4); else put(&m.b[31], off(uint32_t(get(&m.b[31], 4))), 4);
        return m;
    }
    Msg spoil(Msg m) {                                                       // one thing wrong with it
        const char t = char(m.b[0]);
        const bool a = t == 'A' || t == 'F';
        const int at = a ? 32 : 31;                                          // price
        switch (n(a ? 6 : t == 'U' ? 4 : 2)) {
        case 0: m.len = 12 + int(n(48)); break;                              // may be the right length by accident
        case 1: m.len = want_len("AFECXDU"[n(7)]); break;                    // that of another type
        case 2: put(&m.b[size_t(at)], off(uint32_t(get(&m.b[size_t(at)], 4))), 4); break;
        case 3: put(&m.b[a ? 20 : 27], 0, 4); break;
        case 4: m.b[19] = p(50) ? uint8_t(m.b[19] ^ 1u << n(8)) : uint8_t(r()); break;
        default: m.b[24 + n(8)] ^= uint8_t(1u << n(8));                      // another stock, one bit away
        }
        return m;
    }
    // One or two stocks at the point where the microprice condition 16 * S * A <= E * (A + B) turns (S: spread in ticks, A and B: shares at the best prices).
    // The size of a level can be seen in that decision only.  Shares are taken from the bid while it holds and from the ask while it does not, so that
    // executions, cancels, Deletes and replaces fire, too.  And in pairs: something happens to the second best level, and then the best one goes, so
    // that the decision depends on a size, a level or a total that has just changed.
    Msg touch() {
        const int s = p(75) ? sym : sym2;
        const auto &a = k.book[s][ASK], &b = k.book[s][BID];
        const int top = std::clamp(turn(s) - 1, 1, std::max(levels[s] - 1, 1));
        const auto front = [&](int side) -> const Ref::Level& { return side == ASK ? a.begin()->second : b.rbegin()->second; };
        const auto behind = [&](int side, int i, int ticks) { return px(s, lvl(s, best(s, side, uint64_t(i))) + (side == ASK ? ticks : -ticks)); };
        if (pair[s] && p(85)) {
            const int side = pair[s] - 1;
            pair[s] = 0;
            if (!k.book[s][side].empty()) return whole(front(side).who[n(front(side).who.size())]);
        }
        if (empty[s] && p(95)) {
            const int side = empty[s] - 1;
            if (!k.book[s][side].empty()) return whole(at_price(s, side, best(s, side, 0)));
            empty[s] = 0;
        }
        if (a.empty() || a.begin()->first > c.buy_px[size_t(s)] || p(4)) return add(new_ref(r()), s, ASK, size_near(s, BID), px(s, top - int(n(3))));
        if (b.empty() || b.rbegin()->first >= a.begin()->first || p(4)) {
            if (!b.empty() && b.rbegin()->first >= a.begin()->first) return whole(at_price(s, BID, b.rbegin()->first));            // no signal on a crossed book
            return add(new_ref(r()), s, BID, size_near(s, ASK), px(s, lvl(s, a.begin()->first) - 1 - int(n(p(80) ? 2 : 34))));
        }
        if (p(1)) empty[s] = 1 + int(n(2));
        if (p(30)) {
            const int side = int(n(2));
            if (k.book[s][side].size() < 2) return add(new_ref(r()), s, side, size_near(s, side), behind(side, 0, 1 + int(n(3))));
            if (front(side).who.size() > 1 && p(80)) return whole(front(side).who[0]);                                            // one order has to be the last one there
            pair[s] = 1 + side;
            const uint32_t x = best(s, side, 1), shs = uint32_t(std::min<uint64_t>(uint64_t(size_near(s, side)) << n(4), 1u << 23));
            switch (n(6)) {
            case 0: return add(new_ref(r()), s, side, shs, x);                                       // the second best gets more
            case 1: return reduce(at_price(s, side, x));                                             // or less
            case 2: return whole(at_price(s, side, x));                                              // or goes: the third takes its place
            case 3: return add(new_ref(r()), s, side, shs, behind(side, 0, 1));                      // a new one between the two, if there is room
            case 4: return add(new_ref(r()), s, side, shs, behind(side, 0, -1));                     // a better one, which goes again at once
            default: { const uint64_t ref = at_price(s, side, x); return replace(ref, new_ref(ref), shs, behind(side, 0, 1 + int(n(2)))); }
            }
        }
        const int side = k.wants(s) ? BID : ASK;
        const Ref::Level& l = front(side);
        const uint64_t A = a.begin()->second.shs, B = b.rbegin()->second.shs, w = 16 * ((a.begin()->first - b.rbegin()->first) / STEP) - c.sig_edge;
        const uint64_t keep = side == ASK ? c.sig_edge * B / w : (w * A - 1) / c.sig_edge;           // most shares of that side with which the condition turns
        const int64_t much = int64_t(l.shs - std::min<uint64_t>(keep, l.shs)) + int64_t(n(3)) - 1;
        const uint64_t ref = l.who[n(l.who.size())];
        if (much > 0 && much <= k.live.at(ref).shs && p(75)) return take(ref, uint32_t(much));
        const int how = int(n(100));
        if (how < 40) return whole(ref);
        if (how < 60) return reduce(ref);
        const Msg m = replace(ref, new_ref(ref), size_near(s, 1 - side), behind(side, 0, int(n(3))));
        return how < 80 ? misfit(m) : m;
    }
    Msg pile() {                                                             // order after order on one level, until the table is full
        const auto &here = k.book[run_sym][run_side], &other = k.book[run_sym][1 - run_side];
        // Only the microprice condition looks at a total, and only at the best level of a book that is not crossed.  So what is in front goes first, and what is too large opposite.
        if (!here.empty() && best(run_sym, run_side, 0) != run_px && (best(run_sym, run_side, 0) < run_px) == (run_side == ASK) && p(90)) return whole(at_price(run_sym, run_side, best(run_sym, run_side, 0)));
        if (!other.empty() && p(90)) {
            const uint32_t x = best(run_sym, 1 - run_side, 0);
            if (x == run_px || (x < run_px) != (run_side == ASK) || other.at(x).shs >> 23) return whole(at_price(run_sym, 1 - run_side, x));
        }
        const auto l = here.find(run_px);
        const uint64_t many = l == here.end() ? 0 : l->second.who.size();
        // A small order opposite, so that the microprice condition looks at the total here.  Around 2^k orders some go: a count that is too short takes one for the last.
        if (other.empty() && p(20)) return add(free_ref(), run_sym, 1 - run_side, 1 + uint32_t(n(5000)), px(run_sym, lvl(run_sym, run_px) + (run_side == ASK ? -1 : 1) * (1 + int(n(2)))));
        if (many > 2 && ((many & (many - 1)) == 0 || ((many - 1) & (many - 2)) == 0) && p(40)) return whole(at_price(run_sym, run_side, run_px));
        return add(free_ref(), run_sym, run_side, shares(run_sym, run_side, run_px), run_px);
    }
    Msg take(uint64_t ref, uint32_t shs) { const char t = "ECX"[n(3)]; Msg m = blank(t, want_len(t)); put(put(&m.b[11], ref, 8), shs, 4); return m; }
    Msg whole(uint64_t ref) {                                                // the whole order goes, one way or another
        const int how = int(n(10));
        return how < 5 ? del(ref) : how < 8 ? take(ref, k.live.at(ref).shs + uint32_t(p(20) && k.live.at(ref).shs < ~0u)) : misfit(replace(ref, new_ref(ref), 1 + uint32_t(n(999)), px(k.live.at(ref).sym, int(n(64)))));
    }
    uint32_t size_near(int s, int side) {                                    // about as much as the best price of that side has
        const auto& o = k.book[s][side];
        const uint64_t x = o.empty() ? 1 + n(5000) : (side == ASK ? o.begin()->second.shs : o.rbegin()->second.shs);
        return uint32_t(std::clamp<uint64_t>(x * (50 + n(200)) / 100, 1, 1u << (p(90) ? 20 : 24)));
    }
    Msg next() {
        const int live = int(k.all.size()), dice = int(n(100));
        if (tiny) return blank(p(50) ? char(r()) : "AFECXDU"[n(7)], 12 + int(n(2)));
        if (filling && live < ROOM) {
            if (dice < 97 && stack) return pile();
            if (dice < 97) { const int s = p(80) ? int(n(SYMS)) : sym, side = int(n(2)); const uint32_t x = price(s, side); return add(free_ref(), s, side, shares(s, side, x), x); }
        } else filling = false;
        if (dice < 3) { Msg m = blank(char(r()), 12 + int(n(39))); return m; }                        // any type, mostly one without an order
        if (stack && dice < 40) { run = 1; }
        if (style == TOUCH && dice < 95) return touch();
        if (style == FIRE && dice < (wear ? 99 : 92)) {                                    // in and out of the trigger with every message
            const int s = wear ? 0 : p(80) ? sym : int(n(SYMS));
            const auto& b = k.book[s][ASK];
            if (!b.empty() && b.begin()->first <= c.buy_px[size_t(s)]) return del(at_price(s, ASK, b.begin()->first));
            const uint32_t x = px(s, turn(s) - int(n(3)));
            return add(new_ref(r()), s, ASK, shares(s, ASK, x), x);
        }
        if (!run && p(3)) {                                                  // a run of hits on one level
            run = 2 + int(n(p(20) ? 90 : 12));
            run_sym = stock();
            run_side = int(n(2));
            run_px = price(run_sym, run_side);
        }
        if (run && dice < 95) {
            run--;
            const auto& b = k.book[run_sym][run_side];
            if (!b.count(run_px) || n(10) < 3) return add(new_ref(r()), run_sym, run_side, shares(run_sym, run_side, run_px), run_px);
            const uint64_t ref = at_price(run_sym, run_side, run_px);
            if (p(50)) return reduce(ref);
            if (p(60)) return del(ref);
            const Msg m = replace(ref, new_ref(ref), shares(run_sym, run_side, run_px), run_px);
            return p(15) ? misfit(m) : m;
        }
        const bool more = p(live < target ? 62 : 38);
        Msg m;
        if (p(15)) {
            const uint64_t ref = old_ref();
            const auto it = k.live.find(ref);
            const int s = it == k.live.end() ? 0 : it->second.sym, side = it == k.live.end() ? 0 : it->second.side;
            const uint32_t x = price(s, side);
            m = replace(ref, new_ref(ref), shares(s, side, x), x);
            if (p(12)) m = misfit(m);
        } else if (more) {
            const int s = stock(), side = p(60) ? last[0].side : int(n(2));
            const uint32_t x = price(s, side);
            m = add(new_ref(r()), s, side, shares(s, side, x), x);
        } else m = p(55) ? reduce(old_ref()) : del(old_ref());
        return !p(6) ? m : p(50) ? spoil(m) : spoil(spoil(m));               // with two things wrong the order of the reasons counts
    }
    void done(const Msg& m, const Out& o) {
        const bool u = m.b[0] == 'U';
        std::rotate(last.begin(), last.end() - 1, last.end());
        last[0] = {get(&m.b[11], 8), u ? get(&m.b[19], 8) : last[1].ref2, last[1].sym, last[1].side, last[1].px};
        if (o.moved) { last[0].sym = o.sym; last[0].side = o.side; last[0].px = u && !o.what ? o.px2 : o.px; }
    }
};

Cfg random_cfg(Rng& r) {
    Cfg c;
    auto n = [&](uint64_t m) { return r() % m; };
    auto p = [&](int percent) { return n(100) < uint64_t(percent); };
    const uint32_t last = 2'000'000'000 - 32 * STEP;                         // half of the window above the highest price OUCH takes as a limit
    const bool own = p(65), own_buy = p(80), collar = p(25);                 // own: every stock has a window of its own, anywhere or overlapping with that of another one
    for (size_t s = 0; s < size_t(SYMS); s++) {
        uint32_t& base = c.base_px[s];
        if (s && !own) base = c.base_px[0];
        else if (s && p(40)) base = c.base_px[n(s)] + uint32_t(int32_t(n(130)) - 65) * STEP + (p(30) ? uint32_t(n(STEP)) : 0);
        else base = p(50) ? 1'500'000 : p(30) ? uint32_t(r()) : p(30) ? uint32_t(0u - STEP * (1 + n(64)) + n(STEP)) : p(50) ? last : uint32_t(n(3));
        const uint32_t top = uint32_t(std::min<uint64_t>(0xFFFFFFFFull, uint64_t(base) + 63ull * STEP));
        c.buy_px[s] = s && !own_buy ? c.buy_px[0] : p(85) ? uint32_t(std::min<uint64_t>(top, uint64_t(base) + n(64) * STEP + (p(30) ? n(STEP) : 0))) : p(50) ? uint32_t(r()) : base - uint32_t(n(2));
        if (collar) {                                                        // price collar, often with a limit right at the prices of the orders
            const uint32_t lo = p(70) && c.buy_px[s] >= base ? c.buy_px[s] - (c.buy_px[s] - base) % STEP - uint32_t(n(4)) * STEP : base + uint32_t(n(40)) * STEP;
            c.col_lo[s] = lo + uint32_t(n(3)) - 1;
            c.col_hi[s] = lo + uint32_t(n(p(50) ? 3 : 40)) * STEP + uint32_t(n(3)) - 1;
        }
    }
    c.x_guard = p(40);
    c.qty = p(70) ? 100 : p(50) ? uint32_t(1 + n(999'999)) : uint32_t(999'998 + n(4)) * uint32_t(n(2));
    c.en = !p(3);
    c.kill = p(9);
    c.sig_en = p(50);
    c.sig_edge = uint32_t(n(16));
    c.max_qty = p(80) ? 0xFFFFFFFF : c.qty + uint32_t(n(3)) - 1;
    c.max_exp = p(50) ? 0xFFFFFFFF : p(75) ? c.qty * uint32_t(n(p(50) ? 20 : 300)) + uint32_t(n(3)) - 1 : uint32_t(r());
    c.tif = uint32_t(r()); c.min_qty = uint32_t(r()); c.md_dport = uint16_t(r()); c.sport = uint16_t(r()); c.o_dport = uint16_t(r());
    c.dst_mac = r() >> 16; c.src_mac = r() >> 16; c.src_ip = uint32_t(r()); c.dst_ip = uint32_t(r());
    for (uint8_t& x : c.ouch) x = uint8_t(r());
    for (uint8_t& x : c.session) x = uint8_t(r());
    for (int i = 0; i < SYMS; i++) c.watch[i] = i && p(20) ? c.watch[n(uint64_t(i))] ^ 1ull << n(64) : r();       // some differ in one bit only
    if (p(10)) c.watch[SYMS - 1] = c.watch[0];                               // listed twice
    return c;
}

std::string hex(const uint8_t* p, size_t n) { std::string s; char b[3]; while (n--) { std::snprintf(b, 3, "%02x", *p++); s += b; } return s; }
struct Dump {                                                                // the folder format of baseline/gen_itch_vectors.py
    std::string dir;
    std::ofstream bin, txt;
    uint32_t token = 0;
    Dump(const std::string& d, const Cfg& c) : dir(d) {
        std::filesystem::create_directories(d);
        bin.open(d + "/frames.bin", std::ios::binary);
        txt.open(d + "/expected.txt");
        const auto list = [](const PerStock& v) { std::string t; for (size_t s = 0; s < size_t(SYMS); s++) t += (s ? "," : "") + std::to_string(v[s]); return t; };
        txt << "CFG base_px " << list(c.base_px) << "\nCFG buy_px " << list(c.buy_px) << "\nCFG col_lo " << list(c.col_lo) << "\nCFG col_hi " << list(c.col_hi) << '\n';
        const std::pair<const char*, uint64_t> v[] = {{"x_guard", c.x_guard}, {"qty", c.qty}, {"en", c.en}, {"md_dport", c.md_dport}, {"dst_mac", c.dst_mac}, {"src_mac", c.src_mac},
            {"src_ip", c.src_ip}, {"dst_ip", c.dst_ip}, {"sport", c.sport}, {"o_dport", c.o_dport}, {"tick", STEP}, {"sig_en", c.sig_en}, {"sig_edge", c.sig_edge}, {"max_qty", c.max_qty},
            {"max_exp", c.max_exp}, {"kill", c.kill}, {"tif", c.tif}, {"min_qty", c.min_qty}};
        for (const auto& [k, x] : v) txt << "CFG " << k << ' ' << x << '\n';
        txt << "CFG session " << hex(c.session, 10) << "\nCFG ouch " << hex(c.ouch, 15) << '\n';
        for (int i = 0; i < SYMS; i++) { uint8_t w[8]; put(w, c.watch[i], 8); txt << "CFG watch" << i << ' ' << hex(w, 8) << '\n'; }
    }
    uint32_t frames = 0, bad = 0, msgs = 0, ignored = 0, gaps = 0, dups = 0, hb = 0, eos = 0, cut = 0, drops = 0, far = 0;
    ~Dump() {
        txt << "COUNTS";
        for (const uint32_t x : {frames, bad, msgs, ignored, gaps, dups, hb, eos, cut, drops, token, far}) txt << ' ' << x;
        txt << '\n';
    }
    void packet(const Cfg& c, const Bytes& f, const std::vector<Out>& os) {
        frames++;
        msgs += uint32_t(os.size());
        hb += os.empty();
        const uint32_t len = uint32_t(f.size() - 64);
        bin.write(reinterpret_cast<const char*>(&len), 4);
        bin.write(reinterpret_cast<const char*>(f.data()), len);
        for (const Out& o : os) {
            if (o.what == IGNORED) ignored++;
            else if (o.what) { drops++; txt << "DROP " << int(o.what) << '\n'; }
            if (!o.moved) continue;
            txt << "TOB " << o.sym << ' ' << o.bid << ' ' << o.bpx << ' ' << o.ask << ' ' << o.apx << '\n';
            if (o.why > 0) txt << "REJ " << o.sym << ' ' << o.why << '\n';
            if (o.why == 0) { const OrderFrame x = order_frame(c, ++token, o.sym, o.apx); txt << "ORD " << hex(x.data(), 91) << '\n'; }
        }
    }
};

#ifndef STORM_PARTS                                                          // tests/mold/line.cpp uses everything above with traffic of its own
int run(uint64_t seed, long total, const std::string& folder) {
    auto t = std::make_unique<Bench>(seed);
    Rng r(seed);
    auto n = [&](uint64_t m) { return r() % m; };
    auto p = [&](int percent) { return n(100) < uint64_t(percent); };
    bool again = false;                                                      // the last episode ended with a reset, and this one goes on with the same setup
    while (long(t->messages) < total) {
        if (TWO) t->core_period = p(30) ? 6400 : 3000 + long(n(6000));       // 111 to 333 MHz against 156.25
        Cfg cfg = again ? t->c : random_cfg(r);
        const bool wear = !again && (p(5) || (seed % 10 == 0 && !t->episode)), cut_off = folder.empty() && p(again ? 60 : 20);     // cut_off: ends with a reset in the middle of the traffic
        if (wear) {                                                          // 4,294 orders of 999,999 shares use up the largest limit there is
            cfg.en = true;
            cfg.kill = cfg.sig_en = false;
            cfg.base_px = 1'500'000;
            cfg.buy_px = 1'500'000 + uint32_t(n(64)) * STEP;
            cfg.qty = 999'999 - uint32_t(n(2));
            cfg.max_qty = cfg.max_exp = 0xFFFFFFFF;
            cfg.col_lo = 0;
            cfg.col_hi = 0xFFFFFFFF;
            cfg.x_guard = false;
        }
        t->start(cfg);
        std::unique_ptr<Dump> dump;
        if (!folder.empty()) dump = std::make_unique<Dump>(folder + "/" + std::to_string(t->episode), t->c);
        Gen g(r, t->c, *t->ref);
        g.wear = wear;
        g.restart = again;
        again = cut_off && p(80);
        const double gaps = p(75) ? 0 : double(n(50)) / 100;                 // idle cycles inside packets
        const int cut = int(n(4)), damaged = p(50) ? 3 : 0;
        std::vector<Msg> ms;
        std::vector<Out> os;
        std::vector<char> was_full;
        for (long todo = std::min(total - long(t->messages), wear ? 11000 : cut_off && p(80) ? 50 + long(n(2000)) : p(50) ? 1000 + long(n(9000)) : 2 * ROOM + long(n(24000))); todo > 0;) {
            if (g.left <= 0) g.phase(todo);
            const bool dense = g.style >= Gen::FIRE && p(90);                // orders as fast as the wire can bring them
            g.tiny = n(200) == 0;
            const int k = g.tiny || dense ? 3 : p(70) ? cut : int(n(4));
            const size_t room = 62 + (k == 3 ? 1452 : n(1453)), most = n(40) == 0 ? 0 : k == 0 ? 1 : k == 1 ? 1 + n(4) : k == 2 ? 1 + n(20) : 200;
            ms.clear();
            os.clear();
            was_full.clear();
            for (size_t len = 62; ms.size() < most;) {
                const Msg m = g.next();
                if (len + 2 + size_t(m.len) > std::max<size_t>(room, 140)) break;                 // a new message is drawn for the next packet
                len += 2 + size_t(m.len);
                was_full.push_back(int(t->ref->all.size()) == ROOM);
                const Out o = t->ref->apply(m);
                if (o.moved && !o.what) {
                    const auto& side = t->ref->book[o.sym][o.side];
                    if (const auto l = side.find(o.slots == 2 ? o.px2 : o.px); l != side.end()) { t->crowd = std::max(t->crowd, uint64_t(l->second.who.size())); t->heavy = std::max(t->heavy, l->second.shs); }
                }
                g.done(m, o);
                if (!g.filling) g.left--;
                ms.push_back(m);
                os.push_back(o);
                t->full_for += size_t(was_full.back());
            }
            const Bytes f = t->packet(ms, p(97) ? 0 : int(n(9)));
            t->compare_port(f, os);
            if (dump) dump->packet(t->c, f, os);
            if (p(damaged)) {                                                // the same packet, damaged, in front of the good one
                Bytes x(f.begin(), f.end() - 64);
                for (size_t i = 1 + n(6); i > 0; i--) x[n(x.size())] ^= uint8_t(1u << n(8));
                if (p(30)) x.resize(1 + n(x.size()));
                t->send(x.data(), x.size(), true, gaps, ms, os);
                if (p(50)) t->idle(long(n(5)));
            }
            t->send(f.data(), f.size() - 64, false, gaps, ms, os);
            if (!TWO) {                                                      // when the book has taken them: expect() has just worked it out
                long at = t->free_at;
                for (const Out& o : os) at -= o.slots;
                // messages of one packet follow each other without a pause
                for (size_t i = 0; i < ms.size(); i++) { t->cover.message(at, ms[i], os[i], was_full[i]); at += os[i].slots; }
            }
            todo -= long(ms.size());
            if (cut_off && todo <= 0) {                                      // part of one more packet, whose messages must leave no trace
                const Bytes x = t->packet(ms, 0);
                t->send(x.data(), x.size() - 64, false, gaps, {}, {}, p(75) ? n(6) : n((x.size() - 64 + 7) / 8));
                t->resets++;
                t->busy_resets += !t->tob.empty() || !t->ord.empty() || t->beat;
                break;
            }
            if (!dense && !p(60)) t->idle(p(60) ? 3 : p(90) ? long(n(20)) : long(n(400)));
        }
        if (cut_off) t->account(); else t->finish();
    }
    t->cover.end_run();
    t->cover.print();
    std::printf("count messages %llu\ncount episodes %d\ncount frames %llu\ncount orders %llu\ncount lost %llu\ncount rejects %llu\ncount full_table %llu\ncount cycles %llu\ncount resets %llu\ncount busy_resets %llu\nmax waiting_orders %d\nmax held_messages %d\nmax level_orders %llu\nmax level_shares %llu\n",
                (unsigned long long)t->messages, t->episode, (unsigned long long)t->frames, (unsigned long long)t->orders, (unsigned long long)t->lost, (unsigned long long)t->rejects,
                (unsigned long long)t->full_for, (unsigned long long)t->cycles, (unsigned long long)t->resets, (unsigned long long)t->busy_resets, t->peak, t->held, (unsigned long long)t->crowd, (unsigned long long)t->heavy);
    return 0;
}

// ------------------------------------------------------------------------------------------------ the densest burst of orders
// With the microprice on, taking a share from the ask fires and taking one from the bid ends the condition: 42 bytes per order, and the first order of
// each stock needs one Delete only.
int burst(long gap, long core_period, const std::vector<int>& cuts) {
    auto t = std::make_unique<Bench>(1);
    Rng r(1);
    Cfg c;
    c.sig_en = true;
    for (int i = 0; i < SYMS; i++) c.watch[i] = r();
    if (TWO) t->core_period = core_period;
    t->start(c);
    Gen g(r, t->c, *t->ref);
    int total = 0;
    for (const int k : cuts) total += k;
    const int each = (total + SYMS) / 2 / SYMS + 2;                          // orders per stock
    std::vector<Msg> ms;
    std::vector<Out> os;
    auto send = [&](bool measured) {
        const Bytes f = t->packet(ms, 0);
        for (const Msg& m : ms) os.push_back(t->ref->apply(m));
        t->compare_port(f, os);
        t->send(f.data(), f.size() - 64, false, 0, ms, os);
        t->idle(measured ? gap : 20);
        ms.clear();
        os.clear();
    };
    uint64_t next = 0;
    std::vector<uint64_t> bids[SYMS], asks[SYMS];
    for (int s = 0; s < SYMS; s++) for (int i = 0; i < 2 * each; i++) {      // one ask more than bids: the condition is just not met
        for (const int side : {ASK, BID}) if (side == ASK || i) { (side == ASK ? asks : bids)[s].push_back(next); ms.push_back(g.add(next++, s, side, 1, g.px(s, side == ASK ? 20 : 19))); }
        if (ms.size() > 30) send(false);
    }
    if (!ms.empty()) send(false);
    t->idle(100);
    if (t->n.ord) t->fail("an order before the burst");
    int m = 0;
    const long begin = t->now;
    for (const int k : cuts) {
        for (int i = 0; i < k; i++, m++) {
            const int s = m < SYMS ? m : (m - SYMS) / 2 % SYMS;
            auto& v = m < SYMS || (m - SYMS) % 2 ? asks[s] : bids[s];
            ms.push_back(g.del(v.back()));
            v.pop_back();
        }
        send(true);
    }
    const long end = t->now;
    t->finish();
    std::printf("%d Deletes in %zu packets, %ld cycles: %u orders, %u lost, %d waiting at most\n", total, cuts.size(), end - begin, t->n.ord, t->n.lost, t->peak);
    return 0;
}
// The packets that bring so many Deletes through the book in the least time, out of all there are, by the timing rules that expect() holds against the RTL (one clock):
// a packet of k takes ceil((62 + 21 k) / 8) cycles and the pause behind it, and at its end its messages are worked off one per cycle, behind those of the packet before.
// The least time is also the worst for the queue: the transmitter needs 12 cycles for each order, whatever the packets look like.
std::vector<int> densest(int deletes, long gap) {
    constexpr int FULL_PACKET = (1514 - 62) / 21;
    struct Best { long time; int k; };                                       // of the rest of the burst, with k Deletes in the next packet
    std::vector<std::array<Best, FULL_PACKET + 1>> best(size_t(deletes) + 1);      // by what is left and by how long the book is still busy when the packet before ends
    auto busy = [&](int lag, int k) { return int(std::max(lag - gap - (62 + 21 * k + 7) / 8, 0l)) + k; };
    for (int left = 0; left <= deletes; left++) for (int lag = 0; lag <= FULL_PACKET; lag++) {
        Best& x = best[size_t(left)][size_t(lag)] = {left ? LONG_MAX : lag, 0};
        for (int k = 1; k <= std::min(FULL_PACKET, left); k++) {
            const long time = gap + (62 + 21 * k + 7) / 8 + best[size_t(left - k)][size_t(busy(lag, k))].time;
            if (time < x.time) x = {time, k};
        }
    }
    int k = 1;                                                               // the clock starts at the end of the first packet
    for (int i = 2; i <= std::min(FULL_PACKET, deletes); i++) if (best[size_t(deletes - i)][size_t(i)].time < best[size_t(deletes - k)][size_t(k)].time) k = i;
    std::vector<int> cuts;
    for (int left = deletes, lag = 0; left; k = best[size_t(left)][size_t(lag)].k) {
        lag = cuts.empty() ? k : busy(lag, k);
        cuts.push_back(k);
        left -= k;
    }
    return cuts;
}
int worst(long gap, long core_period, int orders) {
    const std::vector<int> cuts = densest(2 * orders - SYMS, gap);
    std::printf("cuts");
    for (const int k : cuts) std::printf(" %d", k);
    std::printf("\n");
    return burst(gap, core_period, cuts);
}
#endif
}  // namespace

#ifndef STORM_PARTS
int main(int argc, char** argv) {
    const std::vector<std::string> a(argv + 1, argv + argc);
    if (a.size() >= 3 && a[0] == "run") return run(std::stoull(a[1]), std::stol(a[2]), a.size() > 3 ? a[3] : "");
    if (a.size() >= 4 && a[0] == "burst") {
        std::vector<int> cuts;
        for (size_t i = 3; i < a.size(); i++) cuts.push_back(std::stoi(a[i]));
        return burst(std::stol(a[1]), std::stol(a[2]), cuts);
    }
    if (a.size() == 4 && a[0] == "worst" && 2 * std::stoi(a[3]) > SYMS) return worst(std::stol(a[1]), std::stol(a[2]), std::stoi(a[3]));
    std::fprintf(stderr, "storm run SEED MESSAGES [FOLDER] | storm burst GAP CORE CUT ... | storm worst GAP CORE ORDERS\n");
    return 2;
}
#endif
