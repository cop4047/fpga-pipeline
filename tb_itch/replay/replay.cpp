// RTL side of the capture replay: mdp_itch_top (one clock) compiled with Verilator, fed with the frames of a replay folder
// (scripts/replay_itch_pcap.py) at their start cycles.
//
//   Vmdp_itch_top <folder>        exit code 0 only if every result equals the golden model's; writes the
//                               latency samples (float, ns) to <folder>/rtl_order.f32 and rtl_update.f32
//
// Checked: every top-of-book update, drop, risk reject and order byte, all counters, no FIFO overflow, and for every order that
// the latency the design measures itself equals the one counted here.  The RTL assertions are compiled in.
//
// Time: one loop pass is one clock cycle.  When nothing has moved for QUIET cycles, the time to the next frame is skipped (the
// feed is idle more than 90 % of the time); the pipeline is empty then, so no latency changes.  The comparison
// with the design's own timestamps, which run in simulated cycles, would show it if one did.
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

#include "Vmdp_itch_top.h"
#include "verilated.h"

namespace {
constexpr double NS = 6.4;
constexpr int QUIET = 16;

struct Frame { size_t off; uint32_t len; };
struct Pos { uint32_t frame, byte; };

template <class T> std::vector<T> slurp(const std::string& p) {
    std::ifstream f(p, std::ios::binary | std::ios::ate);
    if (!f) { std::fprintf(stderr, "cannot open %s\n", p.c_str()); std::exit(2); }
    std::vector<T> v(size_t(f.tellg()) / sizeof(T));
    f.seekg(0);
    f.read(reinterpret_cast<char*>(v.data()), std::streamsize(v.size() * sizeof(T)));
    return v;
}

uint64_t hex(const std::string& s, size_t from, size_t bytes) { return std::stoull(s.substr(2 * from, 2 * bytes), nullptr, 16); }

// one expected event stream, compared as it is produced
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

void dump(const std::string& p, const std::vector<double>& v) {
    const std::vector<float> f(v.begin(), v.end());
    std::ofstream(p, std::ios::binary).write(reinterpret_cast<const char*>(f.data()), std::streamsize(f.size() * sizeof(float)));
}

std::string stats(std::vector<double> v) {
    if (v.empty()) return "none";
    std::sort(v.begin(), v.end());
    auto p = [&](double q) { return v[size_t(std::max(1.0, std::ceil(double(v.size()) * q / 100 - 1e-9))) - 1]; };
    char b[256];
    std::snprintf(b, sizeof b, "n=%zu min=%.1f p50=%.1f p99=%.1f p99.9=%.1f max=%.1f ns", v.size(), v[0], p(50), p(99), p(99.9), v.back());
    return b;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) { std::fprintf(stderr, "usage: %s <replay folder>\n", argv[0]); return 2; }
    const std::string dir = argv[1];
    const auto raw = slurp<uint8_t>(dir + "/frames.bin");
    const auto starts = slurp<uint64_t>(dir + "/starts.bin");
    const auto tobpos = slurp<Pos>(dir + "/tobpos.bin"), ordpos = slurp<Pos>(dir + "/ordpos.bin");
    std::vector<Frame> fr;
    for (size_t p = 0; p < raw.size();) {
        uint32_t n;
        std::memcpy(&n, &raw[p], 4);
        fr.push_back({p + 4, n});
        p += 4 + n;
    }
    Stream tob{"TOB", {}}, drop{"DROP", {}}, ord{"ORD", {}}, rej{"REJ", {}};
    std::map<std::string, std::string> cfg;
    std::vector<uint32_t> counts;
    size_t n_open = 0;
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
                else if (t == "OPEN") is >> n_open;
                else if (t == "COUNTS") for (uint32_t x; is >> x;) counts.push_back(x);
            }
        }
    }
    if (fr.size() != starts.size() || tobpos.size() != tob.want.size() || ordpos.size() != ord.want.size() || counts.size() < 11 || counts.size() > 12) {
        std::fprintf(stderr, "%s: files do not belong together\n", dir.c_str());
        return 2;
    }

    VerilatedContext ctx;
    ctx.commandArgs(argc, argv);
    Vmdp_itch_top d{&ctx};
    d.m_tready = 1;                                  // a MAC that takes every beat at once
    auto num = [&](const char* k) { return std::stoull(cfg.at(k)); };
    const auto per_stock = [&](auto& port, const char* k) {          // one value for all stocks, or one per stock with commas between them
        std::istringstream is(cfg.at(k));
        std::string one;
        for (int i = 0; i < 8; i++) { if (i == 0 || is.peek() != EOF) std::getline(is, one, ','); port[i] = uint32_t(std::stoull(one)); }
    };
    d.cfg_md_dport = num("md_dport"); per_stock(d.cfg_base_px, "base_px"); per_stock(d.cfg_buy_px, "buy_px"); d.cfg_qty = num("qty");
    d.cfg_en = num("en"); d.cfg_sig_en = num("sig_en"); d.cfg_sig_edge = num("sig_edge"); d.cfg_max_qty = num("max_qty");
    d.cfg_max_exp = num("max_exp"); per_stock(d.cfg_col_lo, "col_lo"); per_stock(d.cfg_col_hi, "col_hi"); d.risk_kill = num("kill");
    d.cfg_x_guard = cfg.count("x_guard") ? num("x_guard") : 0;          // folders from before 2026-12-27 do not say
    d.cfg_dst_mac = num("dst_mac"); d.cfg_src_mac = num("src_mac"); d.cfg_src_ip = num("src_ip"); d.cfg_dst_ip = num("dst_ip");
    d.cfg_sport = num("sport"); d.cfg_odport = num("o_dport"); d.cfg_tif = num("tif"); d.cfg_min_qty = num("min_qty");
    d.cfg_trading = cfg.count("trading") ? num("trading") : 0xFF;       // folders from before 2026-12-24 do not say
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

    int fail = 0;
    uint64_t sim = 0, t = 0;                        // cycles simulated; cycle on the time axis of starts.bin
    std::vector<uint64_t> tob_t, ord_t;             // edge at which the result was registered / beat 0 was launched
    std::vector<double> hw;
    std::string cur;
    int quiet = 0;
    char b[128];
    auto cycle = [&] {                              // inputs are set; sample everything just before the rising edge
        d.clk = 0; d.eval();
        bool act = d.s_tvalid || d.m_tvalid || d.dbg_msgq_count || d.dbg_ordq_count;
        if (!d.rst) {
            if (d.tap_tob_valid) {
                std::snprintf(b, sizeof b, "TOB %u %d %u %d %u", d.tap_tob_sym, d.tap_tob_bid_vld, d.tap_tob_bid_px, d.tap_tob_ask_vld, d.tap_tob_ask_px);
                tob.got(b); tob_t.push_back(t - 1); act = true;
            }
            if (d.tap_drop_valid) { drop.got("DROP " + std::to_string(d.tap_drop_reason)); act = true; }
            if (d.tap_rej_valid) { rej.got("REJ " + std::to_string(d.tap_rej_sym) + " " + std::to_string(d.tap_rej_reason)); act = true; }
            if (d.lat_valid) hw.push_back(double(d.lat_value) / 256);
            if (d.m_tvalid) {
                if (cur.empty()) { ord_t.push_back(t - 1); cur = "ORD "; }
                for (int i = 0; i < 8; i++) if (d.m_tkeep >> i & 1) { std::snprintf(b, sizeof b, "%02x", unsigned(d.m_tdata >> (8 * i) & 0xFF)); cur += b; }
                if (d.m_tlast) { ord.got(cur); cur.clear(); }
            }
        }
        quiet = act ? 0 : quiet + 1;
        d.clk = 1; d.eval();
        sim++; t++;
    };
    d.rst = 1;
    for (int i = 0; i < 4; i++) cycle();
    d.rst = 0;
    for (int i = 0; i < 10000 && !d.o_ready; i++) cycle();
    if (!d.o_ready) { std::printf("FAIL o_ready never came\n"); return 1; }
    for (int i = 0; i < 100; i++) cycle();

    t = 0;
    for (size_t i = 0; i < fr.size(); i++) {
        while (t < starts[i]) {
            if (quiet >= QUIET) t = starts[i];
            else cycle();
        }
        if (t != starts[i]) { std::printf("FAIL frame %zu cannot start at cycle %llu\n", i, (unsigned long long)starts[i]); return 1; }
        const uint8_t* p = &raw[fr[i].off];
        for (uint32_t k = 0; k < fr[i].len; k += 8) {
            const uint32_t n = std::min(8u, fr[i].len - k);
            uint64_t x = 0;
            std::memcpy(&x, p + k, n);
            d.s_tdata = x; d.s_tkeep = (1u << n) - 1; d.s_tvalid = 1; d.s_tlast = k + 8 >= fr[i].len;
            d.s_tuser = !d.s_tlast;                  // only the last beat's value means anything: 0 = intact
            cycle();
        }
        d.s_tvalid = 0; d.s_tlast = 0;
    }
    for (int i = 0; i < 400 || quiet < QUIET; i++) cycle();

    for (Stream* s : {&tob, &drop, &ord, &rej}) fail += !s->ok();
    counts.resize(12);                               // folders from before 2026-12-25 do not have the last one: 0
    const uint32_t got[12] = {d.cnt_frm_good, d.cnt_frm_bad, d.cnt_msg, d.cnt_ign, d.cnt_gap, d.cnt_dup, d.cnt_hb, d.cnt_eos, d.cnt_trunc, d.cnt_drop, d.cnt_ord, d.cnt_far};
    for (int i = 0; i < 12; i++)
        if (got[i] != counts[i]) { std::printf("FAIL counter %d: rtl=%u model=%u\n", i, got[i], counts[i]); fail++; }
    if (d.cnt_ovf) { std::printf("FAIL %u FIFO overflows\n", d.cnt_ovf); fail++; }
    if (d.cnt_fcs) { std::printf("FAIL %u frames counted as damaged\n", d.cnt_fcs); fail++; }
    if (fail) { std::printf("REPLAY FAILED\n"); return 1; }

    // latency: edge that captured the last byte of the message -> edge that produced the result
    auto lat = [&](const std::vector<uint64_t>& when, const std::vector<Pos>& pos, size_t i) { return double(when[i] - (starts[pos[i].frame] + pos[i].byte / 8)); };
    std::vector<double> lt, lo;
    for (size_t i = 0; i < tob_t.size(); i++) if (tobpos[i].frame >= n_open) lt.push_back(NS * lat(tob_t, tobpos, i));
    for (size_t i = 0; i < ord_t.size(); i++) {
        const double x = NS * lat(ord_t, ordpos, i);
        if (hw.size() != ord_t.size() || std::fabs(x - hw[i]) > 0.01) { std::printf("FAIL order %zu: the design measured another latency than %.1f ns\n", i, x); return 1; }
        if (ordpos[i].frame >= n_open) lo.push_back(x);
    }
    dump(dir + "/rtl_order.f32", lo);
    dump(dir + "/rtl_update.f32", lt);
    const std::string so = stats(lo), st = stats(lt);
    std::printf("REPLAY PASSED: %zu frames, %zu updates, %zu drops, %zu orders identical to the model; %llu cycles simulated\n order  %s\n update %s\n",
                fr.size(), tob.n, drop.n, ord.n, (unsigned long long)sim, so.c_str(), st.c_str());
    return 0;
}
