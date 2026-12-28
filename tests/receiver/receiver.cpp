// The receiver of the exchange's answers (rtl/mdp_ouch_rx.sv) alone, against a receiver written from what docs/ITCH50.md ("Answers of the exchange") and the port list promise.
// Lengths and offsets of the messages are those of ../answers/answers.cpp, which come from Nasdaq's "O*U*C*H Version 4.2", section 3, and "UFO (UDP for Orders) Version 1.0", section 2; the documents were not opened again.
//
//   receiver random <seed> <frames>    an exchange, a line that loses, repeats, delays, cuts, damages and renumbers, a host that asks again, resets at any cycle, readers of any pace
//   receiver shapes <part> <parts>     every type in every lane, every length around the limits, cut after every byte, a reset in every cycle, every header bit flipped
//   receiver seq <depth> <part> <parts>  every sequence of <depth> packets out of 17 about messages 1 to 4, without a pause
//   receiver late <case>               the exchange says 1, a heartbeat, 2.  What arrives: 0: 2, 1, heartbeat | 1: 2, 1 | 2: 2, heartbeat | 3: 1, heartbeat, 2 | 4: as 0, then the next heartbeat | 5: as 0, then 2 again
//   receiver truth <depth> <part> <parts> <wrong>   every sequence of <depth> packets about messages 1 to 3, with one wrong number at any place if <wrong> is 1.  `gap` against what the exchange has really sent, not against the rule
//   receiver before <case>             a wrong number, something that speaks against it, and only then a loss and one late heartbeat: the cases are at do_before
// The last line is RESULT with what was counted.  Exit code 1: a difference, printed.
#include <algorithm>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <random>
#include <string>
#include <vector>

#include "Vmdp_ouch_rx.h"
#include "verilated.h"

namespace {
using Bytes = std::vector<uint8_t>;
using u64 = uint64_t;
using ull = unsigned long long;
constexpr unsigned FITS = N_FITS;                                                 // so many packets that were used speak as loud against a number as a heartbeat
constexpr size_t PLACES = 64;                                                    // records that wait, 2^AW
constexpr int SETTLE = 6;                                                        // cycles after the last beat of a frame until everything about it has to be at the ports
enum { ACC, DEAD, EXE, CXL, REJ, BRK, ERR };

std::string now;                                                                 // what is being tried, for the message
[[noreturn]] void die(const char* f, ...) { va_list a; va_start(a, f); std::printf("DIFFERENCE %s: ", now.c_str()); std::vprintf(f, a); std::printf("\n"); std::exit(1); }
void put(Bytes& b, u64 v, int n) { while (n--) b.push_back(uint8_t(v >> 8 * n)); }
void text(Bytes& b, const std::string& s) { b.insert(b.end(), s.begin(), s.end()); }
u64 get(const Bytes& b, size_t at, int n) { u64 v = 0; while (n--) v = v << 8 | b[at++]; return v; }

constexpr uint32_t ME = 0x0A000002, EX = 0x0A000003;
constexpr unsigned MYPORT = 4000, EXPORT = 5000;
Bytes frame(const Bytes& body) {
    Bytes f(12, 1);
    put(f, 0x0800, 2); put(f, 0x4500, 2); put(f, 28 + body.size(), 2); put(f, 0, 4); put(f, 0x4011, 2); put(f, 0, 2); put(f, EX, 4); put(f, ME, 4);
    put(f, EXPORT, 2); put(f, MYPORT, 2); put(f, 8 + body.size(), 2); put(f, 0, 2); f.insert(f.end(), body.begin(), body.end());
    while (f.size() < 60) f.push_back(0);
    return f;
}
Bytes data(uint32_t number, const std::vector<Bytes>& ms, int count = -1) {
    Bytes b; b.push_back('S'); put(b, number, 4); put(b, count < 0 ? ms.size() : u64(count), 2);
    for (const Bytes& m : ms) { put(b, m.size(), 2); b.insert(b.end(), m.begin(), m.end()); }
    return frame(b);
}
Bytes heart(uint32_t next) { return data(next, {}); }
Bytes ending(uint32_t said) { Bytes b; b.push_back('E'); put(b, said, 4); return frame(b); }     // number of messages sent

// ---- the messages, by the tables of the OUCH document: length; the token is in bytes 9 to 22, the shares of A are in 24 to 27, those of the others in 23 to 26, the order state of A is byte 64
const std::map<char, size_t> LEN = {{'A', 66}, {'E', 40}, {'G', 45}, {'C', 28}, {'D', 38}, {'J', 24}, {'B', 32}};
const std::map<char, size_t> QUIET = {{'S', 10}, {'U', 80}, {'M', 28}, {'T', 36}, {'P', 23}, {'I', 23}};

struct Rec { int kind; bool ours, old; uint32_t id, shares; bool has_id, has_shares; };

struct Ref {                                                                     // what the documents say
    std::string prefix = "DAY-1 ";
    u64 next = 1, seen = 1;
    bool heard = false; unsigned fits = 0;                                       // since the highest number: a heartbeat has said `next`; packets with messages that were used
    u64 by_heart = 0, by_use = 0;                                                // gaps taken back because of the one and of the other
    u64 pkt = 0, ahead = 0, bad = 0, msg = 0;
    u64 top = 1;                                                                 // highest number any intact packet has spoken of, never taken back: only for counting
    std::deque<Rec> out;
    struct Parsed { bool mine = false, ok = false; u64 start = 0, count = 0; std::vector<std::pair<size_t, size_t>> ms; };

    static Parsed parse(const Bytes& f, bool damaged) {
        Parsed p;
        if (f.size() < 57) return p;                                             // no Ethernet frame is that short: the rest of a cut one
        p.mine = get(f, 12, 2) == 0x0800 && f[14] == 0x45 && (get(f, 20, 2) & 0x3FFF) == 0 && f[23] == 17 && get(f, 26, 4) == EX && get(f, 30, 4) == ME && get(f, 34, 2) == EXPORT && get(f, 36, 2) == MYPORT &&
                 (f[42] == 'S' || f[42] == 'E');
        if (!p.mine || damaged) return p;
        p.start = get(f, 43, 4) + (f[42] == 'E');
        p.count = f[42] == 'S' ? get(f, 47, 2) : 0;
        size_t at = 49;
        for (u64 i = 0; i < p.count; i++) {
            if (at + 2 > f.size()) return p;
            const size_t n = get(f, at, 2);
            if (n < 10 || n > 1465 || at + 2 + n > f.size()) return p;
            p.ms.push_back({at + 2, n}); at += 2 + n;
        }
        p.ok = true;
        return p;
    }
    bool record(const Bytes& f, size_t at, size_t n, Rec& r) const {
        const char t = char(f[at]);
        const auto l = LEN.find(t);
        if (l == LEN.end()) return false;
        const bool right = n == l->second;
        r = {ERR, false, false, 0, 0, false, false};
        if (right) r.kind = t == 'A' ? (f[at + 64] == 'D' ? DEAD : ACC) : t == 'E' || t == 'G' ? EXE : t == 'C' || t == 'D' ? CXL : t == 'J' ? REJ : BRK;
        if (n >= 23) {
            bool hex = true; u64 id = 0;
            for (size_t i = 15; i < 23; i++) { const char* q = std::strchr("0123456789ABCDEF", f[at + i]); if (!f[at + i] || !q) hex = false; else id = id << 4 | u64(q - "0123456789ABCDEF"); }
            const std::string p(f.begin() + long(at) + 9, f.begin() + long(at) + 15);
            r.ours = hex && p == prefix;
            r.old = hex && !r.ours && p.substr(0, 4) == prefix.substr(0, 4);
            r.id = uint32_t(id); r.has_id = r.ours;
        }
        if (right && (r.kind == ACC || r.kind == DEAD || r.kind == EXE || r.kind == CXL)) { r.shares = uint32_t(get(f, at + (t == 'A' ? 24 : 23), 4)); r.has_shares = true; }
        return true;
    }
    std::vector<Rec> fresh(const Bytes& f, const Parsed& p) const {
        std::vector<Rec> v; Rec r;
        if (p.ok && p.start <= next) for (u64 i = next - p.start; i < p.ms.size(); i++) if (record(f, p.ms[i].first, p.ms[i].second, r)) v.push_back(r);
        return v;
    }
    void take(const Parsed& p, const std::vector<Rec>& rs) {                     // an intact packet for which there was room
        const u64 far = p.start + p.count;
        top = std::max(top, far);
        u64 used = 0; bool says = false;
        if (p.start > next) ahead++;
        else { pkt++; used = far > next ? far - next : 0; says = !p.count && p.start == next; }
        next += used; msg += used;
        out.insert(out.end(), rs.begin(), rs.end());
        if (far > seen) { seen = far; heard = false; fits = 0; return; }
        if (says && seen > next && (heard || fits >= FITS)) { seen = next; (heard ? by_heart : by_use)++; }
        heard |= says; fits += used != 0;
    }
    bool gap() const { return seen > next; }
};

struct Bench {
    VerilatedContext ctx;
    Vmdp_ouch_rx d{&ctx};
    std::mt19937_64 rng;
    Ref ref;
    u64 cycle = 0, last_end = 0, was = 1, pkt = 0, ahead = 0, bad = 0, msg = 0, popped = 0, tight = 0, full = 0, checked = 0;
    bool rule = true;                                                            // compare `gap` with the rule of docs/ITCH50.md
    int pace = 0, wait = 0;                                                      // the reader: 0 always, n > 0 one in n cycles, -1 at random, -2 not at all
    Bytes cur; size_t before = 0; bool open = false;                             // records that waited when the frame began
    bool unsure = false; Ref::Parsed up; std::vector<Rec> ur;                    // whether there was room depends on the cycle: the design says

    static VerilatedContext* seeded(VerilatedContext* c, u64 s) { c->randReset(2); c->randSeed(int(s & 0x7FFFFFFF) | 1); return c; }
    explicit Bench(u64 seed) : d{seeded(&ctx, seed)}, rng(seed) {
        d.cfg_my_ip = ME; d.cfg_ex_ip = EX; d.cfg_my_port = MYPORT; d.cfg_ex_port = EXPORT; d.clk = 0;
        reset(1, "DAY-1 ", 3);
    }
    bool want_read() {
        if (pace == 0) return true;
        if (pace == -1) return rng() & 1;
        if (pace == -2) return false;
        if (wait) { wait--; return false; }
        return true;
    }
    void settle() { ref.take(up, ur); unsure = false; if (open) before += ur.size(); }      // the next frame may have begun already
    void look() {                                                                // in front of the edge
        const u64 since = cycle - last_end;
        pkt += d.ev_pkt; ahead += d.ev_ahead; bad += d.ev_bad; msg += d.ev_msg;
        if (unsure && (d.ev_pkt || d.ev_bad)) { if (d.ev_pkt) settle(); else { ref.bad++; full++; unsure = false; } }
        if (d.o_valid && d.o_rd) {
            if (unsure && ref.out.empty()) settle();         // the first record comes with the verdict, a cycle in front of the event: then all of the packet has to count
            if (ref.out.empty()) die("cycle %llu: a record that nobody has sent, or before its frame is judged: kind %d id %08X", (ull)cycle, int(d.o_kind), d.o_id);
            const Rec r = ref.out.front(); ref.out.pop_front(); popped++;
            if (r.kind != d.o_kind || r.ours != bool(d.o_ours) || r.old != bool(d.o_old) || (r.has_id && r.id != d.o_id) || (r.has_shares && r.shares != d.o_shares))
                die("cycle %llu: record kind %d ours %d old %d id %08X shares %u, expected %d %d %d %08X %u", (ull)cycle, int(d.o_kind), int(d.o_ours), int(d.o_old), d.o_id, d.o_shares, r.kind, r.ours, r.old, r.id, r.shares);
            if (pace > 0) wait = pace - 1;
        }
        if (since < SETTLE) { if (d.nxt != uint32_t(was) && d.nxt != uint32_t(ref.next)) die("cycle %llu: next is %u, neither %llu nor %llu", (ull)cycle, d.nxt, (ull)was, (ull)ref.next); return; }
        checked++;
        if (unsure) die("cycle %llu: a packet is neither used nor bad", (ull)cycle);
        if (d.nxt != uint32_t(ref.next) || (rule && bool(d.gap) != ref.gap())) die("cycle %llu: next %u gap %d, expected %llu %d", (ull)cycle, d.nxt, int(d.gap), (ull)ref.next, ref.gap());
        if (pkt != ref.pkt || ahead != ref.ahead || bad != ref.bad || msg != ref.msg)
            die("cycle %llu: packets %llu ahead %llu bad %llu messages %llu, expected %llu %llu %llu %llu", (ull)cycle, (ull)pkt, (ull)ahead, (ull)bad, (ull)msg, (ull)ref.pkt, (ull)ref.ahead, (ull)ref.bad, (ull)ref.msg);
    }
    void step() {
        d.o_rd = want_read();
        d.eval();
        if (!d.rst) {
            look();
            if (cycle - last_end >= SETTLE && bool(d.o_valid) != !ref.out.empty()) {      // look() has taken the record of this cycle off already
                if (!(d.o_valid && d.o_rd)) die("cycle %llu: valid is %d, %zu records are due", (ull)cycle, int(d.o_valid), ref.out.size());
            }
        }
        d.clk = 1; d.eval(); d.clk = 0; d.eval();
        cycle++;
    }
    void quiet(int n) { while (n--) { d.s_tvalid = 0; d.s_tdata = rng(); d.s_tkeep = uint8_t(rng()); d.s_tlast = rng() & 1; d.s_tuser = rng() & 1; step(); } }
    void beat(const Bytes& f, size_t p, bool damaged) {
        const size_t n = std::min<size_t>(8, f.size() - p); u64 v = rng(); std::memcpy(&v, &f[p], n);
        d.s_tdata = v; d.s_tkeep = uint8_t((1u << n) - 1); d.s_tvalid = 1; d.s_tlast = p + n == f.size(); d.s_tuser = d.s_tlast ? damaged : rng() & 1;
        if (!open) { open = true; before = ref.out.size(); cur.clear(); }
        cur.insert(cur.end(), f.begin() + long(p), f.begin() + long(p + n));
        const bool last = d.s_tlast;
        step();
        if (last) { open = false; judge(damaged); }
    }
    void judge(bool damaged) {
        was = ref.next; last_end = cycle - 1;
        const Ref::Parsed p = Ref::parse(cur, damaged);
        if (!p.mine) return;
        if (!p.ok) { ref.bad++; return; }
        const std::vector<Rec> rs = ref.fresh(cur, p);
        if (before + rs.size() <= PLACES) ref.take(p, rs);
        else if (ref.out.size() + rs.size() > PLACES) { ref.bad++; full++; }
        else { unsure = true; up = p; ur = rs; tight++; }
    }
    void send(const Bytes& f, bool damaged = false, int holes = 0) {
        for (size_t p = 0; p < f.size(); p += 8) { while (holes && int(rng() % 100) < holes) quiet(1); beat(f, p, damaged); }
    }
    void reset(u64 first, const std::string& prefix, int n = 1) {                // what is left of an open frame comes behind it
        d.rst = 1; d.cfg_first = uint32_t(first); quiet(n); d.rst = 0;
        u64 v = 0; for (char c : prefix) v = v << 8 | uint8_t(c); d.cfg_tok_prefix = v;
        const u64 h = ref.by_heart, u = ref.by_use; ref = Ref(); ref.by_heart = h; ref.by_use = u; ref.prefix = prefix; ref.next = ref.seen = ref.top = was = first; pkt = ahead = bad = msg = 0; open = unsure = false; last_end = cycle;
    }
    void drain() { const int k = pace; pace = 0; quiet(SETTLE + 1 + int(ref.out.size()) + 2); if (!ref.out.empty()) die("%zu records never came", ref.out.size()); pace = k; }
};

std::string tok(const std::string& prefix, uint32_t n) { char h[9]; std::snprintf(h, 9, "%08X", n); return prefix + h; }
Bytes make(char t, size_t n, const std::string& token, uint32_t shares, char state, std::mt19937_64& rng) {      // n bytes: noise, and in it what there is room for
    Bytes b(std::max<size_t>(n, 70)); for (auto& x : b) x = uint8_t(rng());
    b[0] = uint8_t(t); std::copy(token.begin(), token.end(), b.begin() + 9);
    for (int i = 0; i < 4; i++) b[size_t((t == 'A' ? 24 : 23) + i)] = uint8_t(shares >> 8 * (3 - i));
    if (t == 'A') b[64] = uint8_t(state);
    b.resize(n);
    return b;
}

// ---------------------------------------------------------------------------------------------------------------- random traffic
int do_random(u64 seed, int frames) {
    Bench b(seed);
    auto& rng = b.rng;
    auto roll = [&](u64 n) { return rng() % n; };
    now = "random " + std::to_string(seed);
    std::map<std::string, u64> n;
    u64 cycles_reset = 0;
    static const u64 FIRST[] = {1, 0xFFF0, 0xFFFFF0, 0x7FFFFF00, 0xF0000000};
    std::vector<Bytes> hist; u64 base = 1; std::string prefix = "DAY-1 ";        // hist[i]: message base + i
    auto start = [&](u64 f) { hist.clear(); base = f; };
    auto token = [&]() -> std::string {
        const uint32_t id = uint32_t(rng() >> roll(33));
        switch (roll(8)) {
            case 0: { std::string t = tok(prefix, id); t[roll(14)] ^= char(1 << roll(8)); return t; }
            case 1: { std::string t = tok(prefix, id); t[4 + roll(2)] = char('0' + roll(10)); return t; }
            case 2: { std::string t = tok(prefix, id); t[6 + roll(8)] = "/:@Gaf`"[roll(7)]; return t; }
            default: return tok(prefix, id);
        }
    };
    auto message = [&]() -> Bytes {
        static const std::string T = "AAEEGCCDJJB", Q = "SUMTPIZe";
        const uint32_t sh = uint32_t(rng() >> roll(33));
        const char st = "LLD"[roll(3)];
        if (!roll(6)) { const char t = Q[roll(Q.size())]; const auto q = QUIET.find(t); return make(t, q == QUIET.end() ? 10 + roll(80) : q->second, token(), sh, st, rng); }
        const char t = T[roll(T.size())];
        if (!roll(20)) return make(t, 10 + roll(roll(8) ? 70 : 1456), token(), sh, st, rng);
        return make(t, LEN.at(t), token(), sh, st, rng);
    };
    auto span = [&](u64 a, u64 c) {                                              // messages a .. a + c - 1, as many as fit into 1,465 bytes behind the header
        std::vector<Bytes> v; size_t bytes = 0;
        for (u64 i = a; i < a + c; i++) {
            while (base + hist.size() <= i) hist.push_back(message());
            const Bytes& m = hist[i - base];
            if (bytes + 2 + m.size() > 1467) break;
            bytes += 2 + m.size(); v.push_back(m);
        }
        return v;
    };
    std::deque<Bytes> late;
    start(1);
    for (int k = 0; k < frames; k++) {
        if (!roll(40)) { static const int P[2][9] = {{0, 1, 3, 3, 3, 4, 20, -1, -2}, {3, 12, 16, 20, 30, 40, 40, 60, -2}}; b.pace = P[seed % 3 == 0][roll(9)]; }      // every third run: the hold FIFO is nearly full most of the time
        if (b.pace == -2 && b.ref.out.size() >= PLACES && !roll(6)) b.pace = 3;
        const u64 sent = base + hist.size();
        Bytes f; bool damaged = false;
        const int what = int(roll(100));
        if (what < 6) { f = heart(uint32_t(sent)); n["heartbeats"]++; }
        else if (what < 8) { f = heart(uint32_t(b.ref.next)); n["heartbeats that say next"]++; }
        else if (what < 10) { f = ending(uint32_t(sent - 1)); n["ends"]++; }
        else if (what < 12) { f = ending(uint32_t(b.ref.next - 1)); n["ends"]++; }
        else {
            u64 a = sent;
            if (what < 30 && b.ref.next < sent) { a = b.ref.next; n["asked again"]++; }
            else if (what < 40) { a = base + roll(std::min<u64>(hist.size() + 1, 1 + hist.size())); a = std::max(a, b.ref.next > base + 60 ? b.ref.next - 60 : base); n["repeats"]++; }
            const std::vector<Bytes> ms = span(a, roll(8) ? 1 + roll(4) : 1 + roll(60));
            f = data(uint32_t(a), ms);
            if (what >= 98) { f = data(uint32_t(a), ms, int(roll(2) ? ms.size() + 1 + roll(3) : roll(65536))); n["wrong count"]++; }
            else if (what >= 96) { const u64 far = std::min<u64>(b.ref.next + 1 + (rng() >> (32 + roll(32))), 0xFFFFFF00u); for (int i = 0; i < 4; i++) f[size_t(43 + i)] = uint8_t(far >> 8 * (3 - i)); n["wrong number"]++; }
        }
        const int how = int(roll(100));
        if (how < 6) { n["lost"]++; continue; }
        if (how < 10) { late.push_back(f); n["late"]++; continue; }
        if (how < 14) { damaged = true; n["damaged"]++; }
        else if (how < 18) { f.resize(1 + roll(f.size())); n["cut"]++; }
        else if (how < 21) { const size_t i = roll(43); f[i] ^= uint8_t(1u << roll(8)); n["header bit"]++; }
        const int holes = roll(4) ? 0 : int(roll(60));
        if (!roll(150)) {                                                        // a reset, one cycle or more, anywhere in the frame; its rest comes behind it
            const size_t beats = (f.size() + 7) / 8, stop = roll(beats + 1);
            for (size_t i = 0; i < stop; i++) b.beat(f, 8 * i, damaged);
            const u64 first = roll(3) ? b.ref.next : FIRST[roll(5)];
            prefix[5] = char('0' + roll(10));
            b.reset(first, prefix, roll(2) ? 1 : 1 + int(roll(8))); start(first); late.clear(); cycles_reset++;
            for (size_t i = stop; i < beats; i++) b.beat(f, 8 * i, damaged);
        } else b.send(f, damaged, holes);
        if (!roll(3)) b.quiet(int(roll(roll(5) ? 12 : 300)));
        if (!late.empty() && !roll(5)) { b.send(late.front()); late.pop_front(); }
        n["used"] += b.ref.msg ? 1 : 0;
        if (hist.size() > 20000) { const u64 first = b.ref.next; b.drain(); b.reset(first, prefix); start(first); late.clear(); }
    }
    b.drain();
    n["taken back by heartbeats"] = b.ref.by_heart; n["taken back by used packets"] = b.ref.by_use;
    std::printf("RESULT cycles=%llu checked=%llu records=%llu resets=%llu tight=%llu full=%llu", (ull)b.cycle, (ull)b.checked, (ull)b.popped, (ull)cycles_reset, (ull)b.tight, (ull)b.full);
    for (auto& [k, v] : n) { std::string s = k; std::replace(s.begin(), s.end(), ' ', '_'); std::printf(" %s=%llu", s.c_str(), (ull)v); }
    std::printf("\n");
    return 0;
}

// ---------------------------------------------------------------------------------------------------------------- shapes
int do_shapes(int part, int parts) {
    Bench b(77);
    u64 tries = 0; int job = 0;
    const std::string types = "AEGCDJBSZ";
    auto fresh = [&] { b.reset(1, "DAY-1 "); };
    auto good = [&] { b.send(data(uint32_t(b.ref.next), {make('E', 40, tok("DAY-1 ", 0xC0FFEE), 7, 'L', b.rng)})); };      // the next packet has to be read as if nothing had been
    for (char t : types) for (size_t lead = 10; lead < 18; lead++) {             // the first message puts the second one into every lane
        if (job++ % parts != part) continue;
        const Bytes first = make('S', lead, tok("DAY-1 ", 1), 1, 'L', b.rng);
        std::vector<size_t> lens;
        for (size_t l = 0; l <= 90; l++) lens.push_back(l);
        for (size_t l : {255, 256, 257, 1000, 1464, 1465, 1466, 1467, 2048, 4096, 4136}) lens.push_back(l);
        for (size_t l : lens) for (char u : types) for (char st : {'L', 'D'}) {  // any length, in front of any type
            if (st == 'D' && t != 'A') continue;
            now = std::string("shape ") + t + " of " + std::to_string(l) + " bytes behind " + std::to_string(lead) + ", then " + u;
            fresh(); b.send(data(1, {first, make(t, l, tok("DAY-1 ", 0x89ABCDEF), 0x01020304, st, b.rng), make(u, LEN.count(u) ? LEN.at(u) : 10, tok("DAY-1 ", 0x76543210), 0xA0B0C0D0, 'L', b.rng)}));
            good(); b.drain(); tries++;
            if (u != types[0]) continue;
            now += ", which is left out"; const Bytes alone = make(t, l, tok("DAY-1 ", 0x89ABCDEF), 0x01020304, st, b.rng);      // the same as the last message of its packet, and as the only one
            fresh(); b.send(data(1, {first, alone})); good(); b.drain(); fresh(); b.send(data(1, {alone})); good(); b.drain(); tries += 2;
        }
        for (char u : types) {
            const Bytes whole = data(1, {first, make(t, LEN.count(t) ? LEN.at(t) : 10, tok("DAY-1 ", 0x89ABCDEF), 0x01020304, 'L', b.rng), make(u, LEN.count(u) ? LEN.at(u) : 10, tok("DAY-1 ", 0x76543210), 9, 'L', b.rng)});
            for (size_t c = 1; c <= whole.size(); c++) for (int damaged = 0; damaged < 2; damaged++) {
                now = std::string("cut ") + t + u + " behind " + std::to_string(lead) + " to " + std::to_string(c) + " bytes, damaged " + std::to_string(damaged);
                Bytes f = whole; f.resize(c); fresh(); b.send(f, damaged); good(); b.drain(); tries++;
            }
            for (size_t c = 0; c <= whole.size() / 8 + 8; c++) {                 // a reset of one cycle in every cycle of the frame and of the 6 behind it
                now = std::string("reset ") + t + u + " behind " + std::to_string(lead) + " in cycle " + std::to_string(c);
                fresh(); const size_t beats = (whole.size() + 7) / 8;
                for (size_t i = 0; i < std::min(c, beats); i++) b.beat(whole, 8 * i, false);
                if (c > beats) b.quiet(int(c - beats));
                b.reset(1, "DAY-2 ");
                for (size_t i = c + 1; i < beats; i++) b.beat(whole, 8 * i, false);        // the beat in the cycle of the reset is gone
                b.send(data(1, {make('G', 45, tok("DAY-1 ", 5), 6, 'L', b.rng), make('C', 28, tok("DAY-2 ", 7), 8, 'L', b.rng)})); b.drain(); tries++;
            }
        }
        for (size_t bit = 0; bit < 43 * 8; bit++) {
            now = "header bit " + std::to_string(bit);
            Bytes f = data(1, {first, make(t, LEN.count(t) ? LEN.at(t) : 10, tok("DAY-1 ", 3), 4, 'L', b.rng)});
            f[bit / 8] ^= uint8_t(0x80 >> bit % 8); fresh(); b.send(f); good(); b.drain(); tries++;
        }
    }
    std::printf("RESULT tries=%llu cycles=%llu records=%llu\n", (ull)tries, (ull)b.cycle, (ull)b.popped);
    return 0;
}

// ---------------------------------------------------------------------------------------------------------------- every short sequence
int do_seq(int depth, int part, int parts) {
    Bench b(99);
    std::vector<Bytes> hist(1), sym; std::vector<std::string> names;
    for (uint32_t i = 1; i <= 4; i++) hist.push_back(make('J', 24, tok("DAY-1 ", i), 0, 'L', b.rng));
    for (uint32_t a = 1; a <= 4; a++) for (uint32_t e = a + 1; e <= 5; e++) { sym.push_back(data(a, {hist.begin() + a, hist.begin() + e})); names.push_back("S" + std::to_string(a) + "-" + std::to_string(e - 1)); }
    for (uint32_t a = 1; a <= 5; a++) { sym.push_back(heart(a)); names.push_back("H" + std::to_string(a)); }
    for (uint32_t a : {2u, 4u}) { sym.push_back(ending(a)); names.push_back("E" + std::to_string(a)); }
    u64 total = 1, tries = 0, gaps = 0, back = 0; for (int i = 0; i < depth; i++) total *= sym.size();
    for (u64 s = u64(part); s < total; s += u64(parts)) {
        now = "sequence"; std::vector<size_t> v; for (u64 x = s, i = 0; i < u64(depth); i++, x /= sym.size()) { v.push_back(x % sym.size()); now += " " + names[v.back()]; }
        b.reset(1, "DAY-1 ");
        for (size_t x : v) b.send(sym[x]);
        b.drain(); tries++; gaps += b.ref.gap(); back += !b.ref.gap() && b.ref.top > b.ref.next;
    }
    std::printf("RESULT tries=%llu cycles=%llu end_with_gap=%llu gap_taken_back=%llu\n", (ull)tries, (ull)b.cycle, (ull)gaps, (ull)back);
    return 0;
}

int do_late(int c) {
    Bench b(5);
    now = "late"; b.rule = false;                                                // what `gap` should be is for the test to say, not for the rule in question
    const Bytes one = data(1, {make('A', 66, tok("DAY-1 ", 1), 100, 'L', b.rng)}), two = data(2, {make('E', 40, tok("DAY-1 ", 1), 100, 'L', b.rng)});
    const std::vector<std::vector<Bytes>> what = {{two, one, heart(2)}, {two, one}, {two, heart(2)}, {one, heart(2), two}, {two, one, heart(2), heart(3)}, {two, one, heart(2), two}};
    for (const Bytes& f : what.at(size_t(c))) { b.send(f); b.quiet(100); }
    std::printf("RESULT next=%u gap=%d records=%llu said=2\n", b.d.nxt, int(b.d.gap), (ull)b.popped);
    return 0;
}

// `gap` against the truth.  The exchange sends messages 1, 2, 3, and between them heartbeats with the right number; the line loses, repeats and delays any of them.  With `wrong` one more packet comes, once, whose number is far too high.
// Whatever a right packet has shown to exist and is not used is missing, and `gap` has to say so.  docs/ITCH50.md allows two ways to be deceived while it is missing: two heartbeats that say `next`, or one behind FITS used packets.
// Both are counted from the moment on in which the loss could be known.  That is as generous as it can be read: any two late heartbeats excuse the design, also if they have said different numbers.
int do_truth(int depth, int part, int parts, bool wrong) {
    Bench b(123); b.rule = false;
    std::vector<Bytes> hist(1), sym; std::vector<std::string> names; std::vector<std::pair<u64, u64>> what;       // first message, number of messages
    for (uint32_t i = 1; i <= 3; i++) hist.push_back(make('J', 24, tok("DAY-1 ", i), 0, 'L', b.rng));
    for (auto [a, c] : std::vector<std::pair<u64, u64>>{{1, 1}, {2, 1}, {3, 1}, {1, 2}, {2, 2}, {1, 0}, {2, 0}, {3, 0}, {4, 0}}) {
        sym.push_back(data(uint32_t(a), {hist.begin() + long(a), hist.begin() + long(a + c)})); what.push_back({a, c});
        names.push_back(c ? "S" + std::to_string(a) + (c > 1 ? "-" + std::to_string(a + c - 1) : "") : "H" + std::to_string(a));
    }
    const size_t real = sym.size(); const int n = depth - wrong;
    sym.push_back(heart(9)); names.push_back("WRONG9"); what.push_back({9, 0});
    u64 total = wrong ? u64(depth) : 1; for (int i = 0; i < n; i++) total *= real;
    u64 tries = 0, looks = 0, missing_at = 0, excused = 0, hidden = 0, stuck = 0, empty = 0; std::string first;
    for (u64 s = u64(part); s < total; s += u64(parts)) {
        std::vector<size_t> v; u64 x = s; for (int i = 0; i < n; i++, x /= real) v.push_back(x % real);
        if (wrong) v.insert(v.begin() + long(x), real);
        b.reset(1, "DAY-1 "); tries++;
        u64 known = 1, late = 0, used = 0, right = 0; bool lied = false, bad = false; std::string t;      // right: heartbeats that were on time since the wrong number and since the last packet behind a gap
        for (size_t k : v) {
            const u64 nxt = b.d.nxt; const bool was_missing = known > nxt; const auto [a, c] = what[k];
            b.send(sym[k]); b.quiet(SETTLE + 2); t += " " + names[k]; looks++;
            if (k == real) { lied = true; right = 0; } else known = std::max(known, a + c);
            if (was_missing) { late += !c && a == nxt; used += b.d.nxt != nxt; }
            const bool missing = known > b.d.nxt;
            if (!missing) late = used = 0;
            if (a > nxt) right = 0; else right += !c && a == nxt && !missing;
            missing_at += missing;
            if (missing && !b.d.gap) { if (late >= 2 || (late && used >= FITS)) excused++; else { hidden++; if (!bad && (first.empty() || t.size() < first.size())) first = t; bad = true; } }
            if (!missing && b.d.gap) { if (!lied) empty++; else if (right >= 2) stuck++; }
        }
        b.drain();
    }
    std::printf("%s\nRESULT tries=%llu looks=%llu missing=%llu excused=%llu hidden=%llu stuck=%llu empty=%llu\n", first.empty() ? "no loss hidden" : ("hidden:" + first).c_str(), (ull)tries, (ull)looks, (ull)missing_at, (ull)excused, (ull)hidden, (ull)stuck, (ull)empty);
    return 0;
}

// 0: wrong number, heartbeat 1, (1 is lost), 2, a late heartbeat 1 | 1: the same without the wrong number | 2: wrong number, 1 to 16, (17 is lost), 18, a late heartbeat 17 | 3: the same without the wrong number
// 4: as 2 with 1 to 15 | 5: as 0, then heartbeat 3 | 6: wrong number, heartbeat 1, 1, 2, heartbeat 3, nothing is lost
int do_before(int c) {
    Bench b(6); now = "before"; b.rule = false;
    auto m = [&](uint32_t i) { return data(i, {make('E', 40, tok("DAY-1 ", i), 100, 'L', b.rng)}); };
    const Bytes high = heart(1001);
    std::vector<Bytes> v;
    if (c == 0 || c == 5) v = {high, heart(1), m(2), heart(1)};
    if (c == 5) v.push_back(heart(3));
    if (c == 1) v = {heart(1), m(2), heart(1)};
    if (c >= 2 && c <= 4) { const uint32_t n = c == 4 ? 15 : 16; if (c != 3) v.push_back(high); for (uint32_t i = 1; i <= n; i++) v.push_back(m(i)); v.push_back(m(n + 2)); v.push_back(heart(n + 1)); }
    if (c == 6) v = {high, heart(1), m(1), m(2), heart(3)};
    for (const Bytes& f : v) { b.send(f); b.quiet(100); }
    std::printf("RESULT next=%u gap=%d records=%llu\n", b.d.nxt, int(b.d.gap), (ull)b.popped);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string what = argc > 1 ? argv[1] : "";
    auto num = [&](int i) { return argc > i ? std::atoi(argv[i]) : 0; };
    if (what == "random" && argc == 4) return do_random(u64(num(2)), num(3));
    if (what == "shapes" && argc == 4) return do_shapes(num(2), num(3));
    if (what == "seq" && argc == 5) return do_seq(num(2), num(3), num(4));
    if (what == "late" && argc == 3) return do_late(num(2));
    if (what == "truth" && argc == 6) return do_truth(num(2), num(3), num(4), num(5));
    if (what == "before" && argc == 3) return do_before(num(2));
    std::fprintf(stderr, "see the head of receiver.cpp\n");
    return 2;
}
