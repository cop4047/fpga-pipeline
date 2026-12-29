// Which packets of one receive line are believed?  The framer (WITNESS = 1) and mdp_ab_trust alone, against a reference that is written from the text of the rule: test_verdict.py has the promises.
//
//   rule   <packets> <numbers> <shard> <shards>          every history: each packet starts at 1 .. <numbers> or at 2^63, and has 0, 1 or 2 messages.  RTL and reference are compared behind every packet
//   random <seed> <histories>                            histories of 12 packets of up to 40 messages, numbers near the edges of the rule, gaps of 0 to 6 cycles
//   truth  <packets> <big> <wrong> <late> <shard> <shards>   the feed has packets of 2 messages; each one arrives, is lost, or is lost with <big> messages.  <wrong> (0 to 2) of those that arrive say a wrong number,
//                                                        and with <late> = 1 one packet arrives one place later.  No reference: what is wrong is known.  One line per history with a bad verdict
//   play   <start:messages> ...                          one history in full
#include "Vwrap.h"
#include "Vwrap___024root.h"
#include "verilated.h"
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <memory>
#include <optional>
#include <random>
#include <string>
#include <vector>
using u64 = uint64_t; using i64 = int64_t;
#ifndef FARW
#define FARW 7
#endif
namespace {
constexpr u64 FAR = u64(1) << FARW, WILD = u64(1) << 63;
constexpr int TAGS = 7;

struct Packet { u64 start; unsigned n; };
// STRICT: messages that came in between are counted without a limit, as docs/ITCH50.md says.  Else up to 2^FAR_W, as the comment in the RTL says
const bool STRICT = std::getenv("STRICT") != nullptr;
u64 repeats_counted = 0;                                                       // packets without anything new, or heartbeats, that the RTL reports as "not used" (cnt_ab_wrong)
enum Verdict : uint8_t { NONE, SURE, OPEN, RIGHT, WRONG, DROPPED };            // NONE: nothing in it was new
const char* const NAME[] = {"-", "sure", "open", "right", "wrong", "dropped"};

// ------------------------------------------------------------------ the rule, from docs/ITCH50.md (version of the fix of findings 40 to 44) and the head of "sequence tracking" in mdp_itch_frame.sv
struct Rule {
    struct Doubt { int id; u64 end; bool partial; u64 since; };                // id -1: a heartbeat that says there are messages up to `end`
    u64 at = 1;                                                                // the line has got to here
    std::optional<Doubt> newest;
    std::vector<int> waiting; u64 wait_end = 0, wait_since = 0;                // packets that were put off; the end of the last one; messages since then
    bool front = false;                                                        // the packet in doubt stands in front of that end: it is right, or those that wait are
    int tags = 0;
    std::vector<Verdict> verdict; std::vector<u64> used;                       // of the last packet: the numbers of the messages that are handed over
    bool say = false, again = false;

    void all(Verdict v) { for (int i : waiting) verdict[i] = v; waiting.clear(); }
    void step(Packet p) {
        const int id = int(verdict.size()); verdict.push_back(NONE); used.clear(); say = again = false;
        if (p.start >= WILD) {                                                 // never right, decides nothing; its messages have been here
            if (p.n) verdict[id] = DROPPED;
            if (newest) newest->since += p.n;
            wait_since += p.n; return;
        }
        const u64 end = p.start + p.n, s = p.start;
        const u64 fresh = std::max(s, at);
        const bool news = end > at && p.n;
        const bool finds_place = tags < TAGS, sure = (s == at && waiting.empty()) || (newest && s == newest->end && !newest->since) || (!waiting.empty() && s == wait_end && !wait_since);
        if (s < at && news && !sure && !finds_place) { verdict[id] = DROPPED; return; }    // not used, and it shows no hole either
        if (s < at && !news) return;                                           // a repeat without anything new says nothing
        // how a packet stands to an end: in front of it (or closer than there have been messages since), exactly there, close behind, or too far behind to prove anything
        enum { FRONT, EXACT, NEAR, BEYOND };
        auto stands = [&](u64 e, u64 since) { return s < e || s - e < (STRICT ? since : std::min(since, FAR)) ? FRONT : s == e ? EXACT : s - e < FAR ? NEAR : BEYOND; };
        const int to_new = newest ? stands(newest->end, newest->since) : BEYOND, to_wait = waiting.empty() ? BEYOND : stands(wait_end, wait_since);
        const bool here = s == at && waiting.empty();                          // where the line has got to.  That place in front of its outages is no such place while packets wait
        if (!here && to_wait != EXACT && newest && newest->id < 0 && !p.n && to_new == EXACT) {    // the same heartbeat again.  If it fits those that wait as well, nobody is wrong: see below
            say = again = true;
            if (!waiting.empty() && !front) at = wait_end;
            all(front ? WRONG : RIGHT); front = false; return;
        }
        if (here || to_new == EXACT || to_wait == EXACT) {                     // the line goes on
            if (newest && newest->id >= 0) verdict[newest->id] = to_new == EXACT ? RIGHT : WRONG;
            all(to_wait == EXACT || !front ? RIGHT : WRONG);
            newest.reset(); front = false;
            if (p.n) verdict[id] = SURE;
            for (u64 x = s; x < end; x++) used.push_back(x);
            at = end; return;
        }
        // in doubt
        const bool partial = s < at || (newest && to_new == FRONT) || (!waiting.empty() && to_wait == FRONT);
        if (news) { verdict[id] = finds_place ? OPEN : DROPPED; if (finds_place) { tags++; for (u64 x = fresh; x < end; x++) used.push_back(x); } }
        const u64 brought = end - fresh;
        if (newest && to_new != FRONT && !newest->partial && !partial) {
            if (to_new == NEAR) {
                if (newest->id >= 0) { verdict[newest->id] = RIGHT; at = newest->end; } else if (!waiting.empty()) at = wait_end;
                all(RIGHT);
            } else if (newest->id >= 0) {                                      // put off
                waiting.push_back(newest->id); wait_end = newest->end; wait_since = newest->since + brought;
            } else wait_since += brought;
        } else if (!waiting.empty() && to_wait == FRONT && !front) {           // it contradicts all that wait: nothing is decided, the newest one waits with them
            if (newest->id >= 0) { waiting.push_back(newest->id); wait_end = newest->end; wait_since = newest->since; }
            front = true;
        } else {
            if (newest && newest->id >= 0) verdict[newest->id] = WRONG;
            if (newest && (front ? to_wait : to_new) != FRONT) wait_since += brought;      // not for a repeat
            if (!waiting.empty() && to_wait != FRONT) front = false;
            if (!waiting.empty() && to_wait == NEAR) { at = wait_end; all(RIGHT); }
        }
        newest = Doubt{news && finds_place ? id : -1, end, partial, 0};
        say = newest->id < 0;
    }
};

// ------------------------------------------------------------------ the RTL
struct Line {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext}; std::unique_ptr<Vwrap> t{new Vwrap{ctx.get()}};
    struct Seen { std::vector<u64> num; int tag = -1; bool drop = false, say = false, again = false; u64 said = 0; };
    std::vector<Seen> seen; int ends = 0;                                      // packets whose last beat is through; events come behind it
    u64 cycles = 0;
    void tick() {
        t->clk = 0; t->eval(); t->clk = 1; t->eval(); cycles++;
        if (t->m_valid && !seen.empty()) { Seen& s = seen.back(); s.num.push_back(t->m_num); if (t->m_doubt) s.tag = t->tag; }
        if (t->w_drop || t->w_say) { Seen& s = seen[size_t(ends - 1)]; s.drop |= t->w_drop; if (t->w_say) { s.say = true; s.again = t->w_rep; s.said = t->w_num; } }
    }
    void idle(int n) { t->valid = 0; t->last = 0; while (n--) tick(); }
    void reset() { t->rst = 1; t->user = 0; t->d = 0; t->keep = 0xFF; idle(3); t->rst = 0; idle(1); seen.clear(); ends = 0; }
    void send(Packet p) {
        uint8_t b[62 + 14 * 128] = {}; const unsigned len = 62 + 14 * p.n;
        b[12] = 8; b[14] = 0x45; b[23] = 17; b[36] = 26477 >> 8; b[37] = 26477 & 255; std::memcpy(b + 42, "VERDICT001", 10);
        for (int i = 0; i < 8; i++) b[52 + i] = uint8_t(p.start >> (56 - 8 * i));
        b[60] = uint8_t(p.n >> 8); b[61] = uint8_t(p.n);
        for (unsigned i = 0; i < p.n; i++) { b[62 + 14 * i + 1] = 12; b[62 + 14 * i + 2] = 'S'; }
        for (unsigned o = 0; o < len; o += 8) {
            if (o == 0) seen.emplace_back();
            u64 w; std::memcpy(&w, b + o, 8); const unsigned k = std::min(8u, len - o);
            t->d = w; t->keep = uint8_t((1u << k) - 1); t->valid = 1; t->last = o + 8 >= len; tick();
        }
        ends++; t->valid = 0; t->last = 0;
    }
    Verdict verdict(size_t i, unsigned n) const {
        const Seen& s = seen[i];
        if (s.drop && n) return DROPPED;
        if (s.num.empty()) return NONE;
        if (s.tag < 0) return SURE;
        return !(t->known >> s.tag & 1) ? OPEN : t->good >> s.tag & 1 ? RIGHT : WRONG;
    }
};

std::string text(const std::vector<Packet>& h) {
    std::string s; for (Packet p : h) { s += (s.empty() ? "" : " ") + (p.start >= WILD ? "w" : std::to_string(p.start)) + ":" + std::to_string(p.n); } return s;
}
// "" or what differs behind the last packet of h
std::string differs(const Line& l, const Rule& r, const std::vector<Packet>& h, size_t from = 0) {
    for (size_t i = from; i < h.size(); i++) if (Verdict a = l.verdict(i, h[i].n), b = r.verdict[i]; a != b && !(a == DROPPED && b == NONE)) return "packet " + std::to_string(i + 1) + " is " + NAME[a] + ", not " + NAME[b];
    const Line::Seen& s = l.seen.back();
    if (s.drop && h.back().start < WILD && r.verdict.back() == NONE) repeats_counted++;
    if (s.num != r.used) return "other messages are handed over";
    if (s.say != r.say || s.again != r.again || (s.say && s.said != h.back().start + h.back().n)) return "the line says something else about messages it has not brought";
    return "";
}

struct Tally {
    std::map<std::string, std::pair<u64, std::string>> bad; u64 steps = 0, verdicts[6] = {}, put_off = 0;
    void add(const std::string& why, const std::vector<Packet>& h) { auto& [n, first] = bad[why]; const std::string s = text(h); if (!n++ || s.size() < first.size()) first = s; }
    int report(const char* what) {
        std::printf("%s steps=%llu", what, (unsigned long long)steps); u64 all = 0; for (auto& b : bad) all += b.second.first;
        for (int i = 1; i < 6; i++) std::printf(" %s=%llu", NAME[i], (unsigned long long)verdicts[i]);
        std::printf(" waiting=%llu repeats_counted=%llu differ=%llu\n", (unsigned long long)put_off, (unsigned long long)repeats_counted, (unsigned long long)all);
        for (auto& [why, x] : bad) std::printf("D %llu | %s | %s\n", (unsigned long long)x.first, why.c_str(), x.second.c_str());
        return 0;
    }
};

// The same difference with fewer packets and fewer messages; every packet is followed by a pause here
std::string first_difference(const std::vector<Packet>& h) {
    static Line l; l.reset(); Rule r; std::vector<Packet> g;
    for (Packet p : h) { g.push_back(p); l.send(p); l.idle(5); r.step(p); if (std::string d = differs(l, r, g); !d.empty()) return d.substr(0, 7) == "packet " ? d.substr(d.find(" is ") + 1) : d; }
    return "";
}
std::vector<Packet> shrink(std::vector<Packet> h, std::string& why) {
    why = first_difference(h);
    if (why.empty()) { why = "only without a pause"; return h; }
    for (bool on = true; on;) {
        on = false;
        for (size_t i = 0; i < h.size(); i++) { auto g = h; g.erase(g.begin() + long(i)); if (first_difference(g) == why) { h = g; on = true; break; } }
        for (size_t i = 0; i < h.size() && !on; i++) for (int k = 0; k < 2 && !on; k++) for (u64 by : {u64(64), u64(16), u64(4), u64(1)}) {
            if (on) break;
            auto g = h; if (k == 0 && g[i].n > by) g[i].n -= unsigned(by); else if (k == 1 && g[i].start > by && g[i].start < WILD) { for (size_t j = i; j < h.size(); j++) if (g[j].start < WILD && g[j].start > by) g[j].start -= by; } else continue;
            if (first_difference(g) == why) { h = g; on = true; }
        }
    }
    return h;
}

// Depth first: the state of the RTL is put back instead of playing the packets in front again
struct Every {
    Line l; Tally t; std::vector<Packet> h; unsigned P, top; u64 shard, shards, id = 0;
    void go(const Rule& r) {
        if (h.size() == P) return;
        std::vector<char> state(sizeof(Vwrap___024root)); std::memcpy(state.data(), static_cast<const void*>(l.t->rootp), state.size()); const auto seen = l.seen; const int ends = l.ends;
        for (u64 s = 1; s <= top + 1; s++) for (unsigned n = 0; n < 3; n++) {
            if (h.size() == 1 && id++ % shards != shard) continue;
            const Packet p{s > top ? WILD : s, n};
            h.push_back(p); l.send(p); l.idle(5);
            Rule q = r; q.step(p);
            if (h.size() > 1 || shard == 0) {
                t.steps++; for (Verdict v : q.verdict) t.verdicts[v]++;
                t.put_off += q.waiting.size() > 0;
            }
            const std::string d = differs(l, q, h);
            if (d.empty()) go(q); else t.add(d, h);
            h.pop_back(); std::memcpy(static_cast<void*>(l.t->rootp), state.data(), state.size()); l.seen = seen; l.ends = ends;
        }
    }
};

int random_histories(u64 seed, u64 count) {
    std::mt19937_64 rng(seed); auto below = [&](u64 n) { return rng() % n; };
    Line l; Tally t;
    for (u64 c = 0; c < count; c++) {
        l.reset(); Rule r; std::vector<Packet> h; std::vector<u64> ends{1};
        for (int i = 0; i < 12; i++) {
            const unsigned n = below(4) == 0 ? 0 : unsigned(1 + below(below(3) ? 4 : 40));
            u64 s;
            if (below(25) == 0) s = WILD + below(3) * 12345;
            else {
                const u64 from = below(3) ? ends.back() : ends[below(ends.size())];                       // near an end that was seen
                const i64 by[] = {0, 0, 0, 1, i64(below(6)), i64(below(2 * FAR)), i64(FAR) - 1, i64(FAR), i64(FAR) + 1, i64(FAR + below(3 * FAR)), -1, -i64(below(8)), -i64(below(2 * FAR))};
                s = u64(std::max<i64>(1, i64(from) + by[below(std::size(by))]));
            }
            const Packet p{s, n}; h.push_back(p); if (s < WILD) ends.push_back(s + n);
            l.send(p); r.step(p);
            const int gap = int(below(7)); l.idle(below(2) ? 5 : gap);
            // with less than 5 cycles behind the packet its verdicts are not through yet: they are compared behind a later one, and in any case at the end
            if (gap >= 5 || i == 11) { l.idle(5); }
            else continue;
            t.steps++; for (Verdict v : r.verdict) t.verdicts[v]++;
            t.put_off += !r.waiting.empty();
            if (!differs(l, r, h).empty()) { std::string why; const auto g = shrink(h, why); t.add(why, g); break; }
        }
    }
    return t.report("random");
}

int truth(unsigned P, unsigned big, unsigned wrong, bool late, u64 shard, u64 shards) {
    Line l; u64 id = 0, histories = 0, believed = 0, killed = 0; unsigned all = 1; for (unsigned i = 0; i < P; i++) all *= 3;
    for (unsigned v = 0; v < all; v++) {
        struct Sent { u64 is; u64 says; }; std::vector<Sent> line; u64 n = 1; unsigned lost = 0;
        for (unsigned i = 0, x = v; i < P; i++, x /= 3) { if (x % 3 == 0) { line.push_back({n, n}); n += 2; } else { n += x % 3 == 1 ? 2 : big; lost++; } }
        const int m = int(line.size()); const u64 top = n + 2 * FAR + 2;
        auto one = [&](std::vector<Sent> h) {
            if (id++ % shards != shard) return;
            h.push_back({n, n}); h.push_back({n + 2, n + 2});                   // two more, right and right behind each other
            l.reset(); std::string s; for (Sent p : h) { l.send({p.says, 2}); l.idle(5); }
            unsigned b = 0, k = 0; std::string verdicts;
            for (size_t i = 0; i < h.size(); i++) {
                const Verdict w = l.verdict(i, 2); const bool lie = h[i].is != h[i].says;
                s += (i ? " " : "") + std::to_string(h[i].is) + (lie ? ">" + std::to_string(h[i].says) : ""); verdicts += "-SORWD"[w];
                b += lie && (w == SURE || w == RIGHT); k += !lie && (w == WRONG || w == DROPPED || w == OPEN);
            }
            histories++; believed += b; killed += k;
            if (b || k) std::printf("H %s | %u | %s | %u %u\n", s.c_str(), lost, verdicts.c_str(), b, k);
        };
        std::vector<std::vector<Sent>> orders;
        if (!late) orders.push_back(line);
        else for (int i = 0; i + 1 < m; i++) { auto o = line; std::swap(o[size_t(i)], o[size_t(i + 1)]); orders.push_back(o); }
        for (auto& o : orders) {
            if (!wrong) { one(o); continue; }
            for (int a = 0; a < m; a++) for (u64 x = 1; x <= top; x++) {
                auto h = o; if (x == h[size_t(a)].is) continue;
                h[size_t(a)].says = x;
                if (wrong == 1) { one(h); continue; }
                for (int b = a + 1; b < m; b++) for (u64 y = 1; y <= top; y++) { auto g = h; if (y != g[size_t(b)].is) { g[size_t(b)].says = y; one(g); } }
            }
        }
    }
    std::printf("truth histories=%llu believed=%llu killed=%llu\n", (unsigned long long)histories, (unsigned long long)believed, (unsigned long long)killed);
    return 0;
}
int play(int argc, char** argv) {
    Line l; l.reset(); Rule r; std::vector<Packet> h;
    for (int i = 2; i < argc; i++) {
        const std::string a = argv[i]; const Packet p{a[0] == 'w' ? WILD : std::strtoull(a.c_str(), nullptr, 10), unsigned(std::atoi(a.c_str() + a.find(':') + 1))};
        h.push_back(p); l.send(p); l.idle(5); r.step(p);
        std::printf("%-8s RTL:", a.c_str()); for (size_t k = 0; k < h.size(); k++) std::printf(" %-7s", NAME[l.verdict(k, h[k].n)]);
        std::printf("\n%-8s rule:", ""); for (Verdict v : r.verdict) std::printf(" %-7s", NAME[v]);
        std::printf("  %s\n", differs(l, r, h).c_str());
    }
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string what = argc > 1 ? argv[1] : ""; auto n = [&](int i) { return std::strtoull(argv[i], nullptr, 10); };
    if (what == "rule" && argc == 6) { Every e; e.P = unsigned(n(2)); e.top = unsigned(n(3)); e.shard = n(4); e.shards = n(5); e.l.reset(); e.go(Rule{}); return e.t.report("rule"); }
    if (what == "random" && argc == 4) return random_histories(n(2), n(3));
    if (what == "truth" && argc == 8) return truth(unsigned(n(2)), unsigned(n(3)), unsigned(n(4)), n(5) != 0, n(6), n(7));
    if (what == "play" && argc > 2) return play(argc, argv);
    std::fprintf(stderr, "see the head of verdict.cpp\n"); return 2;
}
