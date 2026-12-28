// What does one lost packet cost?  The windows of real messages (tests/moonshot/real_windows.sh) through the C++ port: once with every packet, and then again without one of them, for
// each packet that moves the design's book.  Everything else stays as it was, up to the end of the window.  RTL, port and model do the same with a gap: packets.cpp, line.cpp.
//
//   loss go FOLDER PART PARTS         the design as it is: it goes on with the next packet
//   loss reset FOLDER PART PARTS      a reset at the gap instead: the book starts again, empty, and without the next packet, whose number the framer does not believe yet.  Here every EACH-th packet, as a gap does not tell what is missing
//
// One line per lost packet, see COLUMNS in run.py.  "Wrong" compares with the same design without the loss, "gone" with the exchange's own book.
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <memory>
#include <sched.h>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>
#include <x86intrin.h>
#define private public                                                       // the port's order table and masks are looked at here
#define main cpu_itch50_main
#include "../../baseline/cpu_itch50.cpp"
#undef main
#undef private
#include "rx.h"

namespace {
constexpr size_t EACH = 400;
constexpr double LATER[] = {0.1, 0.5, 1, 5, 10, 50, 100, 500, 1000};          // us
struct Seen {                                                                // what the port does with one message
    int moved = -1;                                                          // the stock whose book it changes
    uint32_t order = 0;                                                      // price of the order that it sends, 0: none
    void on_tob(unsigned s, bool, uint32_t, bool, uint32_t) { moved = int(s); }
    void on_drop(unsigned) {}
    void on_reject(unsigned, unsigned) {}
    void on_order(const uint8_t* f) { order = be32(f + 70); }
};
using Port = Pipeline<Seen>;
struct Top {                                                                 // best levels, 64: none
    int bid = 64, ask = 64;
    Top() = default;
    Top(uint64_t bids, uint64_t asks) : bid(bids ? 63 - __builtin_clzll(bids) : 64), ask(asks ? __builtin_ctzll(asks) : 64) {}
    bool operator==(const Top&) const = default;
};
struct Exchange {                                                            // the book of the watched stocks without any limit
    struct Order { int sym, side; uint32_t px, shs; };
    const Cfg& c;
    std::unordered_map<uint64_t, Order> live;
    std::map<uint32_t, uint64_t> book[N_SYM][2];                             // price: shares
    explicit Exchange(const Cfg& cfg) : c(cfg) {}
    void add(uint64_t ref, const Order& o) { live[ref] = o; book[o.sym][o.side][o.px] += o.shs; }
    int take(uint64_t ref, uint32_t shs) {
        const auto it = live.find(ref);
        if (it == live.end()) return -1;
        Order& o = it->second;
        const uint32_t d = std::min(shs, o.shs);
        const int sym = o.sym;
        auto& side = book[sym][o.side];
        if (!(side[o.px] -= d)) side.erase(o.px);
        if (!(o.shs -= d)) live.erase(it);
        return sym;
    }
    int apply(const uint8_t* m) {                                            // the stock whose book changes, or -1
        const uint64_t ref = be64(m + 11);
        switch (m[0]) {
        case 'A': case 'F':
            for (int s = 0; s < N_SYM; s++) if (be64(m + 24) == c.watch[s]) { add(ref, {s, m[19] == 'S', be32(m + 32), be32(m + 20)}); return s; }
            return -1;
        case 'E': case 'C': case 'X': return take(ref, be32(m + 19));
        case 'D': return take(ref, ~0u);
        case 'U': {
            const auto it = live.find(ref);
            if (it == live.end()) return -1;
            const Order o{it->second.sym, it->second.side, be32(m + 31), be32(m + 27)};
            take(ref, ~0u);
            add(be64(m + 19), o);
            return o.sym;
        }
        default: return -1;
        }
    }
    uint64_t mask(int s, int side) const {                                   // the levels of the design's price window at which somebody has an order
        uint64_t x = 0;
        const uint32_t base = c.base_px[size_t(s)];
        for (auto it = book[s][side].lower_bound(base); it != book[s][side].end() && it->first < base + N_LVL * TICK; ++it) if ((it->first - base) % TICK == 0) x |= 1ull << (it->first - base) / TICK;
        return x;
    }
};
struct Step {                                                                // a message about a watched stock.  The others change neither book
    uint32_t packet;
    int sym;
    const uint8_t* m;
    size_t len;
    uint64_t at, bids, asks;                                                 // time stamp in ns, and the exchange's levels behind it
    uint32_t cheapest;                                                       // its best ask, 0: none
    Top top;                                                                 // the same step in the design without a loss
    uint32_t order;
};

int main_(const std::string& how, const std::string& dir, size_t part, size_t parts) {
    Vectors v;
    if (!load(dir, v)) return 2;
    std::vector<Step> steps;
    std::vector<size_t> first;                                               // of each packet: number of the first step in it or behind it
    std::vector<bool> matters;
    Exchange x(v.cfg);
    auto a = std::make_unique<Port>(v.cfg);
    size_t moves = 0, orders = 0;
    for (const auto& [at, len] : v.fr) {
        const uint8_t* const f = &v.arena[at];
        first.push_back(steps.size());
        matters.push_back(false);
        for (const mold::Block& b : mold::read(f, len, v.cfg.md_dport, v.cfg.session).blocks) {
            const uint8_t* const m = f + b.at;
            Seen s;
            const int sym = x.apply(m);
            if (sym < 0) continue;
            a->message(m, b.len, s);
            const Step t{uint32_t(first.size() - 1), sym, m, b.len, mold::big(m + 5, 6), x.mask(sym, 0), x.mask(sym, 1), x.book[sym][1].empty() ? 0 : x.book[sym][1].begin()->first, Top(a->mask_[sym][0], a->mask_[sym][1]), s.order};
            if (s.moved >= 0 && s.moved != sym) { std::printf("FAIL the design changes stock %d, the exchange stock %d\n", s.moved, sym); return 1; }
            moves += s.moved >= 0;
            orders += s.order != 0;
            if (s.moved >= 0) matters.back() = true;
            steps.push_back(t);
        }
    }
    // the messages that were left out must not have mattered
    if (moves != v.tob.size() || orders != v.ord.size()) { std::printf("FAIL %zu of %zu book updates and %zu of %zu orders of expected.txt.  Written by an older model?  Then tests/moonshot/real_windows.sh build\n", moves, v.tob.size(), orders, v.ord.size()); return 1; }
    const auto end = std::move(a);                                           // the design without a loss, behind the last message
    first.push_back(steps.size());
    uint64_t bids[N_SYM], asks[N_SYM];                                       // and the exchange's levels then
    for (int s = 0; s < N_SYM; s++) { bids[s] = x.mask(s, 0); asks[s] = x.mask(s, 1); }
    for (int k = 0; k < N_SET; k++) for (const Slot& o : end->tbl_[k]) if (o.valid && !x.live.count(o.ref)) { std::printf("FAIL an order that is gone is in the book without any loss\n"); return 1; }

    // A copy on a second line fills the gap if it is in before the next packet of the first line is.  For how many packets is it, if it comes so much later?
    std::vector<uint64_t> start(v.fr.size());
    std::ifstream(dir + "/starts.bin", std::ios::binary).read(reinterpret_cast<char*>(start.data()), std::streamsize(8 * start.size()));
    std::vector<uint64_t> in_time(std::size(LATER));
    uint64_t asked = 0;
    for (size_t i = v.n_open; i + 1 < v.fr.size(); i++) {
        if (!matters[i]) continue;
        asked++;
        const double us = double(start[i + 1] + (v.fr[i + 1].second + 7) / 8 - start[i] - (v.fr[i].second + 7) / 8) * 6.4e-3;
        for (size_t k = 0; k < in_time.size(); k++) in_time[k] += us > LATER[k];
    }

    auto p = std::make_unique<Port>(v.cfg), b = std::make_unique<Port>(v.cfg);
    const bool reset = how == "reset";
    size_t nr = 0, packets = 0;
    for (size_t i = 0; i < v.fr.size(); i++) {
        const bool mine = i >= v.n_open && (reset ? i % EACH == 0 : bool(matters[i])) && nr++ % parts == part;
        packets += i >= v.n_open;
        if (mine) {
            if (reset) *b = Port(v.cfg); else *b = *p;
            uint64_t own = 0, wrong = 0, gone = 0, last = 0, missing = 0, more = 0, empty = 0, orders = 0;
            const uint64_t t0 = i ? be64(&v.arena[v.fr[i].first + mold::HEADERS + 2 + 3]) & 0xFFFFFFFFFFFFull : 0;       // time stamp of the packet's first message
            bool about[N_SYM] = {};                                          // stocks of the lost packet
            for (size_t j = first[i]; j < first[i + 1]; j++) about[steps[j].sym] = true;
            for (size_t j = first[i + 1]; j < steps.size(); j++) {
                const Step& t = steps[j];
                Seen s;
                own += about[t.sym];
                if (!reset || j >= first[std::min(i + 2, v.fr.size())]) b->message(t.m, t.len, s);      // after a reset the next packet is far ahead and only the one behind it is believed
                const Top top(b->mask_[t.sym][0], b->mask_[t.sym][1]);
                if (!(top == t.top)) { wrong++; last = t.at - t0; }
                gone += (top.bid < 64 && !(t.bids >> top.bid & 1)) || (top.ask < 64 && !(t.asks >> top.ask & 1));
                orders += t.order != 0;
                missing += t.order && !s.order;
                more += s.order && !t.order;
                empty += s.order && (!t.cheapest || t.cheapest > s.order);
            }
            size_t ghosts = 0, holes = 0, off = 0, ghost_top = 0, stuck = 0;
            for (int k = 0; k < N_SET; k++) {
                if (!std::memcmp(b->tbl_[k], end->tbl_[k], sizeof end->tbl_[k])) continue;       // the design without a loss holds no order that is gone, see main_()
                for (const Slot& o : b->tbl_[k]) ghosts += o.valid && !x.live.count(o.ref);
                for (const Slot& o : end->tbl_[k]) holes += o.valid && !b->find(o.ref);
            }
            for (int s = 0; s < N_SYM; s++) {
                const Top top(b->mask_[s][0], b->mask_[s][1]);
                const bool ask_gone = top.ask < 64 && !(asks[s] >> top.ask & 1);
                off += !(top == Top(end->mask_[s][0], end->mask_[s][1]));
                ghost_top += ask_gone || (top.bid < 64 && !(bids[s] >> top.bid & 1));
                // nobody offers at the limit or below, but the design thinks so: the trigger is used up, and the next offer brings no order
                stuck += ask_gone && v.cfg.base_px[size_t(s)] + uint32_t(top.ask) * TICK <= v.cfg.buy_px[size_t(s)] && (x.book[s][1].empty() || x.book[s][1].begin()->first > v.cfg.buy_px[size_t(s)]);
            }
            std::printf("%zu %zu %zu %llu %llu %llu %llu %llu %zu %zu %zu %zu %zu %llu %llu %llu %llu\n", i, first[i + 1] - first[i], steps.size() - first[i + 1], (unsigned long long)own, (unsigned long long)(steps.back().at - t0), (unsigned long long)wrong,
                        (unsigned long long)gone, (unsigned long long)last, ghosts, holes, off, ghost_top, stuck, (unsigned long long)orders, (unsigned long long)missing, (unsigned long long)more, (unsigned long long)empty);
        }
        for (size_t j = first[i]; j < first[i + 1]; j++) { Seen s; p->message(steps[j].m, steps[j].len, s); }
    }
    std::printf("packets %zu steps %zu asked %llu later", packets, steps.size(), (unsigned long long)asked);
    for (size_t k = 0; k < in_time.size(); k++) std::printf(" %g=%llu", LATER[k], (unsigned long long)in_time[k]);
    std::printf("\n");
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::vector<std::string> a(argv + 1, argv + argc);
    if (a.size() == 4 && (a[0] == "go" || a[0] == "reset")) return main_(a[0], a[1], std::stoul(a[2]), std::stoul(a[3]));
    std::fprintf(stderr, "loss go|reset FOLDER PART PARTS\n");
    return 2;
}
