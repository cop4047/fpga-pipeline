// One design against one folder of traffic: every result against the golden model, and the latency of every book update.
//
//   bench <folder with frames.bin and starts.bin> <expected.txt> <file for the latencies, u32 cycles>     prints one line of name=value
//
// Latency: from the edge that captures the last byte of a message to the edge that registers the new best bid and ask, as in docs/LATENCY_REPORT.md.  Taken
// from the time stamp that the design itself carries along with the message, so it stays right when messages are lost.  Frames in front of the
// measurement (OPEN in expected.txt) only fill the book.  After a lost message the results can no longer be compared; then `wrong` counts nothing.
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
#include "Vmdp_itch_top___024root.h"
#include "verilated.h"

template <class T> static std::vector<T> slurp(const std::string& p) {
    std::ifstream f(p, std::ios::binary | std::ios::ate);
    if (!f) { std::fprintf(stderr, "cannot open %s\n", p.c_str()); std::exit(2); }
    std::vector<T> v(size_t(f.tellg()) / sizeof(T));
    f.seekg(0);
    f.read(reinterpret_cast<char*>(v.data()), std::streamsize(v.size() * sizeof(T)));
    return v;
}
static uint64_t hex(const std::string& s, size_t from, size_t bytes) { return std::stoull(s.substr(2 * from, 2 * bytes), nullptr, 16); }

struct Stream {
    std::vector<std::string> want;
    size_t n = 0, bad = 0;
    void got(const std::string& s) { bad += n >= want.size() || want[n] != s; n++; }
    size_t wrong() const { return bad + (want.size() > n ? want.size() - n : 0); }
};

int main(int argc, char** argv) {
    if (argc != 4) return 2;
    const std::string dir = argv[1];
    const auto raw = slurp<uint8_t>(dir + "/frames.bin");
    const auto starts = slurp<uint64_t>(dir + "/starts.bin");
    std::vector<std::pair<size_t, uint32_t>> fr;
    for (size_t p = 0; p < raw.size();) {
        uint32_t n;
        std::memcpy(&n, &raw[p], 4);
        fr.push_back({p + 4, n});
        p += 4 + n;
    }
    Stream tob, drop, ord;
    std::map<std::string, std::string> cfg;
    size_t n_open = 0;
    std::ifstream ex(argv[2]);
    if (!ex || fr.size() != starts.size()) { std::fprintf(stderr, "%s: cannot use %s\n", dir.c_str(), argv[2]); return 2; }
    for (std::string l; std::getline(ex, l);) {
        if (!l.rfind("TOB ", 0)) tob.want.push_back(l);
        else if (!l.rfind("DROP ", 0)) drop.want.push_back(l);
        else if (!l.rfind("ORD ", 0)) ord.want.push_back(l);
        else {
            std::istringstream is(l);
            std::string t, k, v;
            is >> t;
            if (t == "CFG") { is >> k >> v; cfg[k] = v; }
            else if (t == "OPEN") is >> n_open;
        }
    }
    VerilatedContext ctx;
    ctx.assertOn(true);
    Vmdp_itch_top d{&ctx};
    auto num = [&](const char* k) { return std::stoull(cfg.at(k)); };
    d.cfg_md_dport = num("md_dport"); d.cfg_base_px = num("base_px"); d.cfg_buy_px = num("buy_px"); d.cfg_qty = num("qty");
    d.cfg_en = num("en"); d.cfg_sig_en = num("sig_en"); d.cfg_sig_edge = num("sig_edge"); d.cfg_max_qty = num("max_qty");
    d.cfg_max_exp = num("max_exp"); d.cfg_col_lo = num("col_lo"); d.cfg_col_hi = num("col_hi"); d.risk_kill = num("kill");
    d.cfg_dst_mac = num("dst_mac"); d.cfg_src_mac = num("src_mac"); d.cfg_src_ip = num("src_ip"); d.cfg_dst_ip = num("dst_ip");
    d.cfg_sport = num("sport"); d.cfg_odport = num("o_dport"); d.cfg_tif = num("tif"); d.cfg_min_qty = num("min_qty");
#ifdef TODAY
    d.cfg_trading = cfg.count("trading") ? num("trading") : 0xFF;
#endif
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

    std::vector<uint32_t> lat;
    uint64_t t = 0, stamp = 0, now = 0, from = ~0ull, msgs = 0, lost = 0, first_lost = 0, peak = 0;
    int quiet = 0;
    std::string cur;
    char b[128];
    auto cycle = [&] {                              // inputs are set; sample everything just before the rising edge
        d.clk = 0; d.eval();
        bool act = d.s_tvalid || d.m_tvalid || d.dbg_msgq_count || d.dbg_ordq_count;
        if (!d.rst) {
            const auto* r = d.rootp;
            peak = std::max<uint64_t>(peak, d.dbg_msgq_count);
            if (r->mdp_itch_top__DOT__mq_ovf && !lost++) first_lost = msgs;       // comes one cycle after the message
            msgs += r->mdp_itch_top__DOT__f_valid;
            if (d.tap_tob_valid) {
                std::snprintf(b, sizeof b, "TOB %u %d %u %d %u", d.tap_tob_sym, d.tap_tob_bid_vld, d.tap_tob_bid_px, d.tap_tob_ask_vld, d.tap_tob_ask_px);
                tob.got(b); act = true;
                if (stamp >= from) lat.push_back(uint32_t(std::lround(double(now - stamp) / 1638.4)));       // the values of the cycle before: the edge between is the update
            }
            if (d.tap_drop_valid) { drop.got("DROP " + std::to_string(d.tap_drop_reason)); act = true; }
            if (d.m_tvalid) {
                if (cur.empty()) cur = "ORD ";
                for (int i = 0; i < 8; i++) if (d.m_tkeep >> i & 1) { std::snprintf(b, sizeof b, "%02x", unsigned(d.m_tdata >> (8 * i) & 0xFF)); cur += b; }
                if (d.m_tlast) { ord.got(cur); cur.clear(); }
            }
            stamp = r->STAMP;
            now = d.ptp_time >> 24;                 // 32 bits of ns and 8 below, like the stamp
        }
        quiet = act ? 0 : quiet + 1;
        d.clk = 1; d.eval();
        t++;
    };
    d.rst = 1;
    for (int i = 0; i < 4; i++) cycle();
    d.rst = 0;
    for (int i = 0; i < 10000 && !d.o_ready; i++) cycle();
    for (int i = 0; i < 200; i++) cycle();
    if (!d.o_ready) { std::printf("never ready\n"); return 1; }
    t = 0;
    for (size_t i = 0; i < fr.size(); i++) {
        while (t < starts[i]) {
            if (quiet >= 16) t = starts[i];         // the pipeline is empty: skip the time to the next frame
            else cycle();
        }
        if (t != starts[i]) { std::printf("frame %zu cannot start in its cycle\n", i); return 1; }
        if (i == n_open) from = d.ptp_time >> 24;
        const uint8_t* p = &raw[fr[i].first];
        for (uint32_t k = 0; k < fr[i].second; k += 8) {
            const uint32_t n = std::min(8u, fr[i].second - k);
            uint64_t x = 0;
            std::memcpy(&x, p + k, n);
            d.s_tdata = x; d.s_tkeep = (1u << n) - 1; d.s_tvalid = 1; d.s_tlast = k + 8 >= fr[i].second;
#ifdef TODAY
            d.s_tuser = !d.s_tlast;
#endif
            cycle();
        }
        d.s_tvalid = 0; d.s_tlast = 0;
    }
    for (int i = 0; i < 400 || quiet < 16; i++) cycle();
    std::ofstream(argv[3], std::ios::binary).write(reinterpret_cast<const char*>(lat.data()), std::streamsize(lat.size() * 4));
    std::printf("msgs=%llu lost=%llu first_lost=%llu peak=%llu updates=%zu orders=%zu wrong=%zu ovf=%u\n", (unsigned long long)msgs, (unsigned long long)lost,
                (unsigned long long)first_lost, (unsigned long long)peak, tob.n, ord.n, lost ? size_t(0) : tob.wrong() + drop.wrong() + ord.wrong(), unsigned(d.cnt_ovf));
    return 0;
}
