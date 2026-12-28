// Capture replay on two lines that both lose packets: mdp_itch_top with AB = 1 (one clock for the core), compiled with Verilator.
//
//   Vmdp_itch_top <folder> <lost per million, line A> <line B> <lag of B in cycles> <cfg_ab_hold> [seed]
//
// The folder is the one that replay.cpp takes (scripts/replay_itch_pcap.py).  Line A gets its frames at their start cycles, line B the same
// ones `lag` cycles later (a negative lag: A is the late one).  Each line loses frames on its own: three of four never arrive, the fourth one
// arrives damaged.  A frame that both would lose is delivered on the line that is behind, and counted: what neither line has cannot be
// repaired, and the golden model knows nothing of losses.  So the results must be the model's for the feed WITHOUT losses:
// every top-of-book update, drop, reject and order byte, in order, and not one message lost.  Exit code 0 only then.
// The RTL assertions are compiled in.  Latency is not looked at here: tb_itch/test_ab.py does that.
//
// As in replay.cpp, time in which nothing can happen is skipped.  Nothing can happen when no output has moved for QUIET cycles and
// every message that has arrived intact on either line is accounted for; so no wait for the other line is ever cut short.
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <random>
#include <sstream>
#include <string>
#include <vector>

#include "Vmdp_itch_top.h"
#include "verilated.h"

namespace {
constexpr int QUIET = 64;                       // longer than the way from the last beat of a frame to the arbiter's counters
constexpr int GAP = 2;                          // idle cycles between two frames of a line, at least

struct Frame { size_t off; uint32_t len; uint64_t end; };       // end: number of the last message in it
enum Fate : uint8_t { OK, LOST, DAMAGED };

template <class T> std::vector<T> slurp(const std::string& p) {
    std::ifstream f(p, std::ios::binary | std::ios::ate);
    if (!f) { std::fprintf(stderr, "cannot open %s\n", p.c_str()); std::exit(2); }
    std::vector<T> v(size_t(f.tellg()) / sizeof(T));
    f.seekg(0);
    f.read(reinterpret_cast<char*>(v.data()), std::streamsize(v.size() * sizeof(T)));
    return v;
}

uint64_t hex(const std::string& s, size_t from, size_t bytes) { return std::stoull(s.substr(2 * from, 2 * bytes), nullptr, 16); }
uint64_t be(const uint8_t* p, int n) { uint64_t x = 0; while (n--) x = x << 8 | *p++; return x; }

struct Stream {
    const char* name;
    std::vector<std::string> want;
    size_t n = 0;
    int bad = 0;
    void got(const std::string& s) {
        if (n >= want.size() || want[n] != s) {
            if (!bad++) std::printf("FAIL %s #%zu: rtl=%s model=%s\n", name, n, s.c_str(), n < want.size() ? want[n].c_str() : "(none)");
        }
        n++;
    }
    bool ok() {
        if (n != want.size()) { std::printf("FAIL %s count: rtl=%zu model=%zu\n", name, n, want.size()); return false; }
        return bad == 0;
    }
};

// what one line does, cycle by cycle
struct Line {
    const std::vector<uint8_t>& raw;
    const std::vector<Frame>& fr;
    std::vector<uint64_t> at;                   // start cycles
    std::vector<Fate> fate;
    size_t i = 0;
    uint32_t k = 0;
    uint64_t data = 0, seen = 0;                // seen: highest message number that arrived intact
    uint8_t keep = 0;
    bool valid = false, last = false, bad = false;
    void skip() { while (i < fr.size() && fate[i] == LOST) i++; }
    uint64_t next() const { return i < fr.size() ? at[i] : UINT64_MAX; }
    bool busy() const { return k != 0; }
    void step(uint64_t t) {
        valid = last = bad = false;
        if (i >= fr.size() || t < at[i]) return;
        const uint32_t n = std::min(8u, fr[i].len - k);
        data = 0;
        std::memcpy(&data, &raw[fr[i].off + k], n);
        keep = uint8_t((1u << n) - 1);
        valid = true;
        last = k + 8 >= fr[i].len;
        bad = !last || fate[i] == DAMAGED;      // only the last beat's value means anything
        k += 8;
        if (last) {
            if (fate[i] == OK) seen = std::max(seen, fr[i].end);
            k = 0; i++;
            skip();
        }
    }
};
}  // namespace

int main(int argc, char** argv) {
    if (argc < 6) { std::fprintf(stderr, "usage: %s <replay folder> <ppm lost on A> <on B> <lag of B, cycles> <cfg_ab_hold> [seed]\n", argv[0]); return 2; }
    const std::string dir = argv[1];
    const uint32_t ppm[2] = {uint32_t(std::atoi(argv[2])), uint32_t(std::atoi(argv[3]))};
    const long lag = std::atol(argv[4]);
    const int hold = std::atoi(argv[5]);
    std::mt19937_64 rng(argc > 6 ? std::strtoull(argv[6], nullptr, 10) : 1);

    const auto raw = slurp<uint8_t>(dir + "/frames.bin");
    const auto starts = slurp<uint64_t>(dir + "/starts.bin");
    std::vector<Frame> fr;
    for (size_t p = 0; p < raw.size();) {
        uint32_t n;
        std::memcpy(&n, &raw[p], 4);
        const uint8_t* f = &raw[p + 4];
        const uint64_t count = be(f + 60, 2);
        fr.push_back({p + 4, n, be(f + 52, 8) + (count == 0xFFFF ? 0 : count) - 1});      // 0xFFFF: end of session, no message
        p += 4 + n;
    }
    Stream tob{"TOB", {}}, drop{"DROP", {}}, ord{"ORD", {}}, rej{"REJ", {}};
    std::map<std::string, std::string> cfg;
    std::vector<uint32_t> counts;
    {
        std::ifstream f(dir + "/expected.txt");
        for (std::string l; std::getline(f, l);) {
            if (!l.rfind("TOB ", 0)) tob.want.push_back(l);
            else if (!l.rfind("DROP ", 0)) drop.want.push_back(l);
            else if (!l.rfind("ORD ", 0)) ord.want.push_back(l);
            else if (!l.rfind("REJ ", 0)) rej.want.push_back(l);
            else {
                std::istringstream is(l);
                std::string t, k, v;
                is >> t;
                if (t == "CFG") { is >> k >> v; cfg[k] = v; }
                else if (t == "COUNTS") for (uint32_t x; is >> x;) counts.push_back(x);
            }
        }
    }
    if (fr.empty() || fr.size() != starts.size() || counts.size() < 11) { std::fprintf(stderr, "%s: files do not belong together\n", dir.c_str()); return 2; }

    // the losses, and the start cycles of both lines
    Line ln[2] = {{raw, fr, {}, {}}, {raw, fr, {}, {}}};
    const int late = lag >= 0 ? 1 : 0;
    size_t both = 0, gone[2] = {0, 0}, broken[2] = {0, 0};
    for (size_t i = 0; i < fr.size(); i++) {
        Fate f[2];
        for (int s = 0; s < 2; s++) f[s] = rng() % 1000000 >= ppm[s] ? OK : rng() % 4 ? LOST : DAMAGED;
        if (f[0] != OK && f[1] != OK) { f[late] = OK; both++; }
        for (int s = 0; s < 2; s++) {
            gone[s] += f[s] == LOST; broken[s] += f[s] == DAMAGED;
            ln[s].fate.push_back(f[s]);
            ln[s].at.push_back(starts[i] + uint64_t(s == late ? std::labs(lag) : 0));
        }
    }
    for (Line& l : ln) {
        uint64_t free = 0;
        for (size_t i = 0; i < fr.size(); i++) { l.at[i] = std::max(l.at[i], free); free = l.at[i] + (fr[i].len + 7) / 8 + GAP; }
        l.skip();
    }

    VerilatedContext ctx;
    ctx.commandArgs(argc, argv);
    Vmdp_itch_top d{&ctx};
    d.m_tready = 1;
    auto num = [&](const char* k) { return std::stoull(cfg.at(k)); };
    const auto per_stock = [&](auto& port, const char* k) {
        std::istringstream is(cfg.at(k));
        std::string one;
        for (int i = 0; i < 8; i++) { if (i == 0 || is.peek() != EOF) std::getline(is, one, ','); port[i] = uint32_t(std::stoull(one)); }
    };
    d.cfg_md_dport = num("md_dport"); per_stock(d.cfg_base_px, "base_px"); per_stock(d.cfg_buy_px, "buy_px"); d.cfg_qty = num("qty");
    d.cfg_en = num("en"); d.cfg_sig_en = num("sig_en"); d.cfg_sig_edge = num("sig_edge"); d.cfg_max_qty = num("max_qty");
    d.cfg_max_exp = num("max_exp"); per_stock(d.cfg_col_lo, "col_lo"); per_stock(d.cfg_col_hi, "col_hi"); d.risk_kill = num("kill");
    d.cfg_x_guard = cfg.count("x_guard") ? num("x_guard") : 0;
    d.cfg_dst_mac = num("dst_mac"); d.cfg_src_mac = num("src_mac"); d.cfg_src_ip = num("src_ip"); d.cfg_dst_ip = num("dst_ip");
    d.cfg_sport = num("sport"); d.cfg_odport = num("o_dport"); d.cfg_tif = num("tif"); d.cfg_min_qty = num("min_qty");
    d.cfg_trading = cfg.count("trading") ? num("trading") : 0xFF;
    const std::string& ses = cfg.at("session");
    d.cfg_session[0] = hex(ses, 6, 4); d.cfg_session[1] = hex(ses, 2, 4); d.cfg_session[2] = hex(ses, 0, 2);
    for (int i = 0; i < 8; i++) {
        const std::string& w = cfg.at("watch" + std::to_string(i));
        d.cfg_watch[2 * i] = hex(w, 4, 4); d.cfg_watch[2 * i + 1] = hex(w, 0, 4);
    }
    const std::string& o = cfg.at("ouch");
    d.cfg_tok_prefix = hex(o, 0, 6); d.cfg_firm = hex(o, 6, 4); d.cfg_display = hex(o, 10, 1); d.cfg_capacity = hex(o, 11, 1);
    d.cfg_iso = hex(o, 12, 1); d.cfg_cross = hex(o, 13, 1); d.cfg_customer = hex(o, 14, 1);
    const uint32_t sip = d.cfg_src_ip, dip = d.cfg_dst_ip;
    uint32_t cs = 0x4500 + 77 + 0x4000 + 0x4011 + (sip >> 16) + (sip & 0xFFFF) + (dip >> 16) + (dip & 0xFFFF);
    while (cs >> 16) cs = (cs & 0xFFFF) + (cs >> 16);
    d.cfg_ip_csum = ~cs & 0xFFFF;
    d.cfg_ptp_inc = 0x666666666ULL;
    d.cfg_ab_hold = hold;

    uint64_t sim = 0;
    unsigned deepest = 0;
    std::string cur;
    int quiet = 0;
    char b[128];
    auto cycle = [&] {
        d.s_tdata = ln[0].data; d.s_tkeep = ln[0].keep; d.s_tvalid = ln[0].valid; d.s_tlast = ln[0].last; d.s_tuser = ln[0].bad;
        d.sb_tdata = ln[1].data; d.sb_tkeep = ln[1].keep; d.sb_tvalid = ln[1].valid; d.sb_tlast = ln[1].last; d.sb_tuser = ln[1].bad;
        d.clk = d.clk_a = d.clk_b = 0; d.eval();
        bool act = d.s_tvalid || d.sb_tvalid || d.m_tvalid || d.dbg_msgq_count || d.dbg_ordq_count;
        if (!d.rst) {
            deepest = std::max(deepest, unsigned(d.dbg_msgq_count));
            if (d.tap_tob_valid) {
                std::snprintf(b, sizeof b, "TOB %u %d %u %d %u", d.tap_tob_sym, d.tap_tob_bid_vld, d.tap_tob_bid_px, d.tap_tob_ask_vld, d.tap_tob_ask_px);
                tob.got(b); act = true;
            }
            if (d.tap_drop_valid) { drop.got("DROP " + std::to_string(d.tap_drop_reason)); act = true; }
            if (d.tap_rej_valid) { rej.got("REJ " + std::to_string(d.tap_rej_sym) + " " + std::to_string(d.tap_rej_reason)); act = true; }
            if (d.m_tvalid) {
                if (cur.empty()) cur = "ORD ";
                for (int i = 0; i < 8; i++) if (d.m_tkeep >> i & 1) { std::snprintf(b, sizeof b, "%02x", unsigned(d.m_tdata >> (8 * i) & 0xFF)); cur += b; }
                if (d.m_tlast) { ord.got(cur); cur.clear(); }
            }
        }
        quiet = act ? 0 : quiet + 1;
        d.clk = d.clk_a = d.clk_b = 1; d.eval();
        sim++;
    };
    d.rst = 0; d.clk = d.clk_a = d.clk_b = 0; d.eval();         // Verilator needs the edge of the asynchronous reset, before the first clock
    d.rst = 1;
    for (int i = 0; i < 16; i++) cycle();
    d.rst = 0;
    for (int i = 0; i < 10000 && !d.o_ready; i++) cycle();
    if (!d.o_ready) { std::printf("FAIL o_ready never came\n"); return 1; }
    for (int i = 0; i < 100; i++) cycle();

    const uint64_t first = be(&raw[fr[0].off] + 52, 8);
    auto settled = [&] {                            // counted by the design: used + lost (which starts at number 1) = every number so far
        const uint64_t seen = std::max(ln[0].seen, ln[1].seen);
        return quiet >= QUIET && (seen == 0 || uint64_t(d.cnt_ab_use_a) + d.cnt_ab_use_b + d.cnt_ab_lost == seen);
    };
    uint64_t t = 0;
    while (ln[0].next() != UINT64_MAX || ln[1].next() != UINT64_MAX) {
        if (!ln[0].busy() && !ln[1].busy() && settled()) t = std::max(t, std::min(ln[0].next(), ln[1].next()));
        ln[0].step(t); ln[1].step(t);
        cycle();
        t++;
    }
    ln[0].step(t); ln[1].step(t);
    for (int i = 0; i < 70000 && !(i > 400 && settled()); i++) cycle();

    int fail = 0;
    for (Stream* s : {&tob, &drop, &ord, &rej}) fail += !s->ok();
    const uint64_t lost = d.cnt_ab_lost - (first - 1);
    auto same = [&](const char* what, uint64_t got, uint64_t want) {
        if (got != want) { std::printf("FAIL %s: rtl=%llu expected=%llu\n", what, (unsigned long long)got, (unsigned long long)want); fail++; }
    };
    same("messages lost", lost, 0);
    same("messages used", uint64_t(d.cnt_ab_use_a) + d.cnt_ab_use_b, counts[2]);
    same("cnt_msg", d.cnt_msg, counts[2]);
    same("cnt_drop", d.cnt_drop, counts[9]);
    same("cnt_ord", d.cnt_ord, counts[10]);
    same("damaged frames", d.cnt_fcs, broken[0] + broken[1]);
    same("FIFO overflows", d.cnt_ovf, 0);
    same("frames cut at the crossing", d.cnt_ab_cut_a + d.cnt_ab_cut_b, 0);
    std::printf("%s: %zu frames, line A lost %zu and got %zu damaged, line B %zu and %zu, %zu lost by both were delivered on %c; lag %ld cycles, wait %d\n"
                "  used from A %u, from B %u, lost %llu; %zu updates, %zu drops, %zu orders; fullest queue %u; %llu cycles simulated\n",
                fail ? "REPLAY FAILED" : "REPLAY PASSED", fr.size(), gone[0], broken[0], gone[1], broken[1], both, late ? 'B' : 'A', lag, hold,
                d.cnt_ab_use_a, d.cnt_ab_use_b, (unsigned long long)lost, tob.n, drop.n, ord.n, deepest, (unsigned long long)sim);
    return fail ? 1 : 0;
}
