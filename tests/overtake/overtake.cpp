// Packets that overtake each other on two receive lines, played on the real mdp_itch_top (AB = 1) from a reset: test_overtake.py has the promises.  Driver, frames and messages are those of tests/twins.
//
//   overtake every  <packets> <B perfect> <shard> <shards>     packets of one message (an Add); every set of them in every order on line A, and the same on line B, or line B perfect; six timings
//   overtake random <seed> <histories> <late> <lose>           40 packets of 1 to 6 messages; on each line one packet in <late> is 1 to 3 places late, and one in <lose> starts a burst of 1 to 3 losses (0: none)
//   overtake play   <pitch> <lag> <sizes> <A> <B>              one history, in full.  A, B: numbers of the packets in the order in which they arrive, comma separated ("0": none)
// One line per history:  H <pitch> <lag> <sizes> <A> <B> | missing packets, punctual ones among them (bit i: packet i + 1) | extra altered not_accounted overflow | cnt_ab_wrong_a, _b
// A packet is sent every <pitch> cycles.  It cannot arrive before it was sent, so a late one comes right behind the one that has overtaken it.  Line B is <lag> cycles behind (less than 0: line A is).
#define main twins_main
#include "../twins/twins.cpp"
#undef main

namespace {
constexpr unsigned HOLD = 1000, GAP = 3;                                       // GAP: idle cycles between two frames that are back to back
struct Arrivals { unsigned pitch = 120; int lag = 0; std::vector<unsigned> size; std::vector<unsigned> on[2]; };      // on: packet indices from 0, in the order of their arrival
struct Outcome { u64 missing = 0, punctual = 0, missed_messages = 0; unsigned extra = 0, altered = 0, unaccounted = 0, ovf = 0, wrong[2] = {0, 0}; std::vector<std::pair<u64, u64>> used; u64 lost = 0; unsigned gap = 0; };

std::string list(const std::vector<unsigned>& v, unsigned add) {
    std::string s; for (unsigned x : v) s += (s.empty() ? "" : ",") + std::to_string(x + add);
    return s.empty() ? "0" : s;
}

Outcome play(Bench& b, const Arrivals& a) {
    const size_t P = a.size.size(); History h; h.types = "A";
    b.d.cfg_ab_hold = uint16_t(HOLD); b.junk = 0;
    for (int s = 0; s < 2; s++) { b.q[s].clear(); b.pos[s] = 0; b.ends[s].assign(P, 0); }
    b.d.rst = 1; b.d.eval(); for (int i = 0; i < 8; i++) b.step();
    b.d.rst = 0; while (!b.d.o_ready) b.step();
    for (int i = 0; i < 12; i++) b.step();
    b.used.clear(); b.raw.clear(); b.cycle = 0; b.order = 0;
    std::vector<u64> first(P); u64 n = 1; for (size_t i = 0; i < P; i++) { first[i] = n; n += a.size[i]; }
    u64 brought = 0, punctual = 0, quiet = 0; const u64 behind[2] = {a.lag < 0 ? u64(-a.lag) : 0, a.lag > 0 ? u64(a.lag) : 0};
    for (int s = 0; s < 2; s++) {
        u64 free = 0; int top = -1;
        for (unsigned i : a.on[s]) {
            const Bytes f = b.frame(h, first[i], a.size[i]); const u64 at = std::max(free, i * u64(a.pitch) + behind[s]);
            b.q[s].push_back({f, at, int(i)}); free = at + (f.size() + 7) / 8 + GAP;
            brought |= 1ull << i; if (int(i) > top) { punctual |= 1ull << i; top = int(i); }
        }
        quiet = std::max(quiet, free);
    }
    quiet = std::max(quiet, P * u64(a.pitch)) + 60;
    for (int k = 0; k < 2; k++) for (int s = 0; s < 2; s++) b.q[s].push_back({b.frame(h, n, 0), quiet + behind[s] + unsigned(k) * 200, -1});
    while (!b.q[0].empty() || !b.q[1].empty()) b.step();
    size_t seen = b.used.size(); u64 lost = b.d.cnt_ab_lost;
    for (unsigned i = 0; i < HOLD + 80; i++) { b.step(); if (b.used.size() != seen || b.d.cnt_ab_lost != lost) { seen = b.used.size(); lost = b.d.cnt_ab_lost; i = 0; } }
    Outcome r; std::set<u64> got; u64 last = 0;
    for (size_t i = 0; i < b.used.size(); i++) {
        const u64 x = b.used[i].first; const size_t p = size_t(std::upper_bound(first.begin(), first.end(), x) - first.begin());
        if (x <= last || x >= n || !p || !(brought >> (p - 1) & 1)) { r.extra++; continue; }
        last = x; got.insert(x); const Bytes m = message('A', x);
        r.altered += !(b.raw[i][0] == 0 && b.raw[i][1] == m.size() && std::equal(m.begin(), m.end(), b.raw[i].begin() + 2));
    }
    for (size_t i = 0; i < P; i++) for (u64 x = first[i]; x < first[i] + a.size[i]; x++) if ((brought >> i & 1) && !got.count(x)) { r.missed_messages++; r.missing |= 1ull << i; }
    r.punctual = r.missing & punctual; r.used = b.used; r.lost = b.d.cnt_ab_lost; r.gap = b.d.cnt_gap; r.ovf = b.d.cnt_ovf; r.unaccounted = b.used.size() + r.lost != n - 1;
#ifndef OLD
    r.wrong[0] = b.d.cnt_ab_wrong_a; r.wrong[1] = b.d.cnt_ab_wrong_b;
#endif
    return r;
}
void print(const Arrivals& a, const Outcome& r) {
    std::printf("H %u %d %s %s %s | %llx %llx %llu | %u %u %u %u | %u %u\n", a.pitch, a.lag, list(a.size, 0).c_str(), list(a.on[0], 1).c_str(), list(a.on[1], 1).c_str(), (unsigned long long)r.missing, (unsigned long long)r.punctual,
                (unsigned long long)r.missed_messages, r.extra, r.altered, r.unaccounted, r.ovf, r.wrong[0], r.wrong[1]);
}

void orders(unsigned packets, std::vector<unsigned> now, std::vector<std::vector<unsigned>>& all) {
    all.push_back(now);
    for (unsigned i = 0; i < packets; i++) if (std::find(now.begin(), now.end(), i) == now.end()) { auto v = now; v.push_back(i); orders(packets, v, all); }
}
int every_order(unsigned packets, bool perfect, unsigned shard, unsigned shards) {
    std::vector<std::vector<unsigned>> all, b_all; orders(packets, {}, all);
    std::vector<unsigned> straight; for (unsigned i = 0; i < packets; i++) straight.push_back(i);
    if (perfect) b_all = {straight}; else b_all = all;
    Bench b; unsigned id = 0;
    for (const auto& x : all) for (const auto& y : b_all) for (unsigned pitch : {20u, 120u}) for (int lag : {0, 25, -25}) {
        if (id++ % shards != shard) continue;
        Arrivals a; a.pitch = pitch; a.lag = lag; a.size.assign(packets, 1); a.on[0] = x; a.on[1] = y;
        print(a, play(b, a));
    }
    return 0;
}
int random_orders(u64 seed, unsigned count, unsigned late, unsigned lose) {
    std::mt19937_64 rng(seed); auto below = [&](u64 n) { return unsigned(rng() % n); };
    Bench b; constexpr unsigned P = 40;
    for (unsigned c = 0; c < count; c++) {
        Arrivals a; a.pitch = 60 + below(80); a.lag = int(below(61)) - 30;
        for (unsigned i = 0; i < P; i++) a.size.push_back(1 + below(6));
        for (auto& on : a.on) {
            std::vector<std::pair<unsigned, unsigned>> at; unsigned left = 0;  // place, packet
            for (unsigned i = 0; i < P; i++) {
                if (!left && lose && below(lose) == 0) left = 1 + below(3);
                const unsigned place = 2 * i + (late && below(late) == 0 ? 2 * (1 + below(3)) + 1 : 0);
                if (left) left--; else at.push_back({place, i});
            }
            std::sort(at.begin(), at.end()); for (auto [p, i] : at) on.push_back(i);
        }
        print(a, play(b, a));
    }
    return 0;
}
std::vector<unsigned> numbers(const char* p, unsigned less) {
    std::vector<unsigned> v; if (!std::strcmp(p, "0")) return v;
    for (char* e; *p; p = *e == ',' ? e + 1 : e) { v.push_back(unsigned(std::strtoul(p, &e, 10)) - less); if (e == p) std::exit(2); }
    return v;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string what = argc > 1 ? argv[1] : ""; auto n = [&](int i) { return std::strtoull(argv[i], nullptr, 10); };
    if (what == "every" && argc == 6) return every_order(unsigned(n(2)), n(3), unsigned(n(4)), unsigned(n(5)));
    if (what == "random" && argc == 6) return random_orders(n(2), unsigned(n(3)), unsigned(n(4)), unsigned(n(5)));
    if (what == "play" && argc == 7) {
        Arrivals a; a.pitch = unsigned(n(2)); a.lag = std::atoi(argv[3]); a.size = numbers(argv[4], 0); a.on[0] = numbers(argv[5], 1); a.on[1] = numbers(argv[6], 1);
        for (auto& on : a.on) for (unsigned i : on) if (i >= a.size.size()) { std::fprintf(stderr, "no such packet\n"); return 2; }
        Bench b; const Outcome r = play(b, a); print(a, r);
        std::printf("USED"); for (auto [x, c] : r.used) std::printf(" %llu@%llu", (unsigned long long)x, (unsigned long long)c);
        std::printf("\ncnt_gap=%u cnt_ab_lost=%llu cnt_ab_wrong_a=%u cnt_ab_wrong_b=%u\n", r.gap, (unsigned long long)r.lost, r.wrong[0], r.wrong[1]);
        return 0;
    }
    std::fprintf(stderr, "see the head of overtake.cpp\n"); return 2;
}
