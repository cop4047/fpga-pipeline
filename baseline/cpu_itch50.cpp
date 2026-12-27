// cpu_itch50 -- the ITCH 5.0 / MoldUDP64 pipeline as plain, fast C++ for one CPU core.
//
// Implements exactly the rules in docs/ITCH50.md and model/itch50.py:
// Ethernet/IPv4/UDP screening, MoldUDP64 sequence tracking (gaps, duplicates,
// heartbeats, end of session), length-prefixed message blocks at arbitrary byte
// offsets, ITCH 5.0 Add/Add-MPID/Executed/Executed-with-price/Cancel/Delete/
// Replace, Trading Action (no order for a stock that does not trade), a 64-bit-tagged order table, a 64-level book per
// {symbol, side} with an occupancy bit mask, the edge-armed price trigger and
// the exact 91-byte OUCH 4.2 order frame.
//
//   cpu_itch50 --check  vectors_itch/        bit-exact against the Python model
//   cpu_itch50 --bench  vectors_itch/ [--pin N] [--passes N]
//   cpu_itch50 --replay <folder>      [--pin N] [--passes N]   latency on the time axis of a capture replay, see replay()
//
// Benchmark scope is the same as cpu_baseline.cpp: a frame already in memory
// until the order frame is built in memory. No NIC, kernel, PCIe or TX path.

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#if defined(__x86_64__) || defined(_M_X64)
#include <x86intrin.h>
#define HAVE_TSC 1
#endif
#if defined(__linux__)
#include <sched.h>
#endif

namespace {

constexpr int SYM_W = 3, N_SYM = 1 << SYM_W;
constexpr int LVL_W = 6, N_LVL = 1 << LVL_W;
constexpr int N_SET = 4096, N_WAY = 4;          // order table: the low 12 bits of the reference pick the set,
constexpr uint64_t KEY = (1ull << 24) - 1;      // and no two orders in it may have the same low 24 bits
constexpr uint32_t TICK = 100;  // $0.01 in Price(4); the loader refuses other values
constexpr size_t BLOCKS_OFF = 62, ORDER_FRAME_LEN = 91, MIN_BLOCK = 12;
constexpr uint32_t OUCH_MAX_QTY = 999999, OUCH_MAX_PX = 1999999900;  // see model/itch50.py
constexpr uint16_t EOS_COUNT = 0xFFFF;
constexpr uint64_t FAR = 128;   // a packet this many messages ahead, or more, is not used unless the one before it confirms its number
constexpr int SIG_MAX_SPREAD = 31, SIG_QW = 24;
constexpr uint8_t SIDE_B = 0x42, SIDE_S = 0x53;
enum : uint8_t {
    R_BAD_LEN = 1, R_BAD_SIDE, R_NOT_WATCHED, R_BAD_PRICE, R_BAD_QTY, R_COLLISION, R_DUP_REF, R_UNK_REF
};

struct PerStock {  // a price setting: assign one value for all stocks, or set them one by one
    uint32_t v[N_SYM];
    PerStock(uint32_t x) { for (uint32_t& y : v) y = x; }
    uint32_t& operator[](size_t i) { return v[i]; }
    uint32_t operator[](size_t i) const { return v[i]; }
};
// "123" for all stocks, or one value per stock with commas between them
inline PerStock per_stock(const std::string& s) {
    PerStock p(uint32_t(std::strtoull(s.c_str(), nullptr, 10)));
    size_t at = s.find(',');
    for (size_t i = 1; at != std::string::npos && i < size_t(N_SYM); i++, at = s.find(',', at + 1)) p[i] = uint32_t(std::strtoull(s.c_str() + at + 1, nullptr, 10));
    return p;
}

struct Cfg {
    PerStock base_px = 1500000, buy_px = 1502500;
    uint32_t qty = 100, tick = 100;
    bool en = true;
    // microprice signal and pre-trade risk limits, see model/itch50.py
    bool sig_en = false, kill = false;
    bool x_guard = false;  // no order for a stock whose own book is locked or crossed
    uint32_t sig_edge = 8, max_qty = 0xFFFFFFFF, max_exp = 0xFFFFFFFF;
    PerStock col_lo = 0, col_hi = 0xFFFFFFFF;
    uint32_t tif = 0, min_qty = 0;
    uint8_t ouch[15] = {};  // token prefix 6, firm 4, display, capacity, intermarket sweep, cross type, customer type
    uint16_t md_dport = 26400, sport = 40000, o_dport = 9000;
    uint64_t dst_mac = 0x020000000002ULL, src_mac = 0x020000000001ULL;
    uint32_t src_ip = 0x0A000001, dst_ip = 0x0A000002;
    uint8_t session[10] = {};
    uint64_t watch[N_SYM] = {};
    uint32_t trading = (1u << N_SYM) - 1;  // bit i: stock i trades from the start; 0: not before the feed says so

    uint16_t ip_csum() const {
        uint32_t w[] = {0x4500, ORDER_FRAME_LEN - 14, 0x0000, 0x4000, 0x4011, 0x0000,
                        src_ip >> 16, src_ip & 0xFFFF, dst_ip >> 16, dst_ip & 0xFFFF};
        uint32_t s = 0;
        for (uint32_t x : w) s += x;
        while (s >> 16) s = (s & 0xFFFF) + (s >> 16);
        return static_cast<uint16_t>(~s & 0xFFFF);
    }
};

inline uint16_t be16(const uint8_t* p) { return static_cast<uint16_t>((p[0] << 8) | p[1]); }
inline uint32_t be32(const uint8_t* p) {
    return (uint32_t(p[0]) << 24) | (uint32_t(p[1]) << 16) | (uint32_t(p[2]) << 8) | p[3];
}
inline uint64_t be64(const uint8_t* p) { return (uint64_t(be32(p)) << 32) | be32(p + 4); }
inline void put16(uint8_t* p, uint16_t v) { p[0] = v >> 8; p[1] = v & 0xFF; }
inline void put32(uint8_t* p, uint32_t v) { put16(p, v >> 16); put16(p + 2, v & 0xFFFF); }

struct Slot {
    uint64_t ref;
    uint32_t rem;
    uint8_t valid, sym, side, lvl;
};

struct Counters {
    uint32_t frm_good = 0, frm_bad = 0, msgs = 0, ignored = 0, gaps = 0, dups = 0, heartbeats = 0,
             eos = 0, trunc = 0, drops = 0, orders = 0, rejects = 0, far = 0;
};

template <class Sink>
class Pipeline {
public:
    explicit Pipeline(const Cfg& c) : c_(c) {
        std::memset(tbl_, 0, sizeof tbl_);
        std::memset(lvl_, 0, sizeof lvl_);
        std::memset(mask_, 0, sizeof mask_);
        std::memset(fired_, 0, sizeof fired_);
        for (int i = 0; i < N_SYM; i++) trading_[i] = c_.trading >> i & 1;
        std::memset(exposure_, 0, sizeof exposure_);
        uint8_t* f = tmpl_;
        std::memset(f, 0, ORDER_FRAME_LEN);
        for (int i = 0; i < 6; i++) f[i] = (c_.dst_mac >> (8 * (5 - i))) & 0xFF;
        for (int i = 0; i < 6; i++) f[6 + i] = (c_.src_mac >> (8 * (5 - i))) & 0xFF;
        put16(f + 12, 0x0800);
        f[14] = 0x45; f[15] = 0; put16(f + 16, ORDER_FRAME_LEN - 14); put16(f + 18, 0); put16(f + 20, 0x4000);
        f[22] = 64; f[23] = 17; put16(f + 24, c_.ip_csum());
        put32(f + 26, c_.src_ip); put32(f + 30, c_.dst_ip);
        put16(f + 34, c_.sport); put16(f + 36, c_.o_dport); put16(f + 38, ORDER_FRAME_LEN - 34); put16(f + 40, 0);
        uint8_t* o = f + 42;  // OUCH 4.2 Enter Order; token digits, shares, stock and price are filled in per order
        o[0] = 'O'; std::memcpy(o + 1, c_.ouch, 6); o[15] = 'B';
        put32(o + 32, c_.tif); std::memcpy(o + 36, c_.ouch + 6, 7);  // firm, display, capacity, intermarket sweep
        put32(o + 43, c_.min_qty); o[47] = c_.ouch[13]; o[48] = c_.ouch[14];
    }

    // `n` is the true frame length (no padding assumed).
    void frame(const uint8_t* f, size_t n, Sink& s) {
        if (n < BLOCKS_OFF) { k.frm_bad++; return; }
        const bool ok = f[12] == 0x08 && f[13] == 0x00 && f[14] == 0x45 && f[23] == 17 &&
                        be16(f + 36) == c_.md_dport && std::memcmp(f + 42, c_.session, 10) == 0;
        if (!ok) { k.frm_bad++; return; }
        k.frm_good++;
        const uint64_t seq = be64(f + 52);
        const uint16_t count = be16(f + 60);
        const bool no_msgs = count == EOS_COUNT || count == 0;
        if (seq >= expected_) {  // expected_ never goes back; seq behind it: duplicates, see below
            if (seq - expected_ >= FAR) {
                // Believing one wrong number would turn everything that follows into duplicates, so the packet before has to have shown a number close to it.
                const uint32_t whole = no_msgs ? 0 : complete_blocks(f, n, count);
                if (!whole || !cand_vld_ || seq < cand_ || seq - cand_ >= FAR) {
                    k.far++;
                    k.trunc += !no_msgs && whole < count;
                    cand_ = seq + whole;
                    cand_vld_ = true;
                    return;
                }
            }
            cand_vld_ = false;
            if (seq != expected_) { k.gaps++; expected_ = seq; }
        }
        if (no_msgs) { (count == EOS_COUNT ? k.eos : k.heartbeats)++; return; }
        size_t pos = BLOCKS_OFF;
        for (uint32_t i = 0; i < count; i++) {
            if (pos + 2 > n) { k.trunc++; return; }
            const size_t ln = be16(f + pos);
            if (ln < MIN_BLOCK || pos + 2 + ln > n) { k.trunc++; return; }
            const uint8_t* m = f + pos + 2;
            pos += 2 + ln;
            if (seq + i < expected_) { k.dups++; continue; }
            expected_ = seq + i + 1;
            k.msgs++;
            message(m, ln, s);
        }
    }

    Counters k;

private:
    static uint32_t complete_blocks(const uint8_t* f, size_t n, uint32_t count) {
        size_t pos = BLOCKS_OFF;
        for (uint32_t i = 0; i < count; i++) {
            const size_t ln = pos + 2 > n ? 0 : be16(f + pos);
            if (ln < MIN_BLOCK || pos + 2 + ln > n) return i;
            pos += 2 + ln;
        }
        return count;
    }

    void drop(uint8_t r, Sink& s) { k.drops++; s.on_drop(r); }

    // level of a price in the window of this stock, or -1
    int level_of(uint32_t px, unsigned sym) const {
        if (px < c_.base_px[sym]) return -1;
        const uint32_t d = px - c_.base_px[sym];
        if (d % TICK) return -1;
        const uint32_t lv = d / TICK;
        return lv < uint32_t(N_LVL) ? int(lv) : -1;
    }

    void set_mask(unsigned sym, unsigned sd, unsigned lv) {
        const uint64_t bit = 1ULL << lv;
        mask_[sym][sd] = lvl_[sym][sd][lv] ? (mask_[sym][sd] | bit) : (mask_[sym][sd] & ~bit);
    }

    Slot* find(uint64_t ref) {
        for (Slot& o : tbl_[ref % N_SET]) if (o.valid && o.ref == ref) return &o;
        return nullptr;
    }
    // where a new order goes once `gone` has left, or why it cannot be stored
    uint8_t place(uint64_t ref, const Slot* gone, Slot*& to) {
        to = nullptr;
        for (Slot& o : tbl_[ref % N_SET]) {
            if (!o.valid || &o == gone) to = &o;
            else if (((o.ref ^ ref) & KEY) == 0) return o.ref == ref ? R_DUP_REF : R_COLLISION;
        }
        return to ? 0 : R_COLLISION;
    }

    void trading_action(const uint8_t* m) {
        const uint64_t stock = be64(m + 11);
        for (int i = 0; i < N_SYM; i++) if (c_.watch[i] == stock) trading_[i] = m[19] == 'T';  // halted, paused, quotation only: no orders
    }

    void message(const uint8_t* m, size_t ln, Sink& s) {
        const uint8_t t = m[0];
        size_t want;
        switch (t) {
            case 'A': want = 36; break;
            case 'F': want = 40; break;
            case 'E': want = 31; break;
            case 'C': want = 36; break;
            case 'X': want = 23; break;
            case 'D': want = 19; break;
            case 'U': want = 35; break;
            case 'H': if (ln == 25) trading_action(m); [[fallthrough]];
            default: k.ignored++; return;
        }
        if (ln != want) return drop(R_BAD_LEN, s);

        if (t == 'A' || t == 'F') {
            const uint64_t ref = be64(m + 11);
            const uint8_t side = m[19];
            const uint32_t shs = be32(m + 20), px = be32(m + 32);
            const uint64_t stock = be64(m + 24);
            if (side != SIDE_B && side != SIDE_S) return drop(R_BAD_SIDE, s);
            int sym = -1;
            for (int i = 0; i < N_SYM; i++) if (c_.watch[i] == stock) { sym = i; break; }
            if (sym < 0) return drop(R_NOT_WATCHED, s);
            const int lv = level_of(px, unsigned(sym));
            if (lv < 0) return drop(R_BAD_PRICE, s);
            if (shs == 0) return drop(R_BAD_QTY, s);
            Slot* sl;
            if (const uint8_t why = place(ref, nullptr, sl)) return drop(why, s);
            const uint8_t sd = side == SIDE_S ? 1 : 0;
            *sl = Slot{ref, shs, 1, uint8_t(sym), sd, uint8_t(lv)};
            lvl_[sym][sd][lv] += shs;
            set_mask(sym, sd, lv);
            return post_update(uint8_t(sym), s);
        }
        if (t == 'E' || t == 'C' || t == 'X') {
            const uint32_t shs = be32(m + 19);
            if (shs == 0) return drop(R_BAD_QTY, s);
            return reduce(be64(m + 11), shs, false, s);
        }
        if (t == 'D') return reduce(be64(m + 11), 0, true, s);

        // 'U' replace: the exchange has cancelled the old order in any case, so it goes even if the new one cannot be stored
        const uint64_t oldr = be64(m + 11), newr = be64(m + 19);
        const uint32_t shs = be32(m + 27), px = be32(m + 31);
        Slot* const o = find(oldr);
        if (!o) return drop(R_UNK_REF, s);  // before the price is looked at: only the old order tells the stock, and with it the window
        const int lv = level_of(px, o->sym);
        Slot* to = nullptr;
        const uint8_t why = lv < 0 ? uint8_t(R_BAD_PRICE) : shs == 0 ? uint8_t(R_BAD_QTY) : place(newr, o, to);
        if (why) drop(why, s);
        const uint8_t sym = o->sym, sd = o->side, olv = o->lvl;
        lvl_[sym][sd][olv] -= o->rem;
        set_mask(sym, sd, olv);
        o->valid = 0;
        if (!why) {
            *to = Slot{newr, shs, 1, sym, sd, uint8_t(lv)};
            lvl_[sym][sd][lv] += shs;
            set_mask(sym, sd, lv);
        }
        post_update(sym, s);
    }

    void reduce(uint64_t ref, uint32_t shs, bool all, Sink& s) {
        Slot* const found = find(ref);
        if (!found) return drop(R_UNK_REF, s);
        Slot& o = *found;
        const uint32_t delta = (all || shs >= o.rem) ? o.rem : shs;
        lvl_[o.sym][o.side][o.lvl] -= delta;
        set_mask(o.sym, o.side, o.lvl);
        o.rem -= delta;
        if (o.rem == 0) o.valid = 0;
        post_update(o.sym, s);
    }

    // ask - microprice <= sig_edge/16 tick, cross-multiplied (exact)
    bool signal(uint8_t sym, uint64_t bm, uint64_t am) const {
        const int bl = 63 - __builtin_clzll(bm), al = __builtin_ctzll(am), sp = al - bl;
        const uint64_t b = lvl_[sym][0][bl], a = lvl_[sym][1][al];
        if (sp < 1 || sp > SIG_MAX_SPREAD || ((a + b) >> SIG_QW) || c_.sig_edge == 0) return false;
        return 16 * uint64_t(sp) * a <= uint64_t(c_.sig_edge) * (a + b);
    }

    uint8_t risk(uint8_t sym, uint32_t px) const {
        return uint8_t((c_.qty == 0 || c_.qty > std::min(c_.max_qty, OUCH_MAX_QTY) ? 1 : 0) | (px < c_.col_lo[sym] || px > std::min(c_.col_hi[sym], OUCH_MAX_PX) ? 2 : 0) |
                       (uint64_t(exposure_[sym]) + c_.qty > c_.max_exp ? 4 : 0) | (c_.kill ? 8 : 0));
    }

    void post_update(uint8_t sym, Sink& s) {
        const uint64_t bm = mask_[sym][0], am = mask_[sym][1];
        const bool bv = bm != 0, av = am != 0;
        const uint32_t bp = bv ? c_.base_px[sym] + (63 - __builtin_clzll(bm)) * TICK : 0;
        const uint32_t ap = av ? c_.base_px[sym] + __builtin_ctzll(am) * TICK : 0;
        s.on_tob(sym, bv, bp, av, ap);
        const bool cond = c_.en && trading_[sym] && av && ap <= c_.buy_px[sym] && !(c_.x_guard && bv && bp >= ap) && (!c_.sig_en || (bv && signal(sym, bm, am)));
        if (cond && !fired_[sym]) {
            fired_[sym] = true;  // a refused order uses up the trigger as well
            if (const uint8_t why = risk(sym, ap)) { k.rejects++; s.on_reject(sym, why); return; }
            exposure_[sym] += c_.qty;
            uint8_t out[ORDER_FRAME_LEN];
            std::memcpy(out, tmpl_, ORDER_FRAME_LEN);
            for (int i = 0; i < 8; i++) out[49 + i] = "0123456789ABCDEF"[(cid_ >> (28 - 4 * i)) & 15];
            cid_++;
            put32(out + 58, c_.qty);
            put32(out + 62, uint32_t(c_.watch[sym] >> 32)); put32(out + 66, uint32_t(c_.watch[sym]));
            put32(out + 70, ap);
            k.orders++;
            s.on_order(out);
        } else if (!cond) {
            fired_[sym] = false;
        }
    }

    Cfg c_;
    Slot tbl_[N_SET][N_WAY];
    uint64_t lvl_[N_SYM][2][N_LVL];  // 64-bit: a level total never wraps
    uint32_t exposure_[N_SYM];
    uint64_t mask_[N_SYM][2];
    bool fired_[N_SYM], trading_[N_SYM];
    uint32_t cid_ = 1;
    uint64_t expected_ = 1, cand_ = 0;  // next message that has not been used; the same for a feed far ahead that only one packet has shown
    bool cand_vld_ = false;
    uint8_t tmpl_[ORDER_FRAME_LEN];
};

// ---------------------------------------------------------------- sinks
struct CheckSink {
    std::vector<std::string> tob, drop, ord, rej;
    void on_reject(unsigned sym, unsigned why) { rej.emplace_back("REJ " + std::to_string(sym) + " " + std::to_string(why)); }
    void on_tob(unsigned sym, bool bv, uint32_t bp, bool av, uint32_t ap) {
        char b[96];
        std::snprintf(b, sizeof b, "TOB %u %d %u %d %u", sym, bv, bp, av, ap);
        tob.emplace_back(b);
    }
    void on_drop(unsigned r) { drop.emplace_back("DROP " + std::to_string(r)); }
    void on_order(const uint8_t* f) {
        static const char* hx = "0123456789abcdef";
        std::string s = "ORD ";
        for (size_t i = 0; i < ORDER_FRAME_LEN; i++) { s += hx[f[i] >> 4]; s += hx[f[i] & 15]; }
        ord.push_back(std::move(s));
    }
};

struct BenchSink {
    uint64_t sum = 0;
    inline void on_tob(unsigned sym, bool bv, uint32_t bp, bool av, uint32_t ap) { sum += sym + bv + bp + av + ap; }
    inline void on_drop(unsigned r) { sum += r; }
    inline void on_reject(unsigned sym, unsigned why) { sum += sym + why; }
    inline void on_order(const uint8_t* f) {
        uint64_t x; std::memcpy(&x, f + 49, 8); sum ^= x;
        std::memcpy(&x, f + 66, 8); sum ^= x;
    }
};

// ---------------------------------------------------------------- vectors
struct Vectors {
    Cfg cfg;
    std::vector<uint8_t> arena;
    std::vector<std::pair<size_t, size_t>> fr;  // (offset, true length)
    std::vector<std::string> tob, drop, ord, rej;
    Counters want;
    size_t n_open = 0;  // replay folders: frames that only load the opening book
};

int hexval(char c) { return c <= '9' ? c - '0' : (c | 32) - 'a' + 10; }

bool load(const std::string& dir, Vectors& v) {
    std::ifstream fb(dir + "/frames.bin", std::ios::binary);
    if (!fb) { std::fprintf(stderr, "cannot open %s/frames.bin\n", dir.c_str()); return false; }
    uint32_t len;
    std::vector<uint8_t> tmp;
    while (fb.read(reinterpret_cast<char*>(&len), 4)) {
        tmp.resize(len);
        fb.read(reinterpret_cast<char*>(tmp.data()), len);
        v.fr.emplace_back(v.arena.size(), len);
        v.arena.insert(v.arena.end(), tmp.begin(), tmp.end());
    }
    // slack so a speculative read just past a frame can never leave the buffer
    v.arena.insert(v.arena.end(), 64, 0);
    std::ifstream fe(dir + "/expected.txt");
    if (!fe) { std::fprintf(stderr, "cannot open %s/expected.txt\n", dir.c_str()); return false; }
    std::string line;
    while (std::getline(fe, line)) {
        std::istringstream is(line);
        std::string tag;
        is >> tag;
        if (tag == "CFG") {
            std::string k, val;
            is >> k >> val;
            auto num = [&] { return std::strtoull(val.c_str(), nullptr, 10); };
            if (k == "base_px") v.cfg.base_px = per_stock(val);
            else if (k == "buy_px") v.cfg.buy_px = per_stock(val);
            else if (k == "x_guard") v.cfg.x_guard = num();
            else if (k == "qty") v.cfg.qty = num();
            else if (k == "tick") v.cfg.tick = num();
            else if (k == "en") v.cfg.en = num();
            else if (k == "sig_en") v.cfg.sig_en = num();
            else if (k == "sig_edge") v.cfg.sig_edge = num();
            else if (k == "max_qty") v.cfg.max_qty = num();
            else if (k == "max_exp") v.cfg.max_exp = num();
            else if (k == "col_lo") v.cfg.col_lo = per_stock(val);
            else if (k == "col_hi") v.cfg.col_hi = per_stock(val);
            else if (k == "kill") v.cfg.kill = num();
            else if (k == "md_dport") v.cfg.md_dport = num();
            else if (k == "dst_mac") v.cfg.dst_mac = num();
            else if (k == "src_mac") v.cfg.src_mac = num();
            else if (k == "src_ip") v.cfg.src_ip = num();
            else if (k == "dst_ip") v.cfg.dst_ip = num();
            else if (k == "sport") v.cfg.sport = num();
            else if (k == "o_dport") v.cfg.o_dport = num();
            else if (k == "tif") v.cfg.tif = num();
            else if (k == "min_qty") v.cfg.min_qty = num();
            else if (k == "trading") v.cfg.trading = num();
            else if (k == "ouch") {
                for (int i = 0; i < 15; i++) v.cfg.ouch[i] = hexval(val[2 * i]) * 16 + hexval(val[2 * i + 1]);
            } else if (k == "session") {
                for (int i = 0; i < 10; i++) v.cfg.session[i] = hexval(val[2 * i]) * 16 + hexval(val[2 * i + 1]);
            } else if (k.rfind("watch", 0) == 0) {
                uint64_t w = 0;
                for (int i = 0; i < 8; i++) w = (w << 8) | uint64_t(hexval(val[2 * i]) * 16 + hexval(val[2 * i + 1]));
                v.cfg.watch[std::atoi(k.c_str() + 5)] = w;
            }
        } else if (tag == "TOB") v.tob.push_back(line);
        else if (tag == "DROP") v.drop.push_back(line);
        else if (tag == "ORD") v.ord.push_back(line);
        else if (tag == "REJ") v.rej.push_back(line);
        else if (tag == "OPEN") is >> v.n_open;
        else if (tag == "COUNTS") {
            Counters& w = v.want;
            is >> w.frm_good >> w.frm_bad >> w.msgs >> w.ignored >> w.gaps >> w.dups >> w.heartbeats >>
                w.eos >> w.trunc >> w.drops >> w.orders >> w.far;  // folders from before 2026-12-25 have no far: 0
        }
    }
    if (v.cfg.tick != TICK) { std::fprintf(stderr, "tick %u unsupported (built for %u)\n", v.cfg.tick, TICK); return false; }
    return true;
}

int check(const Vectors& v) {
    Pipeline<CheckSink> p(v.cfg);
    CheckSink s;
    for (auto [off, len] : v.fr) p.frame(v.arena.data() + off, len, s);
    int bad = 0;
    auto cmp = [&](const char* name, const std::vector<std::string>& got, const std::vector<std::string>& exp) {
        if (got.size() != exp.size()) {
            std::printf("FAIL %s: count cpu=%zu model=%zu\n", name, got.size(), exp.size());
            bad++;
            return;
        }
        for (size_t i = 0; i < got.size(); i++)
            if (got[i] != exp[i]) {
                std::printf("FAIL %s #%zu:\n  cpu   =%s\n  model =%s\n", name, i, got[i].c_str(), exp[i].c_str());
                bad++;
                return;
            }
        std::printf("ok   %-5s %zu events identical\n", name, got.size());
    };
    cmp("TOB", s.tob, v.tob);
    cmp("DROP", s.drop, v.drop);
    cmp("ORD", s.ord, v.ord);
    cmp("REJ", s.rej, v.rej);
    const Counters &a = p.k, &w = v.want;
    if (a.frm_good != w.frm_good || a.frm_bad != w.frm_bad || a.msgs != w.msgs || a.ignored != w.ignored ||
        a.gaps != w.gaps || a.dups != w.dups || a.heartbeats != w.heartbeats || a.eos != w.eos ||
        a.trunc != w.trunc || a.drops != w.drops || a.orders != w.orders || a.far != w.far) {
        std::printf("FAIL counters\n  cpu   = %u %u %u %u %u %u %u %u %u %u %u %u\n  model = %u %u %u %u %u %u %u %u %u %u %u %u\n",
                    a.frm_good, a.frm_bad, a.msgs, a.ignored, a.gaps, a.dups, a.heartbeats, a.eos, a.trunc,
                    a.drops, a.orders, a.far, w.frm_good, w.frm_bad, w.msgs, w.ignored, w.gaps, w.dups, w.heartbeats,
                    w.eos, w.trunc, w.drops, w.orders, w.far);
        bad++;
    } else {
        std::printf("ok   counters identical (msgs=%u ignored=%u gaps=%u dups=%u far=%u)\n", a.msgs, a.ignored, a.gaps, a.dups, a.far);
    }
    std::printf(bad ? "CHECK FAILED\n" : "CHECK PASSED: C++ output is bit-exact with the golden model\n");
    return bad ? 1 : 0;
}

// ---------------------------------------------------------------- benchmark
inline uint64_t now_ticks() {
#ifdef HAVE_TSC
    unsigned aux;
    return __rdtscp(&aux);
#else
    return std::chrono::steady_clock::now().time_since_epoch().count();
#endif
}

double ticks_per_ns() {
#ifdef HAVE_TSC
    using clk = std::chrono::steady_clock;
    auto t0 = clk::now(); uint64_t c0 = now_ticks();
    while (clk::now() - t0 < std::chrono::milliseconds(300)) {}
    auto t1 = clk::now(); uint64_t c1 = now_ticks();
    return double(c1 - c0) / std::chrono::duration<double, std::nano>(t1 - t0).count();
#else
    return 1.0;
#endif
}

double pct(std::vector<double>& v, double p) {
    if (v.empty()) return 0;
    return v[std::min(v.size() - 1, size_t(p / 100.0 * v.size()))];
}

int bench(const Vectors& v, int pin, int passes) {
#if defined(__linux__)
    if (pin >= 0) {
        cpu_set_t set; CPU_ZERO(&set); CPU_SET(pin, &set);
        if (sched_setaffinity(0, sizeof set, &set) != 0) std::perror("sched_setaffinity");
    }
#endif
    const double tpn = ticks_per_ns();
    uint64_t ovh = ~0ULL;
    for (int i = 0; i < 100000; i++) { uint64_t a = now_ticks(), b = now_ticks(); ovh = std::min(ovh, b - a); }

    BenchSink sink;
    auto run_pass = [&] {
        Pipeline<BenchSink> p(v.cfg);
        for (auto [off, len] : v.fr) p.frame(v.arena.data() + off, len, sink);
        return p.k.msgs;
    };
    uint32_t msgs_per_pass = 0;
    for (int i = 0; i < 3; i++) msgs_per_pass = run_pass();

    auto t0 = std::chrono::steady_clock::now();
    for (int i = 0; i < passes; i++) run_pass();
    auto t1 = std::chrono::steady_clock::now();
    const double secs = std::chrono::duration<double>(t1 - t0).count();

    std::vector<double> lat_all, lat_ord;
    for (int i = 0; i < passes; i++) {
        Pipeline<BenchSink> p(v.cfg);
        for (auto [off, len] : v.fr) {
            const uint32_t before = p.k.orders;
            uint64_t a = now_ticks();
            p.frame(v.arena.data() + off, len, sink);
            uint64_t b = now_ticks();
            const double ns = double(b - a - std::min(b - a, ovh)) / tpn;
            lat_all.push_back(ns);
            if (p.k.orders != before) lat_ord.push_back(ns);
        }
    }
    std::sort(lat_all.begin(), lat_all.end());
    std::sort(lat_ord.begin(), lat_ord.end());

    std::printf("frames/pass=%zu  messages/pass=%u  passes=%d  (sink=%llu)\n", v.fr.size(), msgs_per_pass, passes,
                (unsigned long long)sink.sum);
    std::printf("timer: %s, %.3f ticks/ns, overhead %.1f ns (subtracted)\n",
#ifdef HAVE_TSC
                "rdtscp",
#else
                "steady_clock",
#endif
                tpn, ovh / tpn);
    std::printf("throughput: %.2f M msgs/s, %.2f M frames/s  (%.1f ns/msg amortised)\n",
                double(msgs_per_pass) * passes / secs / 1e6, double(v.fr.size()) * passes / secs / 1e6,
                secs * 1e9 / (double(msgs_per_pass) * passes));
    auto row = [&](const char* name, std::vector<double>& x) {
        std::printf("%-26s n=%-8zu p50=%7.1f  p90=%7.1f  p99=%7.1f  p99.9=%7.1f  max=%8.1f ns\n", name, x.size(),
                    pct(x, 50), pct(x, 90), pct(x, 99), pct(x, 99.9), x.empty() ? 0.0 : x.back());
    };
    row("frame -> done (all)", lat_all);
    row("frame -> order built", lat_ord);
    std::printf("\nScope: frame already in cache-warm memory; order built in memory. No NIC, kernel, PCIe or\n"
                "TX path. Multi-message frames: the last column includes every message ahead of the trigger.\n");
    return 0;
}

// ---------------------------------------------------------------- replay
// Same clock zero as the RTL replay (tb_itch/replay/replay.cpp): the cycle that carries the last byte of the message on the
// 10 Gb/s wire.  The program can only start when the whole frame is there and the previous one is done, so
//   latency = wait for the end of the frame + wait for earlier frames + measured processing time up to the event.
// Processing is measured here, frame by frame, out of a buffer that is already in the L1 cache; the arrival times come from the
// folder.  NIC, PCIe, kernel and the way back out cost nothing, which favours the CPU.
struct StampSink : BenchSink {
    std::vector<uint64_t> *tob = nullptr, *ord = nullptr;  // only the one that is measured is set
    inline void on_tob(unsigned sym, bool bv, uint32_t bp, bool av, uint32_t ap) {
        BenchSink::on_tob(sym, bv, bp, av, ap);
        if (tob) tob->push_back(now_ticks());
    }
    inline void on_order(const uint8_t* f) {
        BenchSink::on_order(f);
        if (ord) ord->push_back(now_ticks());
    }
};

struct Pos { uint32_t frame, byte; };

template <class T> std::vector<T> slurp(const std::string& p) {
    std::ifstream f(p, std::ios::binary | std::ios::ate);
    if (!f) { std::fprintf(stderr, "cannot open %s\n", p.c_str()); std::exit(2); }
    std::vector<T> v(size_t(f.tellg()) / sizeof(T));
    f.seekg(0);
    f.read(reinterpret_cast<char*>(v.data()), std::streamsize(v.size() * sizeof(T)));
    return v;
}

void dump(const std::string& p, const std::vector<double>& v) {
    const std::vector<float> f(v.begin(), v.end());
    std::ofstream(p, std::ios::binary).write(reinterpret_cast<const char*>(f.data()), std::streamsize(f.size() * sizeof(float)));
}

std::string stats(std::vector<double>& v) {
    if (v.empty()) return "none";
    std::sort(v.begin(), v.end());
    auto p = [&](double q) { return v[size_t(std::max(1.0, std::ceil(double(v.size()) * q / 100 - 1e-9))) - 1]; };  // nearest rank
    char b[256];
    std::snprintf(b, sizeof b, "n=%zu min=%.1f p50=%.1f p99=%.1f p99.9=%.1f max=%.1f ns", v.size(), v[0], p(50), p(99), p(99.9), v.back());
    return b;
}

int replay(const Vectors& v, const std::string& dir, int pin, int passes) {
#if defined(__linux__)
    if (pin >= 0) {
        cpu_set_t set; CPU_ZERO(&set); CPU_SET(pin, &set);
        if (sched_setaffinity(0, sizeof set, &set) != 0) std::perror("sched_setaffinity");
    }
#endif
    if (check(v)) return 1;
    const auto starts = slurp<uint64_t>(dir + "/starts.bin");
    const auto tobpos = slurp<Pos>(dir + "/tobpos.bin"), ordpos = slurp<Pos>(dir + "/ordpos.bin");
    if (starts.size() != v.fr.size() || tobpos.size() != v.tob.size() || ordpos.size() != v.ord.size()) {
        std::fprintf(stderr, "%s: files do not belong together\n", dir.c_str());
        return 2;
    }
    constexpr double NS = 6.4;
    const double tpn = ticks_per_ns();
    // Cost of one time stamp.  Measured again before every pass, smallest value kept: a value from before the core has reached its
    // clock would be too large, and too much would be subtracted.
    uint64_t ovh = ~0ULL;
    auto calibrate = [&] { for (int i = 0; i < 20000; i++) { uint64_t a = now_ticks(), b = now_ticks(); ovh = std::min(ovh, b - a); } };
    // events of one kind: their latency on the replay's time axis, and the processing time alone
    auto run = [&](bool orders, std::vector<double>& lat, std::vector<double>& service) {
        const std::vector<Pos>& pos = orders ? ordpos : tobpos;
        std::vector<uint64_t> at;
        at.reserve(pos.size() + 1);
        alignas(64) static uint8_t buf[65536 + 64];
        for (int pass = -1; pass < passes; pass++) {  // pass -1 warms up
            calibrate();
            Pipeline<StampSink> p(v.cfg);
            StampSink s;
            (orders ? s.ord : s.tob) = &at;
            at.clear();
            double free_at = 0;
            for (size_t i = 0; i < v.fr.size(); i++) {
                const auto [off, len] = v.fr[i];
                std::memcpy(buf, v.arena.data() + off, len);
                const size_t first = at.size();
                const uint64_t a = now_ticks();
                p.frame(buf, len, s);
                const uint64_t b = now_ticks();
                auto ns = [&](uint64_t t, size_t stamps) { const uint64_t o = ovh * (stamps + 1); return t - a > o ? double(t - a - o) / tpn : 0.0; };
                const double begin = std::max(NS * double(starts[i] + (len + 7) / 8), free_at);
                free_at = begin + ns(b, at.size() - first);
                if (pass < 0 || i < v.n_open) continue;
                for (size_t k = first; k < at.size(); k++) {
                    const double x = ns(at[k], k - first);
                    service.push_back(x);
                    lat.push_back(begin + x - NS * double(starts[i] + pos[k].byte / 8 + 1));
                }
            }
        }
    };
    std::vector<double> lo, so, lt, st;
    run(true, lo, so);
    run(false, lt, st);
    dump(dir + "/cpu_order.f32", lo);
    dump(dir + "/cpu_update.f32", lt);
    dump(dir + "/cpu_order_service.f32", so);
    std::printf("passes=%d, timer overhead %.1f ns (subtracted)\n order   %s\n update  %s\n order, frame in memory, no queue: %s\n", passes, double(ovh) / tpn,
                stats(lo).c_str(), stats(lt).c_str(), stats(so).c_str());
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    std::string mode, dir;
    int pin = -1, passes = 50;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--check" || a == "--bench" || a == "--replay") mode = a;
        else if (a == "--pin" && i + 1 < argc) pin = std::atoi(argv[++i]);
        else if (a == "--passes" && i + 1 < argc) passes = std::atoi(argv[++i]);
        else dir = a;
    }
    if (mode.empty() || dir.empty()) {
        std::fprintf(stderr, "usage: %s --check|--bench|--replay <vectors-dir> [--pin CPU] [--passes N]\n", argv[0]);
        return 2;
    }
    Vectors v;
    if (!load(dir, v)) return 2;
    return mode == "--check" ? check(v) : mode == "--replay" ? replay(v, dir, pin, passes) : bench(v, pin, passes);
}
