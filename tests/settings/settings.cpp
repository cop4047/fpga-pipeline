// Settings that change between two messages, without a reset, while nothing is in the design: rtl/mdp_itch_top.sv against the reference of tests/random/storm.cpp, which is written from docs/ITCH50.md and
// reads its settings anew for every message.  The promises are in the head of test_settings.py.
//
//   settings run SEED MESSAGES [SETTLE [FIELD]]   random traffic, stopped and drained every few hundred messages; then some settings change, SETTLE cycles of the book's clock pass, and it goes on.
//                                                 SETTLE: two walks over all levels and 16 cycles unless given.  FIELD: only this one changes (its number in NAMES)
//                                                 After a change of the feed's port or session some packets still come with the old ones, and must count as bad
//   settings name HOW CASE                        one place of the watch list gets another stock.  HOW: live, reset (the same with a reset), stay (only the threshold changes).  CASE: offer, halt, used, limit
// Exit code 0: no difference, and a line RESULT.  1: a difference, printed with the messages in front of it.
#define STORM_PARTS
#include "../random/storm.cpp"

namespace {
enum Field { EN, SIGNAL, EDGE, GUARD, QTY, MAX_QTY, MAX_EXP, BUY, COLLAR, KILL, ORDER, FEED, FIELDS };
const char* const NAMES[FIELDS] = {"en", "signal", "edge", "guard", "qty", "max_qty", "max_exp", "buy", "collar", "kill", "order", "feed"};      // order: everything in the frame that is the same for all orders

void copy(Cfg& to, const Cfg& from, int f) {
    switch (f) {
        case EN: to.en = from.en; break;
        case SIGNAL: to.sig_en = from.sig_en; break;
        case EDGE: to.sig_edge = from.sig_edge; break;
        case GUARD: to.x_guard = from.x_guard; break;
        case QTY: to.qty = from.qty; break;
        case MAX_QTY: to.max_qty = from.max_qty; break;
        case MAX_EXP: to.max_exp = from.max_exp; break;
        case BUY: to.buy_px = from.buy_px; break;
        case COLLAR: to.col_lo = from.col_lo; to.col_hi = from.col_hi; break;
        case KILL: to.kill = from.kill; break;
        case ORDER:
            to.dst_mac = from.dst_mac; to.src_mac = from.src_mac; to.src_ip = from.src_ip; to.dst_ip = from.dst_ip; to.sport = from.sport; to.o_dport = from.o_dport;
            to.tif = from.tif; to.min_qty = from.min_qty; std::copy(from.ouch, from.ouch + 15, to.ouch); break;
        case FEED: to.md_dport = from.md_dport; std::copy(from.session, from.session + 10, to.session); break;                    // the numbers of the messages go on (SHARED.md, 5)
    }
}

struct Live : Bench {
    using Bench::Bench;
    uint32_t ox_first = 1;                                                   // cfg_ox_first of the last reset
    uint64_t changes[FIELDS] = {}, matter[FIELDS] = {}, silent = 0, strangers = 0;      // strangers: packets with the port or the session from before a change.  matter: decisions that would have been different with the old value.  silent: two changes with no message in between
    Cfg old;                                                                 // the settings in front of the last change
    unsigned mask = 0;                                                       // what the last change has changed

    void pins() {                                                            // as in start(), without the base prices and the names
        const auto prices = [](auto& port, const PerStock& v) { if constexpr (requires { port[0]; }) for (size_t i = 0; i < size_t(SYMS); i++) port[i] = v[i]; else port = QData(v[1]) << 32 | v[0]; };
        prices(d.cfg_buy_px, c.buy_px); prices(d.cfg_col_lo, c.col_lo); prices(d.cfg_col_hi, c.col_hi); d.cfg_x_guard = c.x_guard;
        d.cfg_md_dport = c.md_dport; d.cfg_qty = c.qty; d.cfg_en = c.en; d.cfg_sig_en = c.sig_en; d.cfg_sig_edge = CData(c.sig_edge);
        d.cfg_max_qty = c.max_qty; d.cfg_max_exp = c.max_exp; d.risk_kill = c.kill;
        d.cfg_dst_mac = c.dst_mac; d.cfg_src_mac = c.src_mac; d.cfg_src_ip = c.src_ip; d.cfg_dst_ip = c.dst_ip; d.cfg_sport = c.sport; d.cfg_odport = c.o_dport; d.cfg_ip_csum = ip_sum(c);
        d.cfg_session[0] = IData(get(c.session + 6, 4)); d.cfg_session[1] = IData(get(c.session + 2, 4)); d.cfg_session[2] = IData(get(c.session, 2));
        d.cfg_tok_prefix = get(c.ouch, 6); d.cfg_firm = IData(get(c.ouch + 6, 4)); d.cfg_display = c.ouch[10]; d.cfg_capacity = c.ouch[11]; d.cfg_iso = c.ouch[12];
        d.cfg_cross = c.ouch[13]; d.cfg_customer = c.ouch[14]; d.cfg_tif = c.tif; d.cfg_min_qty = c.min_qty;
    }
    void settle(long core_cycles) { idle(TWO ? (core_cycles * core_period + 6399) / 6400 : core_cycles); }
    void drain() {                                                           // until every result is out and nothing leaves any more
        for (int quiet = 0, i = 0; quiet < (TWO ? 300 : 24); i++) {
            idle(1);
            quiet = tob.empty() && drop.empty() && rej.empty() && ord.empty() && !d.m_tvalid ? quiet + 1 : 0;
            if (i > 14 * (PLACES + 200) + 4000) {                            // two clocks: the last orders of a full queue may be lost without one behind them
                if (!TWO || !tob.empty() || !drop.empty() || !rej.empty()) fail("results are missing: %zu updates, %zu refusals, %zu rejects, %zu orders", tob.size(), drop.size(), rej.size(), ord.size());
                n.lost += uint32_t(ord.size());
                ord.clear();
            }
        }
    }
    void end() {                                                             // finish() without the C++ port, which copies its settings when it is made
        drain();
        const std::pair<const char*, std::array<uint32_t, 2>> v[] = {
            {"cnt_frm_good", {d.cnt_frm_good, n.good}}, {"cnt_frm_bad", {d.cnt_frm_bad, n.bad}}, {"cnt_trunc", {d.cnt_trunc, 0}}, {"cnt_far", {d.cnt_far, 0}}, {"cnt_fcs", {d.cnt_fcs, n.fcs}}, {"cnt_hb", {d.cnt_hb, n.hb}}, {"cnt_gap", {d.cnt_gap, 0}}, {"cnt_dup", {d.cnt_dup, 0}},
            {"cnt_msg", {d.cnt_msg, n.msgs}}, {"cnt_ign", {d.cnt_ign, n.ign}}, {"cnt_drop", {d.cnt_drop, n.drop}}, {"cnt_ord", {d.cnt_ord, n.ord}}, {"cnt_rej", {d.cnt_rej, n.rej}}, {"cnt_ovf", {d.cnt_ovf, n.lost}},
            {"cnt_kill", {d.cnt_kill, 0}}, {"lat_cnt", {d.lat_cnt, n.sent}}, {"orders on the wire", {n.sent + n.lost, n.ord}}, {"ox_next", {d.ox_next, ox_first}}};
        for (const auto& [name, x] : v) if (x[0] != x[1]) fail("%s is %u, expected %u", name, x[0], x[1]);
        account();
    }
    int verdict(const Out& o, bool was, uint64_t sent) const {               // Out::why with the settings as they are in c now
        if (!ref->wants(o.sym) || was) return -1;
        return (c.qty == 0 || c.qty > c.max_qty || c.qty >= 1'000'000 ? 1 : 0) | (o.apx < c.col_lo[size_t(o.sym)] || o.apx > std::min(c.col_hi[size_t(o.sym)], 1'999'999'900u) ? 2 : 0) |
               (sent + c.qty > c.max_exp ? 4 : 0) | (c.kill ? 8 : 0);
    }
    Out apply(const Msg& m) {
        bool was[SYMS];
        uint64_t sent[SYMS];
        std::copy(ref->was, ref->was + SYMS, was);
        std::copy(ref->sent, ref->sent + SYMS, sent);
        const Out o = ref->apply(m);
        if (!o.moved || !mask) return o;
        if (verdict(o, was[o.sym], sent[o.sym]) != o.why) fail("the bench: verdict() and the reference differ");
        const Cfg now_c = c;
        for (int f = 0; f < ORDER; f++) if (mask >> f & 1) {
            copy(c, old, f);
            matter[f] += verdict(o, was[o.sym], sent[o.sym]) != o.why;
            c = now_c;
        }
        matter[ORDER] += (mask >> ORDER & 1) && !o.why;
        matter[FEED] += mask >> FEED & 1;
        return o;
    }
};

// New values for the settings in `mask`.  The base prices and the names stay.
void change(Live& t, Rng& r, unsigned mask) {
    auto n = [&](uint64_t m) { return r() % m; };
    auto p = [&](int percent) { return n(100) < uint64_t(percent); };
    Cfg x = random_cfg(r);
    const Cfg& c = t.c;
    x.en = !p(20);
    x.kill = p(20);
    x.x_guard = p(50);
    if (mask >> QTY & 1) x.qty = p(70) ? uint32_t(1 + n(400)) : x.qty; else x.qty = c.qty;
    if (p(50)) {                                                             // the next session often differs in one character only
        std::copy(c.session, c.session + 10, x.session);
        x.session[n(10)] ^= uint8_t(1u << n(8));
        if (p(50)) x.md_dport = c.md_dport;
    }
    x.max_qty = p(50) ? 0xFFFFFFFF : x.qty + uint32_t(n(3)) - 1;
    const uint64_t sent = t.ref->sent[n(uint64_t(SYMS))];                    // the limit often lands near what one of the stocks has already used up, above it or below
    x.max_exp = p(40) ? 0xFFFFFFFF : uint32_t(std::min<uint64_t>(0xFFFFFFFF, sent + x.qty * n(8) + n(3) - (sent ? 1 : 0)));
    const bool collar = p(60);
    for (size_t s = 0; s < size_t(SYMS); s++) {
        const uint32_t base = c.base_px[s], top = uint32_t(std::min<uint64_t>(0xFFFFFFFFull, uint64_t(base) + 63ull * STEP));
        x.buy_px[s] = p(25) ? c.buy_px[s] : p(90) ? uint32_t(std::min<uint64_t>(top, uint64_t(base) + n(64) * STEP + (p(30) ? n(STEP) : 0))) : p(50) ? uint32_t(r()) : base - uint32_t(n(2));
        const uint32_t buy = mask >> BUY & 1 ? x.buy_px[s] : c.buy_px[s];
        const uint32_t lo = p(70) && buy >= base ? buy - (buy - base) % STEP - uint32_t(n(4)) * STEP : base + uint32_t(n(40)) * STEP;
        x.col_lo[s] = collar ? lo + uint32_t(n(3)) - 1 : 0;
        x.col_hi[s] = collar ? lo + uint32_t(n(p(50) ? 3 : 40)) * STEP + uint32_t(n(3)) - 1 : 0xFFFFFFFF;
    }
    t.old = c;
    for (int f = 0; f < FIELDS; f++) if (mask >> f & 1) { copy(t.c, x, f); t.changes[f]++; }
    t.mask = mask;
    t.pins();
    t.d.cfg_trading = CData(r());                                            // these two are taken over by a reset only
    t.d.cfg_ox_first = IData(r());
}

int random_run(uint64_t seed, long total, long settle, int only) {
    auto t = std::make_unique<Live>(seed);
    Rng r(seed);
    auto n = [&](uint64_t m) { return r() % m; };
    auto p = [&](int percent) { return n(100) < uint64_t(percent); };
    while (long(t->messages) < total) {
        if (TWO) t->core_period = p(30) ? 6400 : 3000 + long(n(6000));
        t->d.cfg_ox_first = t->ox_first = IData(r());
        t->mask = 0;
        t->start(random_cfg(r));
        Gen g(r, t->c, *t->ref);
        std::vector<Msg> ms;
        std::vector<Out> os;
        const int phases = 4 + int(n(24));
        bool spoke = true;
        for (int k = 0; k < phases; k++) {
            g.left = 0;
            long todo = p(15) ? 0 : p(50) ? 1 + long(n(60)) : 50 + long(n(900));
            t->silent += !todo && !spoke;
            spoke = todo;
            while (todo > 0) {
                if (g.left <= 0) { g.phase(todo); if (g.filling) { g.filling = false; g.style = Gen::MIX; } }
                const size_t room = 140 + n(1375), most = p(40) ? 1 : p(50) ? 1 + n(5) : 200;
                ms.clear();
                os.clear();
                for (size_t len = 62; ms.size() < most;) {
                    const Msg m = g.next();
                    if (len + 2 + size_t(m.len) > room) break;
                    len += 2 + size_t(m.len);
                    const Out o = t->apply(m);
                    g.done(m, o);
                    g.left--;
                    ms.push_back(m);
                    os.push_back(o);
                }
                const Bytes f = t->packet(ms, 0);
                if ((t->mask >> FEED & 1) && p(10)) {                        // the same packet from the feed that is not wanted any more: it changes nothing but cnt_frm_bad
                    Bytes x = f;
                    const int which = 1 + int(n(3));
                    if (which & 1) put(&x[36], t->old.md_dport, 2);
                    if (which & 2) std::copy(t->old.session, t->old.session + 10, &x[42]);
                    if (!std::equal(x.begin(), x.begin() + 62, f.begin())) {
                        t->send(x.data(), x.size() - 64, false, 0, {}, {});
                        t->n.good--; t->n.hb--; t->n.bad++;
                        t->strangers++;
                    }
                }
                t->send(f.data(), f.size() - 64, false, 0, ms, os);
                todo -= long(ms.size());
                if (p(30)) t->idle(long(n(20)));
            }
            t->drain();
            unsigned mask = 0;
            if (only >= 0) mask = 1u << only;
            else if (p(50)) mask = 1u << n(FIELDS);
            else mask = unsigned(r()) & ((1u << FIELDS) - 1);
            change(*t, r, mask);
            t->settle(settle);
        }
        t->end();
    }
    std::printf("RESULT messages=%llu episodes=%d orders=%llu rejects=%llu lost=%llu cycles=%llu silent=%llu strangers=%llu", (unsigned long long)t->messages, t->episode, (unsigned long long)t->orders,
                (unsigned long long)t->rejects, (unsigned long long)t->lost, (unsigned long long)t->cycles, (unsigned long long)t->silent, (unsigned long long)t->strangers);
    for (int f = 0; f < FIELDS; f++) std::printf(" c_%s=%llu m_%s=%llu", NAMES[f], (unsigned long long)t->changes[f], NAMES[f], (unsigned long long)t->matter[f]);
    std::printf("\n");
    return 0;
}

// ---- another stock in the same place.  Nothing is compared here: what leaves is printed
constexpr uint64_t OLD = 0x4141504C20202020ull, NEW = 0x4D53465420202020ull;                                                       // "AAPL    ", "MSFT    "
Msg offer(uint64_t ref, uint64_t stock, uint32_t px) {
    Msg m;
    m.len = 36;
    m.b[0] = 'A';
    put(&m.b[11], ref, 8); m.b[19] = 'S'; put(&m.b[20], 100, 4); put(&m.b[24], stock, 8); put(&m.b[32], px, 4);
    return m;
}
Msg action(uint64_t stock, char state) {
    Msg m;
    m.len = 25;
    m.b[0] = 'H';
    put(&m.b[11], stock, 8); m.b[19] = uint8_t(state);
    return m;
}
Msg gone(uint64_t ref) {
    Msg m;
    m.len = 19;
    m.b[0] = 'D';
    put(&m.b[11], ref, 8);
    return m;
}
int name(const std::string& how, const std::string& what) {
    auto t = std::make_unique<Live>(1);
    int orders = 0;
    uint64_t stock = 0;
    uint32_t px = 0;
    int reason = 0;                                                          // of the last refusal by the risk gate
    // the design without the comparison
    auto step = [&] {
        auto& d = t->d;
        d.clk = 0; d.eval();
        if (TWO) for (t->edge += 6400; t->core <= t->edge; t->core += t->core_period) { d.clk_core = 0; d.eval(); if (d.tap_rej_valid) reason = d.tap_rej_reason; d.clk_core = 1; d.eval(); }
        else if (d.tap_rej_valid) reason = d.tap_rej_reason;
        if (d.m_tvalid) {
            for (int i = 0; i < 8 && t->beat * 8 + i < 91; i++) t->got[size_t(t->beat * 8 + i)] = uint8_t(d.m_tdata >> (8 * i));
            t->beat++;
            if (d.m_tlast) { t->beat = 0; orders++; stock = get(&t->got[62], 8); px = uint32_t(get(&t->got[70], 4)); }
        }
        d.clk = 1; d.eval();
    };
    auto rest = [&](int k) { t->d.s_tvalid = 0; while (k--) step(); };
    auto say = [&](const Msg& m) {
        const Bytes f = t->packet({m}, 0);
        for (size_t at = 0, len = f.size() - 64; at < len; at += 8) {
            uint64_t x = 0;
            const size_t k = std::min<size_t>(8, len - at);
            std::memcpy(&x, &f[at], k);
            t->d.s_tvalid = 1; t->d.s_tdata = x; t->d.s_tkeep = CData((1u << k) - 1); t->d.s_tlast = at + 8 >= len; t->d.s_tuser = 0;
            step();
        }
        rest(400);
    };
    const bool halt = what == "halt", used = what == "used", limit = what == "limit";
    Cfg c;
    for (int i = 0; i < SYMS; i++) c.watch[i] = 0x2020202020202020ull + uint64_t(i);
    c.watch[0] = OLD;
    c.base_px = 1'500'000;
    const auto at = [](int level) { return 1'500'000 + uint32_t(level) * STEP; };
    c.buy_px = at(25);
    if (limit) c.max_exp = 100;                                              // one order
    t->d.cfg_ox_first = 1;
    t->start(c);
    if (halt) { say(action(NEW, 'H')); say(action(OLD, 'T')); }              // the new stock is halted.  It is not on the list yet, so the design does not hear it
    else if (used || limit) { say(offer(1, OLD, at(20))); if (limit) say(gone(1)); }          // brings an order for the old stock.  used: the offer stays, limit: it is taken back
    else say(offer(1, OLD, at(30)));                                         // above the threshold: no order
    const int before = orders;
    rest(2000);
    if (how != "stay") c.watch[0] = NEW;
    c.buy_px = at(40);
    if (how == "reset") t->start(c);                                         // ... with cfg_trading = 0 in the case of the halt, below
    else { t->c = c; t->pins(); t->d.cfg_watch[0] = IData(c.watch[0]); t->d.cfg_watch[1] = IData(c.watch[0] >> 32); }
    if (how == "reset" && halt) {                                            // the state of the new stock is not known to a design that has not heard it: the documented value is 0
        t->d.cfg_trading = 0; t->d.rst = 1; rest(8); t->d.rst = 0; rest(8 * SETS + 2000); t->seq = 1;
    }
    rest(4000);
    const int quiet = orders;
    say(offer(2, how == "stay" ? OLD : NEW, at(halt ? 30 : used || limit ? 19 : 50)));   // case offer: above the threshold, nobody sells the new stock at 40 or below.  Other cases: below it
    std::printf("RESULT before=%d at_change=%d after=%d new_stock=%d level=%d refused=%u reason=%d\n", before, quiet - before, orders - quiet, stock == NEW, orders ? int((px - at(0)) / STEP) : -1, unsigned(t->d.cnt_rej), reason);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::vector<std::string> a(argv + 1, argv + argc);
    if (a.size() >= 3 && a[0] == "run") return random_run(std::stoull(a[1]), std::stol(a[2]), a.size() > 3 ? std::stol(a[3]) : 2 * SYMS * LEVELS + 16, a.size() > 4 ? std::stoi(a[4]) : -1);
    if (a.size() == 3 && a[0] == "name") return name(a[1], a[2]);
    std::fprintf(stderr, "settings run SEED MESSAGES [SETTLE [FIELD]] | settings name live|reset|stay offer|halt|used|limit\n");
    return 2;
}
