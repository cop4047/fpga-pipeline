// Every history of a few packets on two receive lines, played on the real mdp_itch_top (AB = 1) from a reset: test_witness.py has the promises.
//
//   witness loss  <packets> <messages each> <twice> <shard> <shards>    every packet lost or intact (twice 1: or twice in a row) on each line, every choice of which packets are heartbeats,
//                                                                       six timings, and line B dead.  heartbeat patterns: all, or with twice only those with at most one
//   witness wide  <packets> <messages each> <big> <shard> <shards>      the same as loss, but every packet is a heartbeat, an ordinary one, or one of <big> messages that both lines lose
//   witness lie   <packets> <messages each> <B loses> <shard> <shards>  line A: one packet has a number that is k off, any others are lost.  Line B is perfect, or loses one packet
//   witness random <seed> <histories> <twice>                           histories of 40 packets of mixed sizes, losses in bursts, damaged packets, random timing.  No lie
//   witness liar   <seed> <histories>                                   line B is perfect; line A loses packets and lies again and again, but a loss is never next to a lie
//   witness bits  <shard> <shards>                                      line B is perfect, two packets of line A in a row have one flipped bit each in their number: all 64 x 64 pairs
//   witness two   <shard> <shards>                                      line B is perfect, two packets of line A in a row, of 0, 2 or 3 messages, have wrong numbers: 28 x 28 distances, six timings
//   witness play  <hold> <gap> <lag> <sizes> <A> <B> [<line>:<packet>:<k> ...]
//                                                                       one history, in full.  sizes: messages per packet, comma separated, 0 is a heartbeat.  A, B: one letter per packet:
//                                                                       1 intact, . lost, 2 twice, x damaged, r intact and behind it the packet in front once more; "dead": nothing at all.  k: the number is so much off
// The reference is a list of what came intact with its true number.  Message n is an Add whose order reference is n, so what the book is handed says which one it is.
// All clocks have their edges at the same time here; tests/lines has the drifting ones.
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
using i64 = int64_t;
constexpr char SESSION[] = "SESSION001";
constexpr unsigned PORT = 26400;
#ifdef OLD
constexpr bool NEW_RTL = false;
#else
constexpr bool NEW_RTL = true;
#endif

void put(Bytes& b, u64 v, int n) { while (n--) b.push_back(uint8_t(v >> 8 * n)); }
Bytes message(u64 n) {
    Bytes b; b.push_back('A'); put(b, 1, 2); put(b, 0, 2); put(b, n * 1000, 6); put(b, n, 8); b.push_back('S'); put(b, 100 + n % 50, 4);
    for (char c : std::string("OTHER   ")) b.push_back(uint8_t(c));
    put(b, 1'000'000, 4); return b;
}
Bytes frame(u64 number, u64 first, unsigned count) {                           // `number` is what it says, `first` the message that is really in it
    Bytes body;
    for (unsigned i = 0; i < count; i++) { const Bytes m = message(first + i); put(body, m.size(), 2); body.insert(body.end(), m.begin(), m.end()); }
    Bytes f(12, 0x01);
    put(f, 0x0800, 2); f.push_back(0x45); f.push_back(0); put(f, 48 + body.size(), 2); put(f, 0, 4); f.push_back(64); f.push_back(17); put(f, 0, 2); put(f, 0x0A000001, 4); put(f, 0xE9360C6F, 4);
    put(f, 1, 2); put(f, PORT, 2); put(f, 28 + body.size(), 2); put(f, 0, 2);
    for (int i = 0; i < 10; i++) f.push_back(uint8_t(SESSION[i]));
    put(f, number, 8); put(f, count, 2);
    f.insert(f.end(), body.begin(), body.end());
    return f;
}

struct History {
    unsigned hold = 40, gap = 4; int lag = 0;                                  // lag > 0: line B is so many cycles behind
    std::vector<unsigned> size;
    std::string fate[2];
    std::map<unsigned, i64> lie[2];
    bool dead_b = false;
    std::string str() const {
        std::string s = std::to_string(hold) + " " + std::to_string(gap) + " " + std::to_string(lag) + " ";
        for (size_t i = 0; i < size.size(); i++) s += (i ? "," : "") + std::to_string(size[i]);
        s += " " + fate[0] + " " + (dead_b ? "dead" : fate[1]);
        for (int l = 0; l < 2; l++) for (auto [p, k] : lie[l]) s += std::string(" ") + "AB"[l] + ":" + std::to_string(p) + ":" + std::to_string(k);
        return s;
    }
};
struct Result {
    std::vector<std::pair<u64, u64>> used;                                     // message, cycle
    std::vector<u64> end[2];                                                   // cycle of the last beat of each packet, 0: lost
    unsigned altered = 0, holes[2] = {0, 0};
    u64 sent = 0, lost = 0;
    unsigned gap = 0, miss[2], wrong[2], ovf = 0;
    unsigned due = 0, missing = 0, extra = 0;                                  // extra: not due, twice, or out of order
    std::vector<u64> gone;
};

struct Bench {
    VerilatedContext ctx;
    Vmdp_itch_top d{&ctx};
    u64 cycle = 0;
    struct Out { const Bytes* f; u64 at; bool bad; unsigned slot; };
    std::deque<Out> q[2];
    size_t pos[2] = {0, 0};
    u64 free_at[2] = {0, 0};
    std::vector<std::pair<u64, u64>> used; std::vector<Bytes> raw;
    std::vector<u64>* ends[2] = {nullptr, nullptr};
    std::map<std::pair<u64, std::pair<u64, unsigned>>, Bytes> cache;

    Bench() {
        d.clk = d.clk_a = d.clk_b = 0;
        d.m_tready = 1; d.cfg_md_dport = PORT; d.cfg_en = 1; d.cfg_qty = 100; d.cfg_trading = 3; d.cfg_max_qty = 1000; d.cfg_max_exp = 1'000'000; d.cfg_ptp_inc = 0x666666666ull;
        for (int i = 0; i < 2; i++) { d.cfg_base_px = 1'000'000ull << 32 | 1'000'000; d.cfg_buy_px = 1'000'001ull << 32 | 1'000'001; d.cfg_col_hi = ~0ull; d.cfg_watch[2 * i] = 0x20202030u + unsigned(i); d.cfg_watch[2 * i + 1] = 0x41414141u; }
        u64 lo = 0; uint32_t hi = 0;
        for (int i = 0; i < 2; i++) hi = hi << 8 | uint8_t(SESSION[i]);
        for (int i = 2; i < 10; i++) lo = lo << 8 | uint8_t(SESSION[i]);
        d.cfg_session[0] = uint32_t(lo); d.cfg_session[1] = uint32_t(lo >> 32); d.cfg_session[2] = hi;
        d.rst = 0; d.eval();                                                   // the reset is asynchronous: it needs an edge
    }
    void drive(int s) {
        bool v = false, l = false, bad = false; u64 data = 0; unsigned keep = 0;
        if (!q[s].empty() && (pos[s] || cycle >= std::max(q[s].front().at, free_at[s]))) {
            const Out& o = q[s].front(); const Bytes& f = *o.f;
            const size_t n = std::min<size_t>(8, f.size() - pos[s]);
            std::memcpy(&data, &f[pos[s]], n); keep = (1u << n) - 1; v = true; pos[s] += n; l = pos[s] == f.size(); bad = l && o.bad;
            if (l) { if (ends[s] && o.slot < ends[s]->size()) (*ends[s])[o.slot] = cycle; q[s].pop_front(); pos[s] = 0; free_at[s] = cycle + 5; }
        }
        if (s == 0) { d.s_tdata = data; d.s_tkeep = keep; d.s_tvalid = v; d.s_tlast = l; d.s_tuser = bad; }
        else        { d.sb_tdata = data; d.sb_tkeep = keep; d.sb_tvalid = v; d.sb_tlast = l; d.sb_tuser = bad; }
    }
    void step() {
        const auto* r = d.rootp;
        if (!d.rst && r->mdp_itch_top__DOT__book_in_valid && r->mdp_itch_top__DOT__book_in_ready) {
            const auto& w = r->mdp_itch_top__DOT__book_word;                   // bits 303:288 are the length, 287:0 bytes 0 to 35, the reference is bytes 11 to 18
            Bytes m(38);
            for (int i = 0; i < 38; i++) { const int lo = 296 - 8 * i; m[size_t(i)] = uint8_t(w[lo / 32] >> lo % 32); }
            u64 ref = 0; for (int i = 13; i < 21; i++) ref = ref << 8 | m[size_t(i)];
            used.push_back({ref, cycle}); raw.push_back(m);
        }
        d.clk = d.clk_a = d.clk_b = 1; d.eval();
        cycle++;
        drive(0); drive(1);
        d.clk = d.clk_a = d.clk_b = 0; d.eval();
    }
    const Bytes* get(u64 number, u64 first, unsigned n) {
        auto [it, fresh] = cache.try_emplace({number, {first, n}});
        if (fresh) it->second = frame(number, first, n);
        return &it->second;
    }
    Result play(const History& h) {
        for (int s = 0; s < 2; s++) { q[s].clear(); pos[s] = 0; free_at[s] = 0; }
        if (cache.size() > 5000) cache.clear();
        d.cfg_ab_hold = uint16_t(h.hold);
        d.rst = 1; d.eval(); for (int i = 0; i < 8; i++) step();
        d.rst = 0; while (!d.o_ready) step();
        for (int i = 0; i < 12; i++) step();
        used.clear(); raw.clear(); cycle = 0; free_at[0] = free_at[1] = 0;
        Result r;
        const unsigned slots = unsigned(h.size.size());
        std::set<u64> due;
        u64 t = 0, n = 1;
        const u64 late[2] = {h.lag < 0 ? u64(-h.lag) : 0, h.lag > 0 ? u64(h.lag) : 0};
        bool open[2] = {false, false};
        for (int s = 0; s < 2; s++) { r.end[s].assign(slots, 0); ends[s] = &r.end[s]; }
        for (unsigned i = 0; i < slots; i++) {
            const unsigned m = h.size[i];
            u64 len = 0;
            for (int s = 0; s < 2; s++) {
                if (s && h.dead_b) continue;
                const char c = h.fate[s][i];
                const auto lie = h.lie[s].find(i);
                const Bytes* f = get(n + (lie == h.lie[s].end() ? 0 : u64(lie->second)), n, m);
                len = (f->size() + 7) / 8;
                if (c == '1' || c == '2' || c == 'r') {
                    if (lie == h.lie[s].end()) for (unsigned j = 0; j < m; j++) due.insert(n + j);
                    r.holes[s] += open[s]; open[s] = false;
                } else if (m) open[s] = true;
                for (int k = 0; k < (c == '.' ? 0 : c == '2' ? 2 : 1); k++) q[s].push_back({f, t + late[s], c == 'x', i});
                if (c == 'r') for (unsigned j = i; j-- > 0;) if (h.fate[s][j] != '.') { u64 first = 1; for (unsigned x = 0; x < j; x++) first += h.size[x]; q[s].push_back({get(first, first, h.size[j]), t + late[s], false, ~0u}); break; }
            }
            t += len + h.gap; n += m;
            if (h.fate[0][i] == '2' || (!h.dead_b && h.fate[1][i] == '2')) t += len + 4;
        }
        for (int k = 0; k < 2; k++) {                                          // two heartbeats, further apart than any wait
            for (int s = 0; s < 2; s++) if (!(s && h.dead_b)) { q[s].push_back({get(n, n, 0), t + late[s], false, ~0u}); r.holes[s] += open[s]; open[s] = false; }
            t += h.hold + 60;
        }
        while (!q[0].empty() || !q[1].empty()) step();
        size_t seen = used.size(); u64 lost = d.cnt_ab_lost;                    // every hole can cost one more cfg_ab_hold, so wait until nothing has happened for longer than that
        for (unsigned i = 0; i < h.hold + 80; i++) { step(); if (used.size() != seen || d.cnt_ab_lost != lost) { seen = used.size(); lost = d.cnt_ab_lost; i = 0; } }
        r.sent = n - 1; r.due = unsigned(due.size()); r.used = used;
        std::set<u64> got; u64 last = 0;
        for (size_t i = 0; i < used.size(); i++) {
            const u64 x = used[i].first;
            r.extra += x <= last || !due.count(x); last = x; got.insert(x);
            const Bytes m = message(x);
            r.altered += !(raw[i][0] == 0 && raw[i][1] == m.size() && std::equal(m.begin(), m.begin() + 36, raw[i].begin() + 2));
        }
        for (u64 x : due) if (!got.count(x)) { r.missing++; r.gone.push_back(x); }
        r.lost = d.cnt_ab_lost; r.gap = d.cnt_gap; r.miss[0] = d.cnt_ab_miss_a; r.miss[1] = d.cnt_ab_miss_b; r.ovf = d.cnt_ovf;
#ifdef OLD
        r.wrong[0] = r.wrong[1] = 0;
#else
        r.wrong[0] = d.cnt_ab_wrong_a; r.wrong[1] = d.cnt_ab_wrong_b;
#endif
        return r;
    }
};

// ---- counts, each with the shortest history that shows it
struct Tally {
    std::map<std::string, u64> n; std::map<std::string, std::string> first; std::map<std::string, size_t> len;
    void add(const std::string& what, const History& h, u64 k = 1) {
        n[what] += k;
        const std::string s = h.str(); size_t cost = 0;                        // few packets that are not simply there on both lines
        for (int l = 0; l < 2; l++) for (char c : h.fate[l]) cost += c != '1';
        cost = cost * 1000 + (h.lie[0].empty() ? 0 : size_t(std::llabs(h.lie[0].begin()->second)));
        if (!first.count(what) || cost < len[what]) { first[what] = s; len[what] = cost; }
    }
    void print() const {
        for (auto& [k, v] : n) { std::printf("COUNT %s=%llu", k.c_str(), (unsigned long long)v); const auto it = first.find(k); if (it != first.end()) std::printf(" | %s", it->second.c_str()); std::printf("\n"); }
    }
};
// P1 and P2: what is wrong with a history without a lie
void check(Tally& t, const History& h, const Result& r, bool twice) {
    t.n["histories"]++; t.n["due"] += r.due; t.n["lost_on_both"] += r.sent - r.due; t.n["holes"] += r.holes[0] + r.holes[1];
    if (r.ovf) { t.add("overflow", h); return; }
    if (r.missing) { t.add("missing_histories", h); t.n["missing_messages"] += r.missing; }
    if (r.extra) t.add("extra", h);
    if (r.altered) t.add("altered", h);
    if (r.used.size() + r.lost != r.sent) t.add("not_accounted", h);
    if ((r.gap != 0) != (r.lost != 0)) t.add("cnt_gap", h);
    if (twice || !NEW_RTL) return;
    if (r.wrong[0] || r.wrong[1]) t.add("wrong_counted", h);
    if (r.miss[0] != r.holes[0] || r.miss[1] != r.holes[1]) t.add("miss_counted", h);
}

const std::vector<std::pair<unsigned, int>> TIMES = {{4, 0}, {4, 20}, {4, -20}, {70, 0}, {70, 20}, {70, -20}};           // gap, lag; cfg_ab_hold is 40

int loss(unsigned P, unsigned size, bool twice, unsigned shard, unsigned shards) {
    Bench b; Tally t; u64 id = 0;
    const unsigned F = twice ? 3 : 2; unsigned all = 1;
    for (unsigned i = 0; i < P; i++) all *= F;
    auto fates = [&](unsigned v) { std::string s; for (unsigned i = 0; i < P; i++, v /= F) s += "1.2"[v % F]; return s; };
    for (unsigned hb = 0; hb < 1u << P; hb++) {
        if (__builtin_popcount(hb) > (twice ? 1 : int(P))) continue;
        for (unsigned fa = 0; fa < all; fa++) for (unsigned fb = 0; fb <= all; fb++) for (auto [gap, lag] : TIMES) {
            if (id++ % shards != shard) continue;
            History h; h.gap = gap; h.lag = lag; h.dead_b = fb == all;
            for (unsigned i = 0; i < P; i++) h.size.push_back(hb >> i & 1 ? 0 : size);
            h.fate[0] = fates(fa); h.fate[1] = h.dead_b ? std::string(P, '.') : fates(fb);
            check(t, h, b.play(h), twice);
        }
    }
    t.print();
    return 0;
}

// Outages of any size: a packet of `big` messages is lost on both lines.  With 128 or more the packet behind it proves nothing about the one in front of it
int wide(unsigned P, unsigned size, unsigned big, unsigned shard, unsigned shards) {
    Bench b; Tally t; u64 id = 0;
    u64 all = 1; for (unsigned i = 0; i < P; i++) all *= 9;                      // heartbeat or ordinary, times lost or not on each line: 8; or big: 1
    for (u64 v = 0; v < all; v++) for (unsigned dead = 0; dead < 2; dead++) {
        History h; h.dead_b = dead; bool twin = false; unsigned bigs = 0; u64 x = v;
        for (unsigned i = 0; i < P; i++, x /= 9) {
            const unsigned c = unsigned(x % 9);
            h.size.push_back(c == 8 ? big : c & 4 ? 0 : size);
            h.fate[0] += c != 8 && c & 1 ? '1' : '.'; h.fate[1] += c != 8 && c & 2 ? '1' : '.';
            twin |= dead && c != 8 && c & 2; bigs += c == 8;
        }
        if (twin || !bigs) continue;                                              // a dead line B has only one history, and without a big one it is `loss`
        for (auto [gap, lag] : TIMES) {
            if (id++ % shards != shard) continue;
            h.gap = gap; h.lag = lag;
            t.n["big_losses"] += bigs;
            check(t, h, b.play(h), false);
        }
    }
    t.print();
    return 0;
}

int lie(unsigned P, unsigned size, bool b_loses, unsigned shard, unsigned shards) {
    Bench b; Tally t; u64 id = 0;
    for (unsigned hb = 0; hb < 1u << P; hb++) for (unsigned fa = 0; fa < 1u << P; fa++) for (unsigned p = 0; p < P; p++) {
        if (!(fa >> p & 1)) continue;
        std::vector<unsigned> sizes; for (unsigned i = 0; i < P; i++) sizes.push_back(hb >> i & 1 ? 0 : size);
        u64 n = 1; for (unsigned i = 0; i < p; i++) n += sizes[i];
        for (i64 k = -8; k <= i64(P * size + 2); k++) {
            if (!k || i64(n) + k < 1) continue;
            for (unsigned lb = b_loses ? 0 : P; lb < (b_loses ? P : P + 1); lb++) for (auto [gap, lag] : TIMES) {
                if (id++ % shards != shard) continue;
                History h; h.gap = gap; h.lag = lag; h.size = sizes;
                for (unsigned i = 0; i < P; i++) { h.fate[0] += fa >> i & 1 ? '1' : '.'; h.fate[1] += i == lb ? '.' : '1'; }
                h.lie[0][p] = k;
                const Result r = b.play(h);
                t.n["histories"]++;
                // too high: the next packet that line A brings (or its closing heartbeat) starts at the end of the lie or behind it, because line A has lost at least k messages right behind.
                // too low: the number still is not in front of what line A has brought, because it has lost at least -k messages right in front
                u64 behind = 0, front = 0;
                for (unsigned i = p + 1; i < P && !(fa >> i & 1); i++) behind += sizes[i];
                for (unsigned i = p; i-- > 0 && !(fa >> i & 1);) front += sizes[i];
                const bool high = sizes[p] && k > 0 && behind >= u64(k), low = sizes[p] && k < 0 && front >= u64(-k), confirmed = high || low;
                const bool harm = r.missing || r.extra || r.altered;
                if (r.ovf) t.add("overflow", h);
                t.n["confirmed"] += confirmed;
                if (harm) {
                    t.add("harm", h); t.n["missing_messages"] += r.missing; t.n["extra_messages"] += r.extra;
                    if (!r.lost && !r.gap) t.add("harm_and_no_counter_of_losses", h);
                    if (!r.wrong[0]) t.add("harm_and_no_cnt_ab_wrong", h);
                    t.add(high ? "harm_too_high_and_a_loss_behind" : low ? "harm_too_low_and_a_loss_in_front" : "harm_of_another_kind", h);
                } else if (confirmed) t.add("confirmed_without_harm", h);
            }
        }
    }
    t.print();
    return 0;
}

// Two packets of line A in a row, each with one flipped bit in its number; line B is perfect, and the pauses are longer than cfg_ab_hold.  64 x 64 histories
int bits(unsigned shard, unsigned shards) {
    Bench b; Tally t;
    for (unsigned v = shard; v < 64 * 64; v += shards) {
        History h; h.gap = 70; h.lag = 20; h.size.assign(8, 2); h.fate[0] = h.fate[1] = "11111111";
        h.lie[0][3] = i64((7ull ^ 1ull << v % 64) - 7); h.lie[0][4] = i64((9ull ^ 1ull << v / 64) - 9);
        if (!(7ull ^ 1ull << v % 64) || !(9ull ^ 1ull << v / 64)) continue;       // number 0 does not exist
        const Result r = b.play(h);
        t.n["histories"]++;
        if (r.missing || r.extra || r.altered) t.add("harm", h);
        if (r.missing) { t.add("missing_histories", h); t.n["missing_messages"] += r.missing; }
        if (r.missing && r.gone.back() == r.sent) t.add("silent_until_a_reset", h);      // the last message is missing: nothing of line B counts any more
    }
    t.print();
    return 0;
}

// Two wrong numbers in a row.  Line A alone cannot see through two kinds of them: the second number starts 0 to 127 behind the end of the first packet, as if some had been lost in between
// (harm_they_fit), or says exactly where the line had got to, as if only the first one had been wrong (harm_goes_on).  Everything else is harm_otherwise
int two(unsigned shard, unsigned shards) {
    Bench b; Tally t; u64 id = 0;
    std::vector<i64> K; for (i64 k = -6; k <= 8; k++) if (k) K.push_back(k);
    for (i64 k : {60, 126, 127, 128, 129, 132, 256, 1000, 5000}) K.push_back(k);
    for (int e : {32, 40, 62, 63}) K.push_back(i64((1ull << e) + (e == 63 ? 5 : 0)));
    K.push_back(i64(1) << 41);
    for (i64 k1 : K) for (i64 k2 : K) for (unsigned s1 : {0u, 2u, 3u}) for (unsigned s2 : {0u, 2u, 3u}) for (auto [gap, lag] : TIMES) {
        if (id++ % shards != shard) continue;
        History h; h.gap = gap; h.lag = lag; h.size.assign(9, 2); h.size[3] = s1; h.size[4] = s2; h.fate[0] = h.fate[1] = "111111111";
        h.lie[0][3] = k1; h.lie[0][4] = k2;
        const u64 one = 7 + u64(k1), other = 7 + s1 + u64(k2), behind = other - (one + s1);
        const Result r = b.play(h);
        t.n["histories"]++;
        if (r.ovf) t.add("overflow", h);
        if (!r.missing && !r.extra && !r.altered) continue;
        t.add("harm", h);
        t.add(other == 7 ? "harm_goes_on" : behind < 128 && !(one >> 63) && !(other >> 63) ? "harm_they_fit" : "harm_otherwise", h);
    }
    t.print();
    return 0;
}

int random_histories(u64 seed, unsigned count, bool twice) {
    std::mt19937_64 rng(seed); auto below = [&](u64 n) { return unsigned(rng() % n); };
    Bench b; Tally t;
    for (unsigned c = 0; c < count; c++) {
        History h; h.hold = 260; h.gap = 4 + below(below(3) ? 60 : 400); h.lag = int(below(401)) - 200; h.dead_b = below(20) == 0;
        const unsigned rate = 2 + below(20); unsigned left[2] = {0, 0};
        for (int i = 0; i < 40; i++) {
            h.size.push_back(below(6) == 0 ? 0 : 1 + below(below(4) ? 4 : 30));
            for (int s = 0; s < 2; s++) {
                if (!left[s] && below(rate) == 0) left[s] = 1 + below(4);
                h.fate[s] += left[s] ? (left[s]--, '.') : below(30) == 0 ? 'x' : twice && below(8) == 0 ? '2' : '1';
            }
        }
        if (h.dead_b) h.fate[1] = std::string(40, '.');
        check(t, h, b.play(h), twice);
    }
    t.print();
    return 0;
}

// Line B is perfect.  Line A loses bursts of packets and lies again and again, but never next to a loss, and two honest packets follow every lie: nothing may confirm it.  40 packets each
int liar(u64 seed, unsigned count) {
    std::mt19937_64 rng(seed); auto below = [&](u64 n) { return unsigned(rng() % n); };
    Bench b; Tally t;
    for (unsigned c = 0; c < count; c++) {
        History h; h.hold = 260; h.gap = 4 + below(below(3) ? 60 : 400); h.lag = int(below(401)) - 200; h.fate[1] = std::string(40, '1');
        const unsigned rate = 4 + below(12); unsigned left = 0, honest = 0, quiet = 0; u64 n = 1;      // honest: packets that still have to come intact; quiet: intact ones since the last loss
        for (unsigned i = 0; i < 40; i++) {
            const bool may = !left && !honest && quiet >= 2 && i < 37 && below(3) == 0;
            h.size.push_back(may || honest ? 1 + below(4) : below(6) == 0 ? 0 : 1 + below(4));
            if (may) {
                const i64 k = below(3) ? 1 + i64(below(below(2) ? 8 : 300)) : -i64(1 + below(30));
                if (i64(n) + k >= 1) { h.lie[0][i] = k; honest = 2; t.n["lies"]++; }
                h.fate[0] += '1'; quiet++;
            } else {
                if (!left && !honest && below(rate) == 0) left = 1 + below(4);
                if (left) { left--; quiet = 0; h.fate[0] += '.'; } else { quiet++; honest -= honest != 0; h.fate[0] += '1'; }
            }
            n += h.size.back();
        }
        const Result r = b.play(h);
        t.n["histories"]++; if (r.ovf) t.add("overflow", h);
        if (r.missing || r.extra || r.altered) t.add("harm", h);
        if (r.wrong[0] > h.lie[0].size() || r.wrong[1]) t.add("wrong_counted", h);        // fewer is right: a number far too low looks like a repeat
    }
    t.print();
    return 0;
}

int play(int argc, char** argv) {
    History h; h.hold = unsigned(std::atoi(argv[2])); h.gap = unsigned(std::atoi(argv[3])); h.lag = std::atoi(argv[4]);
    for (char* p = argv[5]; *p;) { h.size.push_back(unsigned(std::strtoul(p, &p, 10))); if (*p == ',') p++; }
    h.fate[0] = argv[6]; h.dead_b = !std::strcmp(argv[7], "dead"); h.fate[1] = h.dead_b ? std::string(h.size.size(), '.') : argv[7];
    for (int i = 8; i < argc; i++) { char l; unsigned p; long long k; if (std::sscanf(argv[i], "%c:%u:%lld", &l, &p, &k) != 3) return 2; h.lie[l == 'B'][p] = k; }
    if (h.fate[0].size() != h.size.size() || h.fate[1].size() != h.size.size()) { std::fprintf(stderr, "sizes, A and B differ in length\n"); return 2; }
    Bench b; const Result r = b.play(h);
    std::printf("sent=%llu due=%u used=%zu missing=%u extra=%u altered=%u cnt_ab_lost=%llu cnt_gap=%u miss_a=%u miss_b=%u wrong_a=%u wrong_b=%u cnt_ovf=%u holes_a=%u holes_b=%u\n", (unsigned long long)r.sent, r.due, r.used.size(), r.missing, r.extra,
                r.altered, (unsigned long long)r.lost, r.gap, r.miss[0], r.miss[1], r.wrong[0], r.wrong[1], r.ovf, r.holes[0], r.holes[1]);
    std::printf("USED"); for (auto [n, c] : r.used) std::printf(" %llu@%llu", (unsigned long long)n, (unsigned long long)c);
    std::printf("\nGONE"); for (u64 n : r.gone) std::printf(" %llu", (unsigned long long)n);
    for (int s = 0; s < 2; s++) { std::printf("\nEND_%c", "AB"[s]); for (u64 c : r.end[s]) std::printf(" %llu", (unsigned long long)c); }
    std::printf("\n");
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string what = argc > 1 ? argv[1] : "";
    auto n = [&](int i) { return i < argc ? std::strtoull(argv[i], nullptr, 10) : 0ull; };
    if (what == "loss" && argc == 7) return loss(unsigned(n(2)), unsigned(n(3)), n(4), unsigned(n(5)), unsigned(n(6)));
    if (what == "wide" && argc == 7) return wide(unsigned(n(2)), unsigned(n(3)), unsigned(n(4)), unsigned(n(5)), unsigned(n(6)));
    if (what == "lie" && argc == 7) return lie(unsigned(n(2)), unsigned(n(3)), n(4), unsigned(n(5)), unsigned(n(6)));
    if (what == "liar" && argc == 4) return liar(n(2), unsigned(n(3)));
    if (what == "bits" && argc == 4) return bits(unsigned(n(2)), unsigned(n(3)));
    if (what == "two" && argc == 4) return two(unsigned(n(2)), unsigned(n(3)));
    if (what == "random" && argc == 5) return random_histories(n(2), unsigned(n(3)), n(4));
    if (what == "play" && argc >= 8) return play(argc, argv);
    std::fprintf(stderr, "see the head of witness.cpp\n");
    return 2;
}
