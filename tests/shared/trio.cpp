// The RTL (rtl/mdp_itch_top.sv, Verilator, one clock) and the C++ port (baseline/cpu_itch50.cpp) on the same small cases.  trio.py writes the
// cases to stdin, runs the Python model on the same frames and compares.
//
//   cfg KEY VALUE     as in the expected.txt of a replay folder; stays in force for the following cases
//   case              a new case; both start from reset with an empty book
//   gap N             N idle cycles in front of the next frame
//   frame HEX         next frame
//   end               run it; prints one block for each of the two: "rtl" or "cpp", then the lines of expected.txt: TOB, DROP, REJ, ORD, COUNTS
//
// The Makefile compiles the assertions inside the RTL in for some of the runs; one that fails ends the program with an error.
#include <iostream>
#include <map>
#include <memory>

#include "Vmdp_itch_top.h"
#include "verilated.h"

#define main cpu_itch50_main                 // the port itself, not a copy of it
#include "../../baseline/cpu_itch50.cpp"
#undef main

namespace {
using Bytes = std::vector<uint8_t>;
using Keys = std::map<std::string, std::string>;
struct Frame { Bytes b; int gap; };

Bytes unhex(const std::string& s) {
    Bytes v(s.size() / 2);
    for (size_t i = 0; i < v.size(); i++) v[i] = uint8_t(hexval(s[2 * i]) * 16 + hexval(s[2 * i + 1]));
    return v;
}
uint64_t be(const Bytes& b, size_t at, size_t n) { uint64_t v = 0; for (size_t i = 0; i < n; i++) v = v << 8 | b.at(at + i); return v; }
uint64_t num(const Keys& k, const char* n) { return std::stoull(k.at(n)); }

void print(const char* who, const CheckSink& s, const Counters& k) {
    std::printf("%s\n", who);
    for (const auto* v : {&s.tob, &s.drop, &s.rej, &s.ord}) for (const std::string& l : *v) std::printf("%s\n", l.c_str());
    std::printf("COUNTS %u %u %u %u %u %u %u %u %u %u %u %u\n", k.frm_good, k.frm_bad, k.msgs, k.ignored, k.gaps, k.dups, k.heartbeats, k.eos, k.trunc, k.drops, k.orders, k.far);
}

void run_cpp(const Keys& k, const std::vector<Frame>& frames) {
    Cfg c;
    c.base_px = per_stock(k.at("base_px")); c.buy_px = per_stock(k.at("buy_px")); c.x_guard = num(k, "x_guard"); c.qty = uint32_t(num(k, "qty")); c.en = num(k, "en");
    c.sig_en = num(k, "sig_en"); c.sig_edge = uint32_t(num(k, "sig_edge")); c.max_qty = uint32_t(num(k, "max_qty")); c.max_exp = uint32_t(num(k, "max_exp"));
    c.col_lo = per_stock(k.at("col_lo")); c.col_hi = per_stock(k.at("col_hi")); c.kill = num(k, "kill"); c.md_dport = uint16_t(num(k, "md_dport"));
    c.dst_mac = num(k, "dst_mac"); c.src_mac = num(k, "src_mac"); c.src_ip = uint32_t(num(k, "src_ip")); c.dst_ip = uint32_t(num(k, "dst_ip"));
    c.sport = uint16_t(num(k, "sport")); c.o_dport = uint16_t(num(k, "o_dport")); c.tif = uint32_t(num(k, "tif")); c.min_qty = uint32_t(num(k, "min_qty"));
    c.trading = uint32_t(num(k, "trading"));
    const Bytes o = unhex(k.at("ouch")), s = unhex(k.at("session"));
    std::copy(o.begin(), o.end(), c.ouch);
    std::copy(s.begin(), s.end(), c.session);
    for (int i = 0; i < N_SYM; i++) c.watch[i] = be(unhex(k.at("watch" + std::to_string(i))), 0, 8);
    static Pipeline<CheckSink>* p = nullptr;                                 // 100 KB: not on the stack
    delete p;
    p = new Pipeline<CheckSink>(c);
    CheckSink sink;
    for (const Frame& f : frames) {
        Bytes b = f.b;
        b.resize(b.size() + 64);                                             // the port may be given a longer buffer, but not a longer length
        p->frame(b.data(), f.b.size(), sink);
    }
    print("cpp", sink, p->k);
}

struct Rtl {
    VerilatedContext ctx;
    Vmdp_itch_top d{&ctx};
    CheckSink s;
    Bytes order;
    int quiet = 0;

    void configure(const Keys& k) {
        const auto prices = [&](auto& port, const char* n) { const PerStock p = per_stock(k.at(n)); for (size_t i = 0; i < size_t(N_SYM); i++) port[i] = p[i]; };
        d.cfg_md_dport = SData(num(k, "md_dport")); prices(d.cfg_base_px, "base_px"); prices(d.cfg_buy_px, "buy_px"); d.cfg_x_guard = num(k, "x_guard") != 0; d.cfg_qty = IData(num(k, "qty"));
        d.cfg_en = num(k, "en") != 0; d.cfg_sig_en = num(k, "sig_en") != 0; d.cfg_sig_edge = CData(num(k, "sig_edge")); d.cfg_max_qty = IData(num(k, "max_qty"));
        d.cfg_max_exp = IData(num(k, "max_exp")); prices(d.cfg_col_lo, "col_lo"); prices(d.cfg_col_hi, "col_hi"); d.risk_kill = num(k, "kill") != 0;
        d.cfg_dst_mac = num(k, "dst_mac"); d.cfg_src_mac = num(k, "src_mac"); d.cfg_src_ip = IData(num(k, "src_ip")); d.cfg_dst_ip = IData(num(k, "dst_ip"));
        d.cfg_sport = SData(num(k, "sport")); d.cfg_odport = SData(num(k, "o_dport")); d.cfg_tif = IData(num(k, "tif")); d.cfg_min_qty = IData(num(k, "min_qty"));
        d.cfg_trading = CData(num(k, "trading"));
        const Bytes s10 = unhex(k.at("session")), o = unhex(k.at("ouch"));
        d.cfg_session[0] = IData(be(s10, 6, 4)); d.cfg_session[1] = IData(be(s10, 2, 4)); d.cfg_session[2] = IData(be(s10, 0, 2));
        for (int i = 0; i < 8; i++) {
            const Bytes w = unhex(k.at("watch" + std::to_string(i)));
            d.cfg_watch[2 * i] = IData(be(w, 4, 4)); d.cfg_watch[2 * i + 1] = IData(be(w, 0, 4));
        }
        d.cfg_tok_prefix = be(o, 0, 6); d.cfg_firm = IData(be(o, 6, 4)); d.cfg_display = o[10]; d.cfg_capacity = o[11]; d.cfg_iso = o[12]; d.cfg_cross = o[13]; d.cfg_customer = o[14];
        uint32_t c = 0x4500 + 77 + 0x4000 + 0x4011 + (d.cfg_src_ip >> 16) + (d.cfg_src_ip & 0xFFFF) + (d.cfg_dst_ip >> 16) + (d.cfg_dst_ip & 0xFFFF);
        while (c >> 16) c = (c & 0xFFFF) + (c >> 16);
        d.cfg_ip_csum = SData(~c);
        d.cfg_ptp_inc = 0x666666666ULL;
    }
    void cycle() {                                                           // inputs are set; outputs are read just before the rising edge
        d.clk = 0;
        d.eval();
        bool busy = d.s_tvalid || d.m_tvalid || d.dbg_msgq_count || d.dbg_ordq_count;
        if (!d.rst) {
            if (d.tap_tob_valid) { s.on_tob(d.tap_tob_sym, d.tap_tob_bid_vld, d.tap_tob_bid_px, d.tap_tob_ask_vld, d.tap_tob_ask_px); busy = true; }
            if (d.tap_drop_valid) { s.on_drop(d.tap_drop_reason); busy = true; }
            if (d.tap_rej_valid) { s.on_reject(d.tap_rej_sym, d.tap_rej_reason); busy = true; }
            if (d.m_tvalid) {
                for (int i = 0; i < 8; i++) if (d.m_tkeep >> i & 1) order.push_back(uint8_t(d.m_tdata >> (8 * i)));
                if (d.m_tlast) {
                    if (order.size() != ORDER_FRAME_LEN) { std::fprintf(stderr, "order frame of %zu bytes\n", order.size()); std::exit(3); }
                    s.on_order(order.data());
                    order.clear();
                }
            }
        }
        quiet = busy ? 0 : quiet + 1;
        d.clk = 1;
        d.eval();
    }
    void run(const Keys& k, const std::vector<Frame>& frames) {
        configure(k);
        d.s_tvalid = 0; d.s_tuser = 0;                                       // every packet with a good checksum
        d.m_tready = 1;                                                      // a MAC that takes every beat at once
        d.rst = 1;
        for (int i = 0; i < 4; i++) cycle();
        d.rst = 0;
        s = CheckSink{};
        order.clear();
        for (int i = 0; !d.o_ready; i++) { cycle(); if (i > 10000) { std::fprintf(stderr, "o_ready never came\n"); std::exit(3); } }
        for (int i = 0; i < 140; i++) cycle();                               // the tables of prices and thresholds
        for (const Frame& f : frames) {
            for (int i = 0; i < f.gap; i++) cycle();
            for (size_t at = 0; at < f.b.size(); at += 8) {
                const size_t n = std::min<size_t>(8, f.b.size() - at);
                uint64_t x = 0;
                std::memcpy(&x, &f.b[at], n);
                d.s_tdata = x; d.s_tkeep = CData((1u << n) - 1); d.s_tvalid = 1; d.s_tlast = at + 8 >= f.b.size();
                cycle();
            }
            d.s_tvalid = 0; d.s_tlast = 0;
        }
        quiet = 0;
        while (quiet < 32) cycle();
        if (d.cnt_ovf) { std::fprintf(stderr, "a FIFO overflowed: too many orders for this harness\n"); std::exit(3); }
        Counters c;
        c.frm_good = d.cnt_frm_good; c.frm_bad = d.cnt_frm_bad; c.msgs = d.cnt_msg; c.ignored = d.cnt_ign; c.gaps = d.cnt_gap; c.dups = d.cnt_dup;
        c.heartbeats = d.cnt_hb; c.eos = d.cnt_eos; c.trunc = d.cnt_trunc; c.drops = d.cnt_drop; c.orders = d.cnt_ord; c.far = d.cnt_far;
        print("rtl", s, c);
    }
};
}  // namespace

int main() {
    std::ios::sync_with_stdio(false);
    auto rtl = std::make_unique<Rtl>();
    Keys keys;
    std::vector<Frame> frames;
    std::string line, word;
    int gap = 0;
    while (std::getline(std::cin, line)) {
        std::istringstream is(line);
        is >> word;
        if (word == "cfg") { std::string k, v; is >> k >> v; keys[k] = v; }
        else if (word == "case") { frames.clear(); gap = 0; }
        else if (word == "gap") is >> gap;
        else if (word == "frame") { std::string h; is >> h; frames.push_back({unhex(h), gap}); gap = 0; }
        else if (word == "end") { std::printf("case\n"); rtl->run(keys, frames); run_cpp(keys, frames); }
        else { std::fprintf(stderr, "what is \"%s\"?\n", line.c_str()); return 2; }
    }
    return 0;
}
