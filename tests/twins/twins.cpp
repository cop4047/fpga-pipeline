// Two copies of a packet behind a loss on both lines, with messages of every length: played on the real mdp_itch_top (AB = 1) from a reset.  test_twins.py has the promises.
//
//   twins every  <short type> <junk> <shard> <shards>    5 packets of one message, each an Add or the short type, each lost or not on each line, line B 20 cycles in front, level or behind:
//                                                        32 x 1,024 x 3 histories
//   twins random <seed> <histories> <junk> <types>       30 packets of 1 to 6 messages with random types out of <types>, losses in bursts that the lines share or not
//   twins play   <hold> <pitch> <lag> <junk> <types> <sizes> <A> <B>     one history, in full.  types: message n has letter n, starts again at the end;  A, B: 1 intact, . lost
// Types: D 19 bytes, X 23, E 31, U 35, A 36, F 40;  W is an Add of 36 bytes for a watched stock at a price that the trigger buys.
// junk: what the byte lanes with tkeep = 0 of a last beat carry: 0 zeros, 1 random bytes, other ones on each line (a MAC may leave the checksum there, and the lines have different ones).
// Message n has order reference n, so what the book is handed says which one it is.  All clocks have their edges at the same time.
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <random>
#include <set>
#include <string>
#include <vector>

#include "Vmdp_itch_top.h"
#include "Vmdp_itch_top___024root.h"
#include "verilated.h"

namespace {
using Bytes = std::vector<uint8_t>;
using u64 = uint64_t;
constexpr char SESSION[] = "SESSION001";
constexpr unsigned PORT = 26400, TWIN_LIMIT = 20;

void put(Bytes& b, u64 v, int n) { while (n--) b.push_back(uint8_t(v >> 8 * n)); }
Bytes message(char type, u64 n) {
    Bytes b; b.push_back(uint8_t(type == 'W' ? 'A' : type)); put(b, 1, 2); put(b, 0, 2); put(b, n * 1000, 6); put(b, n, 8);
    switch (type) {
        case 'D': break;
        case 'X': put(b, 1, 4); break;
        case 'E': put(b, 1, 4); put(b, n + 7'000'000, 8); break;
        case 'U': put(b, n + (1ull << 32), 8); put(b, 100, 4); put(b, 1'000'000, 4); break;
        case 'A': case 'F': case 'W':
            b.push_back('S'); put(b, 100 + n % 50, 4);
            for (char c : std::string(type == 'W' ? "AAAA   0" : "OTHER   ")) b.push_back(uint8_t(c == ' ' && type != 'W' ? 'A' + n % 23 : c));
            put(b, type == 'W' ? 1'000'000 : 1'000'000 + 100 * (n % 97), 4); if (type == 'F') put(b, 0x41424344, 4);
            break;
        default: std::fprintf(stderr, "no such type\n"); std::exit(2);
    }
    return b;
}

struct History {
    unsigned hold = 40, pitch = 120, junk = 0; int lag = 0;
    std::string types = "A";
    std::vector<unsigned> size;
    std::string fate[2];
    char type(u64 n) const { return types[(n - 1) % types.size()]; }
    std::string str() const {
        std::string s = std::to_string(hold) + " " + std::to_string(pitch) + " " + std::to_string(lag) + " " + std::to_string(junk) + " " + types + " ";
        for (size_t i = 0; i < size.size(); i++) s += (i ? "," : "") + std::to_string(size[i]);
        return s + " " + fate[0] + " " + fate[1];
    }
};
struct Twin { u64 first; char type; bool same_past; long delay; };             // delay: until the first message is used, from the end of the second copy, or from the message used before it if that is later (it may have waited cfg_ab_hold); -1: never used
struct Result { std::vector<std::pair<u64, u64>> used; std::vector<Twin> twins; std::vector<u64> end[2]; unsigned due = 0, missing = 0, extra = 0, altered = 0; u64 sent = 0, lost = 0, order = 0; unsigned gap = 0, ovf = 0; };

struct Bench {
    VerilatedContext ctx;
    Vmdp_itch_top d{&ctx};
    u64 cycle = 0, order = 0;
    struct Out { Bytes f; u64 at; int slot; };
    std::deque<Out> q[2]; size_t pos[2] = {0, 0}; std::vector<u64> ends[2];
    std::mt19937_64 noise[2] = {std::mt19937_64(11), std::mt19937_64(22)};
    unsigned junk = 0;
    std::vector<std::pair<u64, u64>> used; std::vector<Bytes> raw;

    Bench() {
        d.clk = d.clk_a = d.clk_b = 0;
        d.m_tready = 1; d.cfg_md_dport = PORT; d.cfg_en = 1; d.cfg_qty = 100; d.cfg_trading = 3; d.cfg_max_qty = 1000; d.cfg_max_exp = 1'000'000; d.cfg_ptp_inc = 0x666666666ull;
        d.cfg_base_px = 1'000'000ull << 32 | 1'000'000; d.cfg_buy_px = 1'000'001ull << 32 | 1'000'001; d.cfg_col_hi = ~0ull;
        for (int i = 0; i < 2; i++) { d.cfg_watch[2 * i] = 0x20202030u + unsigned(i); d.cfg_watch[2 * i + 1] = 0x41414141u; }
        u64 lo = 0; uint32_t hi = 0;
        for (int i = 0; i < 2; i++) hi = hi << 8 | uint8_t(SESSION[i]);
        for (int i = 2; i < 10; i++) lo = lo << 8 | uint8_t(SESSION[i]);
        d.cfg_session[0] = uint32_t(lo); d.cfg_session[1] = uint32_t(lo >> 32); d.cfg_session[2] = hi;
        d.rst = 0; d.eval();                                                   // the reset is asynchronous: it needs an edge
    }
    Bytes frame(const History& h, u64 first, unsigned count) {
        Bytes body;
        for (unsigned i = 0; i < count; i++) { const Bytes m = message(h.type(first + i), first + i); put(body, m.size(), 2); body.insert(body.end(), m.begin(), m.end()); }
        Bytes f(12, 0x01);
        put(f, 0x0800, 2); f.push_back(0x45); f.push_back(0); put(f, 48 + body.size(), 2); put(f, 0, 4); f.push_back(64); f.push_back(17); put(f, 0, 2); put(f, 0x0A000001, 4); put(f, 0xE9360C6F, 4);
        put(f, 1, 2); put(f, PORT, 2); put(f, 28 + body.size(), 2); put(f, 0, 2);
        for (int i = 0; i < 10; i++) f.push_back(uint8_t(SESSION[i]));
        put(f, first, 8); put(f, count, 2);
        f.insert(f.end(), body.begin(), body.end());
        return f;
    }
    void drive(int s) {
        bool v = false, l = false; u64 data = 0; unsigned keep = 0;
        if (!q[s].empty() && (pos[s] || cycle >= q[s].front().at)) {
            const Out& o = q[s].front(); const size_t n = std::min<size_t>(8, o.f.size() - pos[s]);
            if (junk) data = noise[s]();
            else data = 0;
            std::memcpy(&data, &o.f[pos[s]], n); keep = (1u << n) - 1; v = true; pos[s] += n; l = pos[s] == o.f.size();
            if (l) { if (o.slot >= 0) ends[s][size_t(o.slot)] = cycle; q[s].pop_front(); pos[s] = 0; }
        }
        if (s == 0) { d.s_tdata = data; d.s_tkeep = keep; d.s_tvalid = v; d.s_tlast = l; d.s_tuser = 0; }
        else        { d.sb_tdata = data; d.sb_tkeep = keep; d.sb_tvalid = v; d.sb_tlast = l; d.sb_tuser = 0; }
    }
    void step() {
        const auto* r = d.rootp;
        if (!d.rst && r->mdp_itch_top__DOT__book_in_valid && r->mdp_itch_top__DOT__book_in_ready) {
            const auto& w = r->mdp_itch_top__DOT__book_word;                   // bits 303:288 are the length, 287:0 bytes 0 to 35
            Bytes m(38);
            for (int i = 0; i < 38; i++) { const int lo = 296 - 8 * i; m[size_t(i)] = uint8_t(w[lo / 32] >> lo % 32); }
            u64 ref = 0; for (int i = 13; i < 21; i++) ref = ref << 8 | m[size_t(i)];
            used.push_back({ref, cycle}); raw.push_back(m);
        }
        if (d.m_tvalid && !order) order = cycle;
        d.clk = d.clk_a = d.clk_b = 1; d.eval();
        cycle++;
        drive(0); drive(1);
        d.clk = d.clk_a = d.clk_b = 0; d.eval();
    }
    Result play(const History& h) {
        d.cfg_ab_hold = uint16_t(h.hold); junk = h.junk;
        for (int s = 0; s < 2; s++) { q[s].clear(); pos[s] = 0; ends[s].assign(h.size.size(), 0); }
        d.rst = 1; d.eval(); for (int i = 0; i < 8; i++) step();
        d.rst = 0; while (!d.o_ready) step();
        for (int i = 0; i < 12; i++) step();
        used.clear(); raw.clear(); cycle = 0; order = 0;
        Result r; std::set<u64> due; std::vector<u64> first;
        u64 t = 0, n = 1; const u64 late[2] = {h.lag < 0 ? u64(-h.lag) : 0, h.lag > 0 ? u64(h.lag) : 0};
        for (size_t i = 0; i < h.size.size(); i++) {
            first.push_back(n);
            const Bytes f = frame(h, n, h.size[i]);
            for (int s = 0; s < 2; s++) if (h.fate[s][i] == '1') { q[s].push_back({f, t + late[s], int(i)}); for (unsigned j = 0; j < h.size[i]; j++) due.insert(n + j); }
            t += h.pitch; n += h.size[i];
        }
        for (int k = 0; k < 2; k++) { for (int s = 0; s < 2; s++) q[s].push_back({frame(h, n, 0), t + late[s], -1}); t += h.hold + 60; }      // two heartbeats on each line
        while (!q[0].empty() || !q[1].empty()) step();
        size_t seen = used.size(); u64 lost = d.cnt_ab_lost;
        for (unsigned i = 0; i < h.hold + 80; i++) { step(); if (used.size() != seen || d.cnt_ab_lost != lost) { seen = used.size(); lost = d.cnt_ab_lost; i = 0; } }
        std::map<u64, u64> at, before; u64 last = 0;                           // before: when the message used in front of this one was used
        for (size_t i = 0; i < used.size(); i++) {
            const u64 x = used[i].first; const bool extra = x <= last || !due.count(x);
            r.extra += extra; last = std::max(last, x); at.emplace(x, used[i].second); before.emplace(x, i ? used[i - 1].second : 0);
            if (extra) continue;
            const Bytes m = message(h.type(x), x);
            r.altered += !(raw[i][0] == 0 && raw[i][1] == m.size() && std::equal(m.begin(), m.begin() + long(std::min<size_t>(36, m.size())), raw[i].begin() + 2));
        }
        for (u64 x : due) r.missing += !at.count(x);
        for (size_t i = 1; i < h.size.size(); i++) if (h.fate[0][i] == '1' && h.fate[1][i] == '1' && h.fate[0][i - 1] == '.' && h.fate[1][i - 1] == '.')
            r.twins.push_back({first[i], h.type(first[i]), h.fate[0].substr(0, i) == h.fate[1].substr(0, i), at.count(first[i]) ? long(at[first[i]]) - long(std::max({ends[0][i], ends[1][i], before[first[i]]})) : -1});
        r.used = used; r.end[0] = ends[0]; r.end[1] = ends[1]; r.sent = n - 1; r.due = unsigned(due.size()); r.lost = d.cnt_ab_lost; r.gap = d.cnt_gap; r.ovf = d.cnt_ovf; r.order = order;
        return r;
    }
};

struct Tally {
    std::map<std::string, u64> n; std::map<std::string, std::pair<size_t, std::string>> first;
    void add(const std::string& what, const History& h) {
        n[what]++;
        const size_t cost = size_t(std::count(h.fate[0].begin(), h.fate[0].end(), '.') + std::count(h.fate[1].begin(), h.fate[1].end(), '.')) * 100 + size_t(std::count_if(h.types.begin(), h.types.end(), [](char c) { return c != 'A'; }));
        if (!first.count(what) || cost < first[what].first) first[what] = {cost, h.str()};
    }
    void check(const History& h, const Result& r) {
        n["histories"]++; n["due"] += r.due;
        if (r.ovf) { add("overflow", h); return; }
        if (r.missing) add("missing", h);
        if (r.extra) add("extra", h);
        if (r.altered) add("altered", h);
        if (r.used.size() + r.lost != r.sent) add("not_accounted", h);
        for (const Twin& w : r.twins) {
            const std::string k = std::string("_") + w.type + (w.same_past ? "_same_past" : "_other_past");
            n["twins" + k]++;
            if (w.delay < 0 || w.delay >= long(TWIN_LIMIT)) add("slow" + k, h);
            n["max_delay"] = std::max(n["max_delay"], w.delay < 0 ? u64(999999) : u64(w.delay));
        }
    }
    void print() const { for (auto& [k, v] : n) { std::printf("COUNT %s=%llu", k.c_str(), (unsigned long long)v); const auto it = first.find(k); if (it != first.end()) std::printf(" | %s", it->second.second.c_str()); std::printf("\n"); } }
};

int every(char s, unsigned junk, unsigned shard, unsigned shards) {
    Bench b; Tally t; unsigned id = 0; constexpr unsigned P = 5;
    for (unsigned ty = 0; ty < 1u << P; ty++) for (unsigned fa = 0; fa < 1u << P; fa++) for (unsigned fb = 0; fb < 1u << P; fb++) for (int lag : {0, 20, -20}) {
        if (id++ % shards != shard) continue;
        History h; h.junk = junk; h.lag = lag; h.types.clear(); h.size.assign(P, 1);
        for (unsigned i = 0; i < P; i++) { h.types += ty >> i & 1 ? s : 'A'; h.fate[0] += fa >> i & 1 ? '.' : '1'; h.fate[1] += fb >> i & 1 ? '.' : '1'; }
        t.check(h, b.play(h));
    }
    t.print(); return 0;
}
int random_histories(u64 seed, unsigned count, unsigned junk, const std::string& types) {
    std::mt19937_64 rng(seed); auto below = [&](u64 n) { return unsigned(rng() % n); };
    Bench b; Tally t;
    for (unsigned c = 0; c < count; c++) {
        History h; h.junk = junk; h.lag = int(below(61)) - 30; h.pitch = 120 + below(80); h.types.clear();
        const unsigned rate = 3 + below(8); unsigned left[2] = {0, 0};
        for (int i = 0; i < 30; i++) {
            h.size.push_back(1 + below(6));
            if (below(rate) == 0) for (unsigned& l : left) l = std::max(l, 1 + below(3));          // something hits both lines, for as long as it likes on each
            for (int s = 0; s < 2; s++) { if (!left[s] && below(12) == 0) left[s] = 1; h.fate[s] += left[s] ? (left[s]--, '.') : '1'; }
        }
        for (int i = 0; i < 180; i++) h.types += types[below(types.size())];
        t.check(h, b.play(h));
    }
    t.print(); return 0;
}
int play(char** a) {
    History h; h.hold = unsigned(std::atoi(a[2])); h.pitch = unsigned(std::atoi(a[3])); h.lag = std::atoi(a[4]); h.junk = unsigned(std::atoi(a[5])); h.types = a[6];
    for (char* p = a[7]; *p;) { h.size.push_back(unsigned(std::strtoul(p, &p, 10))); if (*p == ',') p++; }
    h.fate[0] = a[8]; h.fate[1] = a[9];
    if (h.fate[0].size() != h.size.size() || h.fate[1].size() != h.size.size()) { std::fprintf(stderr, "sizes, A and B differ in length\n"); return 2; }
    Bench b; const Result r = b.play(h);
    std::printf("sent=%llu due=%u used=%zu missing=%u extra=%u altered=%u cnt_ab_lost=%llu cnt_gap=%u cnt_ovf=%u order=%llu\n", (unsigned long long)r.sent, r.due, r.used.size(), r.missing, r.extra, r.altered, (unsigned long long)r.lost, r.gap, r.ovf, (unsigned long long)r.order);
    std::printf("USED"); for (auto [n, c] : r.used) std::printf(" %llu@%llu", (unsigned long long)n, (unsigned long long)c);
    for (int s = 0; s < 2; s++) { std::printf("\nEND_%c", "AB"[s]); for (u64 c : r.end[s]) std::printf(" %llu", (unsigned long long)c); }
    std::printf("\nTWINS"); for (const Twin& w : r.twins) std::printf(" %llu:%c:%ld", (unsigned long long)w.first, w.type, w.delay);
    std::printf("\n"); return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string what = argc > 1 ? argv[1] : "";
    if (what == "every" && argc == 6) return every(argv[2][0], unsigned(std::atoi(argv[3])), unsigned(std::atoi(argv[4])), unsigned(std::atoi(argv[5])));
    if (what == "random" && argc == 6) return random_histories(std::strtoull(argv[2], nullptr, 10), unsigned(std::atoi(argv[3])), unsigned(std::atoi(argv[4])), argv[5]);
    if (what == "play" && argc == 10) return play(argv);
    std::fprintf(stderr, "see the head of twins.cpp\n"); return 2;
}
