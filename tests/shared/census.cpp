// Which assumptions that the RTL, the C++ port and the Python model share hold on a real Nasdaq file?  See docs/research/SHARED.md.
//
//   gzip -dc FILE | census [FOLDER STOCK ...]     FILE: Nasdaq TotalView-ITCH 5.0, [u16 big-endian length][message] ...
//                                                 FOLDER: gets all messages of each STOCK, in the same format, for halts.py
//
// The book here is written from the specification and knows no window, no table size and no watch list: every order of every stock.  No message
// needs another stock's, so each thread takes the stocks of its own and unpacking sets the pace.
#include <algorithm>
#include <array>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace {
using u8 = uint8_t; using u16 = uint16_t; using u32 = uint32_t; using u64 = uint64_t;
u64 be(const u8* p, int n) { u64 v = 0; for (int i = 0; i < n; i++) v = v << 8 | p[i]; return v; }
constexpr u64 OPEN = 34'200'000'000'000;                                     // 9:30:00 in ns since midnight
constexpr int THREADS = 8;

[[noreturn]] void die(const char* why) { std::fprintf(stderr, "census: %s\n", why); std::exit(3); }

struct Order { u64 ref; u32 px, shs; u16 loc; bool sell, used; };
class Orders {                                                              // open addressing; a removal moves the following ones back
public:
    Order* find(u64 r) { for (u32 i = home(r);; i = (i + 1) & MASK) { if (!t_[i].used) return nullptr; if (t_[i].ref == r) return &t_[i]; } }
    void add(const Order& o) {
        u32 i = home(o.ref);
        while (t_[i].used) i = (i + 1) & MASK;
        t_[i] = o;
        if (++live_ > MASK / 4 * 3) die("order table full");
    }
    void remove(const Order* o) {
        u32 i = u32(o - t_.data()), j = i;
        for (;;) {
            j = (j + 1) & MASK;
            if (!t_[j].used) break;
            if (((j - home(t_[j].ref)) & MASK) >= ((j - i) & MASK)) { t_[i] = t_[j]; i = j; }
        }
        t_[i].used = false;
        live_--;
    }
private:
    static constexpr u32 BITS = 22, MASK = (1u << BITS) - 1;
    static u32 home(u64 r) { return u32((r * 0x9E3779B97F4A7C15ull) >> (64 - BITS)); }
    std::vector<Order> t_ = std::vector<Order>(1u << BITS);
    u64 live_ = 0;
};

struct Level { u64 q = 0; u32 n = 0; };
struct Halt { u64 from, to, changes, sells; u32 ask; char state; std::string why; };
struct Stock {
    std::map<u32, Level> side[2];                                           // bid, ask
    u64 live = 0;
    std::string name;
    char state = 0;                                                         // of the last Trading Action, 0: none yet
    bool test = false;
    std::vector<Halt> halts;                                                // that began after 9:30
    std::FILE* copy = nullptr;
};

enum { TOTAL, TS_BACK, SIDE, ZERO, ABOVE, UNKNOWN, LOCATE, NAME, AGAIN, LOWER, NEW, OFF_TICK, OFF_TICK_1, CHANGES, PRE_OPEN, UNTOLD, BOTH, CROSSED, CROSSED_HALT, WIDE, BIG,
       SUMS, MAX_PX = SUMS, MAX_SHS, MAX_Q, MAX_N, MAX_LIVE, MAX_TWO, KEYS };  // from MAX_PX on: a maximum, not a sum

struct Types { u64 n = 0; size_t lo = 1 << 20, hi = 0; };

struct Worker {
    int me;
    std::string folder;
    std::vector<std::string> wanted;
    std::array<u64, KEYS> k{};
    std::array<Types, 256> types{};
    std::vector<Stock> stocks = std::vector<Stock>(65536);
    Orders orders;
    u64 last = 0, ref_max = 0;
    std::vector<u64> seen;                                                  // one bit for each reference ever used

    void most(int key, u64 v) { k[size_t(key)] = std::max(k[size_t(key)], v); }

    void all_stocks(const u8* m, char t) {                                  // what needs every message; one thread does it
        const u64 ns = be(m + 5, 6);
        k[TS_BACK] += ns < last;
        last = ns;
        if (t != 'A' && t != 'F' && t != 'U') return;
        const u64 r = be(m + (t == 'U' ? 19 : 11), 8);
        if (r >> 32) die("reference above 2^32: the bit map would get too large");
        if (r / 64 >= seen.size()) seen.resize(r / 64 * 2 + 1);
        k[AGAIN] += seen[r / 64] >> (r % 64) & 1;
        seen[r / 64] |= u64(1) << (r % 64);
        k[LOWER] += r < ref_max;
        ref_max = std::max(ref_max, r);
    }
    void move(Stock& s, bool sell, u32 px, u64 d, int orders_more) {        // d: modulo 2^64, so it can also take away
        const auto l = s.side[sell].try_emplace(px).first;
        l->second.q += d;
        l->second.n += u32(orders_more);
        s.live += u64(int64_t(orders_more));
        most(MAX_Q, l->second.q);
        most(MAX_N, l->second.n);
        most(MAX_LIVE, s.live);
        if (!l->second.n) s.side[sell].erase(l);
    }
    void add(u64 ref, u32 px, u32 shs, u16 loc, bool sell) {
        k[NEW]++;
        k[ZERO] += !shs;
        k[OFF_TICK] += px % 100 != 0;
        k[OFF_TICK_1] += px % 100 != 0 && px >= 10000;
        most(MAX_PX, px);
        most(MAX_SHS, shs);
        orders.add({ref, px, shs, loc, sell, true});
        move(stocks[loc], sell, px, shs, 1);
    }
    void trading_action(Stock& s, const u8* m, u64 ns) {
        const char to = char(m[19]);
        if (ns >= OPEN && to != 'T' && s.state == 'T')
            s.halts.push_back({ns, 0, 0, 0, s.side[1].empty() ? 0 : s.side[1].begin()->first, to, std::string(reinterpret_cast<const char*>(m + 21), 4)});
        if (to == 'T' && !s.halts.empty() && !s.halts.back().to) s.halts.back().to = ns;
        s.state = to;
    }
    void message(const u8* m, size_t len) {
        const char t = char(m[0]);
        if (me == 0) all_stocks(m, t);
        const u16 loc = u16(be(m + 1, 2));
        if (loc % THREADS != me) return;
        Stock& s = stocks[loc];
        const u64 ns = be(m + 5, 6);
        k[TOTAL]++;
        Types& c = types[m[0]];
        c.n++;
        c.lo = std::min(c.lo, len);
        c.hi = std::max(c.hi, len);
        if (t == 'R') {
            s.name.assign(reinterpret_cast<const char*>(m + 11), 8);
            s.test = m[29] == 'T';
            const std::string bare = s.name.substr(0, s.name.find(' '));
            if (!s.copy && std::count(wanted.begin(), wanted.end(), bare) && !(s.copy = std::fopen((folder + "/" + bare + ".bin").c_str(), "wb"))) die("cannot write to the folder");
        }
        if (s.copy) { const u8 h[2] = {u8(len >> 8), u8(len)}; std::fwrite(h, 1, 2, s.copy); std::fwrite(m, 1, len, s.copy); }
        if (t == 'H') trading_action(s, m, ns);
        if (!std::strchr("AFECXDU", t)) return;
        k[CHANGES]++;
        k[PRE_OPEN] += ns < OPEN;
        k[UNTOLD] += !s.state;
        const bool halted = ns >= OPEN && s.state != 'T';
        bool sell = false;                                                  // this message brings a sell order ...
        u32 px = 0;                                                         // ... at this price
        if (t == 'A' || t == 'F') {
            k[SIDE] += m[19] != 'B' && m[19] != 'S';
            k[NAME] += std::memcmp(s.name.data(), m + 24, 8) != 0;
            sell = m[19] == 'S';
            px = u32(be(m + 32, 4));
            add(be(m + 11, 8), px, u32(be(m + 20, 4)), loc, sell);
        } else {
            Order* o = orders.find(be(m + 11, 8));
            if (!o) { k[UNKNOWN]++; return; }                               // also if its locate code belongs to another thread
            k[LOCATE] += o->loc != loc;
            const Order was = *o;
            u32 d = was.shs;
            if (t != 'D' && t != 'U') {
                d = u32(be(m + 19, 4));
                k[ZERO] += !d;
                k[ABOVE] += d > was.shs;
                d = std::min(d, was.shs);
            }
            move(s, was.sell, was.px, -u64(d), d == was.shs ? -1 : 0);
            if (d == was.shs) orders.remove(o); else o->shs -= d;
            if (t == 'U') {
                sell = was.sell;
                px = u32(be(m + 31, 4));
                add(be(m + 19, 8), px, u32(be(m + 27, 4)), loc, sell);
            }
        }
        if (halted && !s.halts.empty()) { s.halts.back().changes++; s.halts.back().sells += sell && px < s.halts.back().ask; }
        if (ns < OPEN || s.side[0].empty() || s.side[1].empty()) return;
        k[BOTH]++;
        const auto b = std::prev(s.side[0].end()), a = s.side[1].begin();
        if (b->first >= a->first) { k[halted ? CROSSED_HALT : CROSSED]++; return; }
        const u64 two = a->second.q + b->second.q;
        k[WIDE] += a->first - b->first > 3100;
        k[BIG] += two >> 24 != 0;
        most(MAX_TWO, two);
    }

    // ---- chunks of whole messages from the reader
    using Chunk = std::shared_ptr<const std::vector<u8>>;
    std::mutex mx;
    std::condition_variable cv;
    std::deque<Chunk> todo;
    void give(const Chunk& c) { std::unique_lock l(mx); cv.wait(l, [&] { return todo.size() < 8; }); todo.push_back(c); cv.notify_all(); }
    void run() {
        for (;;) {
            Chunk c;
            { std::unique_lock l(mx); cv.wait(l, [&] { return !todo.empty(); }); c = todo.front(); todo.pop_front(); cv.notify_all(); }
            if (c->empty()) break;
            for (size_t p = 0; p < c->size();) { const size_t len = be(&(*c)[p], 2); message(&(*c)[p + 2], len); p += 2 + len; }
        }
        for (Stock& s : stocks) if (s.copy) std::fclose(s.copy);
    }
};

void say(const char* what, u64 n, u64 of = 0) {
    std::printf("%-72s %11llu", what, (unsigned long long)n);
    if (of) std::printf("  of %llu, %.4f %%", (unsigned long long)of, 100.0 * double(n) / double(of));
    std::printf("\n");
}
}  // namespace

int main(int argc, char** argv) {
    std::vector<std::unique_ptr<Worker>> w;
    std::vector<std::thread> threads;
    for (int i = 0; i < THREADS; i++) {
        w.push_back(std::make_unique<Worker>());
        w[size_t(i)]->me = i;
        if (argc > 1) w[size_t(i)]->folder = argv[1];
        for (int a = 2; a < argc; a++) w[size_t(i)]->wanted.push_back(argv[a]);
        threads.emplace_back([p = w.back().get()] { p->run(); });
    }
    std::vector<u8> rest;
    for (;;) {
        auto c = std::make_shared<std::vector<u8>>(rest.size() + (1 << 22));
        std::copy(rest.begin(), rest.end(), c->begin());
        const size_t n = std::fread(c->data() + rest.size(), 1, 1 << 22, stdin), have = rest.size() + n;
        if (!n) break;                                                      // a file cut off in the middle of a message: that one does not count
        size_t p = 0;
        while (p + 2 <= have) {
            const size_t len = be(&(*c)[p], 2);
            if (len < 12) die("a message of less than 12 bytes");
            if (p + 2 + len > have) break;
            p += 2 + len;
        }
        rest.assign(c->begin() + long(p), c->begin() + long(have));
        c->resize(p);
        if (p) for (auto& x : w) x->give(c);
    }
    for (auto& x : w) x->give(std::make_shared<std::vector<u8>>());
    for (auto& t : threads) t.join();

    std::array<u64, KEYS> k{};
    std::array<Types, 256> ty{};
    for (auto& x : w) {
        for (size_t i = 0; i < KEYS; i++) k[i] = i < SUMS ? k[i] + x->k[i] : std::max(k[i], x->k[i]);
        for (size_t t = 0; t < 256; t++) { ty[t].n += x->types[t].n; ty[t].lo = std::min(ty[t].lo, x->types[t].lo); ty[t].hi = std::max(ty[t].hi, x->types[t].hi); }
    }
    if (!k[TOTAL]) die("no messages");
    const u64 end = w[0]->last / 1'000'000'000;
    std::printf("%llu messages up to %02llu:%02llu:%02llu; %llu change a book (A F E C X D U)\n", (unsigned long long)k[TOTAL], (unsigned long long)(end / 3600),
                (unsigned long long)(end / 60 % 60), (unsigned long long)(end % 60), (unsigned long long)k[CHANGES]);
    std::printf("length of each type:");
    for (int t = 0; t < 256; t++) if (ty[size_t(t)].n) std::printf(" %c %zu%s", t, ty[size_t(t)].lo, ty[size_t(t)].lo == ty[size_t(t)].hi ? "" : " AND OTHERS");
    std::printf("\n");
    say("timestamp before that of the previous message", k[TS_BACK], k[TOTAL]);
    say("side neither B nor S", k[SIDE]);
    say("0 shares", k[ZERO]);
    say("E, C or X for more shares than are left", k[ABOVE]);
    say("E, C, X, D or U for an order that does not exist", k[UNKNOWN]);
    say("locate code differs from that of the order", k[LOCATE]);
    say("stock name differs from that of the locate code", k[NAME]);
    say("order reference used before", k[AGAIN], k[NEW]);
    say("order reference lower than an earlier one", k[LOWER], k[NEW]);
    say("price not a whole cent", k[OFF_TICK], k[NEW]);
    say("   of these at 1 dollar or more", k[OFF_TICK_1]);
    say("highest price in 1/10000 dollar", k[MAX_PX]);
    say("most shares in one order", k[MAX_SHS]);
    say("most shares on one price level", k[MAX_Q]);
    say("most orders on one price level", k[MAX_N]);
    say("most orders of one stock at the same time", k[MAX_LIVE]);
    say("book changes before 9:30", k[PRE_OPEN], k[CHANGES]);
    say("book changes of a stock without a Trading Action before", k[UNTOLD]);
    say("book changes after 9:30 that leave a bid and an ask", k[BOTH]);
    say("   locked or crossed, stock trading", k[CROSSED], k[BOTH]);
    say("   locked or crossed, stock halted or paused", k[CROSSED_HALT], k[BOTH]);
    say("   spread above 31 cents", k[WIDE], k[BOTH]);
    say("   best bid and ask together 2^24 shares or more", k[BIG], k[BOTH]);
    say("   the most they had together", k[MAX_TWO]);
    std::printf("halts (H) and pauses (P) that began after 9:30, * test stock:\n     stock     reason  from       to         best ask  book changes  sell orders below that ask\n");
    u64 n = 0, tests = 0, changes = 0, sells = 0;
    for (auto& x : w) for (const Stock& s : x->stocks) for (const Halt& h : s.halts) {
        std::printf("   %c %s%c %s  %9.3f  %9.3f  %9u  %12llu  %12llu\n", h.state, s.name.c_str(), s.test ? '*' : ' ', h.why.c_str(), double(h.from) / 1e9, double(h.to) / 1e9, h.ask,
                    (unsigned long long)h.changes, (unsigned long long)h.sells);
        n++;
        tests += s.test;
        changes += h.changes;
        sells += h.sells;
    }
    std::printf("   %llu in all, %llu of test stocks: %llu book changes, %llu new sell orders below the last best ask\n", (unsigned long long)n, (unsigned long long)tests,
                (unsigned long long)changes, (unsigned long long)sells);
    return 0;
}
