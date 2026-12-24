// Wire-to-wire simulation: the frames of a replay folder (scripts/replay_itch_pcap.py or gen_cases.py) as 10GBASE-R blocks into
// w2w_top, and the order frames back out of its 10GBASE-R output.  The 64b/66b coding, scrambler and checksum on this side are
// written here from IEEE 802.3 clause 49 and share nothing with the MAC, so both have to agree.
//
//   Vw2w_top <folder> [--lane4] [--badfcs FRAME] [--samples FILE] [--direct] [--break N] [--enable-at FRAME] [--shadow-wrong N]
//     --lane4     every second frame starts in lane 4 (if the gap allows it) instead of lane 0
//     --badfcs N  frame N goes out with a wrong checksum; a receiver has to discard it
//     --direct    m_axis wired straight to the MAC, without the bypass FIFO
//     --break N   plants fault N in the shadow trigger (fast_trigger.sv)
//     --enable-at N     the trigger is off until frame N starts
//     --shadow-wrong N  the shadow trigger has to be wrong exactly N times (default 0) while the design itself is right
//     --samples   per order: type, wire lane of the message's last byte, start lane, cycles in RX / design / TX, ns
//
// Exit code 0 only if every order frame on the wire is valid 10GBASE-R with a good checksum and equals the golden model's, in order,
// nothing was lost in front of the MAC, and the shadow trigger (fast_trigger.sv) disagreed with the book as often as expected: never.
//
// Time.  Edge n captures receive block n, and a transmit block "launched at edge m" leaves its register there.  With an ideal
// transceiver a block is captured the moment its last bit arrives, and its first bit leaves the moment it is launched.  So
//   digital wire to wire = (m - n) * 6.4 ns + bits of the receive block behind the message's last bit
//                          + bits of the transmit block in front of the frame's first bit,
// from the last bit of the message to the first bit of the destination address (the preamble is 8 bytes earlier).  A real
// transceiver is added in scripts/moonshot_budget.py.  Idle time is shortened to QUIET cycles, when the pipeline is empty.
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

#include "Vw2w_top.h"
#include "verilated.h"

namespace {
constexpr double CYCLE = 6.4, UI = CYCLE / 66;
constexpr uint64_t QUIET = 16;                            // the next trigger is then 29 cycles away or more; an order is gone after 25

struct Pos { uint32_t frame, byte; };
struct Ch { bool ctl; uint8_t v; };                       // one XGMII lane
constexpr Ch IDLE{true, 0x07}, START{true, 0xFB}, TERM{true, 0xFD}, ERR{true, 0xFE};

template <class T> std::vector<T> slurp(const std::string& p) {
    std::ifstream f(p, std::ios::binary | std::ios::ate);
    if (!f) { std::fprintf(stderr, "cannot open %s\n", p.c_str()); std::exit(2); }
    std::vector<T> v(size_t(f.tellg()) / sizeof(T));
    f.seekg(0);
    f.read(reinterpret_cast<char*>(v.data()), std::streamsize(v.size() * sizeof(T)));
    return v;
}
uint64_t hex(const std::string& s, size_t from, size_t bytes) { return std::stoull(s.substr(2 * from, 2 * bytes), nullptr, 16); }

uint32_t crc32(const uint8_t* p, size_t n) {              // Ethernet FCS, sent least significant byte first
    uint32_t c = ~0u;
    for (size_t i = 0; i < n; i++) {
        c ^= p[i];
        for (int k = 0; k < 8; k++) c = c >> 1 ^ (c & 1 ? 0xEDB88320u : 0);
    }
    return ~c;
}

// x^58 + x^39 + 1, self-synchronising, bit 0 first
struct Scrambler {
    uint64_t s = ~0ull >> 6;
    uint64_t run(uint64_t d, bool descramble) {
        uint64_t o = 0;
        for (int i = 0; i < 64; i++) {
            const uint64_t in = d >> i & 1, out = in ^ (s >> 38 & 1) ^ (s >> 57 & 1);
            o |= out << i;
            s = (s << 1 | (descramble ? in : out)) & (~0ull >> 6);
        }
        return o;
    }
};

struct Block { unsigned hdr; uint64_t d; };               // hdr 2 = data, 1 = control (bit 0 is sent first)
constexpr uint8_t TERM_TYPE[8] = {0x87, 0x99, 0xAA, 0xB4, 0xCC, 0xD2, 0xE1, 0xFF};

Block encode(const Ch* c) {
    int nctl = 0, term = -1;
    for (int i = 0; i < 8; i++) { nctl += c[i].ctl; if (c[i].ctl && c[i].v == TERM.v) term = i; }
    uint64_t d = 0;
    if (!nctl) { for (int i = 0; i < 8; i++) d |= uint64_t(c[i].v) << 8 * i; return {2, d}; }
    if (term >= 0) { d = TERM_TYPE[term]; for (int i = 0; i < term; i++) d |= uint64_t(c[i].v) << 8 * (i + 1); return {1, d}; }
    if (c[0].ctl && c[0].v == START.v) { d = 0x78; for (int i = 1; i < 8; i++) d |= uint64_t(c[i].v) << 8 * i; return {1, d}; }
    if (c[4].ctl && c[4].v == START.v) { d = 0x33; for (int i = 5; i < 8; i++) d |= uint64_t(c[i].v) << 8 * i; return {1, d}; }
    return {1, 0x1E};                                     // idle
}

bool decode(Block b, Ch* c) {                             // false: not a legal block for a link that only carries frames and idle
    for (int i = 0; i < 8; i++) c[i] = IDLE;
    if (b.hdr == 2) { for (int i = 0; i < 8; i++) c[i] = {false, uint8_t(b.d >> 8 * i)}; return true; }
    if (b.hdr != 1) return false;
    const uint8_t t = b.d & 0xFF;
    if (t == 0x1E) { if (b.d >> 8) { for (int i = 0; i < 8; i++) c[i] = ERR; } return !(b.d >> 8); }
    if (t == 0x78) { c[0] = START; for (int i = 1; i < 8; i++) c[i] = {false, uint8_t(b.d >> 8 * i)}; return true; }
    if (t == 0x33) { c[4] = START; for (int i = 5; i < 8; i++) c[i] = {false, uint8_t(b.d >> 8 * i)}; return true; }
    for (int k = 0; k < 8; k++) if (t == TERM_TYPE[k]) {
        for (int i = 0; i < k; i++) c[i] = {false, uint8_t(b.d >> 8 * (i + 1))};
        c[k] = TERM;
        return true;
    }
    return false;
}

// place of lane `l` inside its 66-bit block: bits in front of the byte / behind it
double ui_before(int l) { return 2 + 8 * l; }
double ui_behind(int l) { return 66 - 2 - 8 * (l + 1); }

void line(const char* what, std::vector<double> v) {
    if (v.empty()) { std::printf("  %-34s none\n", what); return; }
    std::sort(v.begin(), v.end());
    double s = 0;
    for (double x : v) s += x;
    std::printf("  %-34s n=%zu  min %.2f  mean %.2f  p50 %.2f  max %.2f\n", what, v.size(), v[0], s / double(v.size()), v[(v.size() - 1) / 2], v.back());
}
}  // namespace

int main(int argc, char** argv) {
    std::string dir, samples;
    bool lane4 = false, direct = false;
    long badfcs = -1, brk = 0, enable_at = -1, shadow_wrong = 0;
    for (int i = 1; i < argc; i++) {
        const std::string a = argv[i];
        if (a == "--lane4") lane4 = true;
        else if (a == "--direct") direct = true;
        else if (a == "--break" && i + 1 < argc) brk = std::atol(argv[++i]);
        else if (a == "--badfcs" && i + 1 < argc) badfcs = std::atol(argv[++i]);
        else if (a == "--enable-at" && i + 1 < argc) enable_at = std::atol(argv[++i]);
        else if (a == "--shadow-wrong" && i + 1 < argc) shadow_wrong = std::atol(argv[++i]);
        else if (a == "--samples" && i + 1 < argc) samples = argv[++i];
        else dir = a;
    }
    if (dir.empty()) { std::fprintf(stderr, "usage: %s <replay folder> [--lane4] [--badfcs N] [--samples FILE] [--direct] [--break N] [--enable-at N] [--shadow-wrong N]\n", argv[0]); return 2; }

    // ---- replay folder
    const auto raw = slurp<uint8_t>(dir + "/frames.bin");
    const auto starts = slurp<uint64_t>(dir + "/starts.bin");
    const auto ordpos = slurp<Pos>(dir + "/ordpos.bin");
    std::vector<std::vector<uint8_t>> fr;
    for (size_t p = 0; p < raw.size();) {
        uint32_t n;
        std::memcpy(&n, &raw[p], 4);
        fr.emplace_back(raw.begin() + long(p) + 4, raw.begin() + long(p) + 4 + n);
        p += 4 + n;
    }
    std::map<std::string, std::string> cfg;
    std::vector<std::string> want;
    size_t n_tob = 0, n_drop = 0, n_rej = 0;
    {
        std::ifstream f(dir + "/expected.txt");
        for (std::string l; std::getline(f, l);) {
            std::istringstream is(l);
            std::string t, k, v;
            is >> t;
            if (t == "CFG") { is >> k >> v; cfg[k] = v; }
            else if (t == "ORD") { is >> v; want.push_back(v); }
            else if (t == "TOB") n_tob++;
            else if (t == "DROP") n_drop++;
            else if (t == "REJ") n_rej++;
        }
    }
    if (fr.size() != starts.size() || want.size() != ordpos.size()) { std::fprintf(stderr, "%s: files do not belong together\n", dir.c_str()); return 2; }

    // ---- wire: byte position of every start character, gaps longer than QUIET cycles shortened
    std::vector<uint64_t> sop(fr.size());
    uint64_t end = 0, prev_real = 0;                      // cycle after the previous frame's last beat, on both time axes
    for (size_t i = 0; i < fr.size(); i++) {
        const uint64_t gap = i ? starts[i] - prev_real : QUIET, beats = (fr[i].size() + 7) / 8;
        const uint64_t next_gap = i + 1 < fr.size() ? starts[i + 1] - (starts[i] + beats) : QUIET;
        if (gap < 3) { std::fprintf(stderr, "frame %zu starts before the previous one has left the wire\n", i); return 2; }
        const uint64_t s = end + std::min(gap, QUIET);
        sop[i] = 8 * (s - 1) + (lane4 && i % 2 && next_gap > 3 ? 4 : 0);
        end = s + beats;
        prev_real = starts[i] + beats;
        uint32_t c = crc32(fr[i].data(), fr[i].size()) ^ (long(i) == badfcs ? 1u : 0u);
        for (int k = 0; k < 4; k++) fr[i].push_back(uint8_t(c >> 8 * k));
    }

    // ---- design
    VerilatedContext ctx;
    ctx.commandArgs(argc, argv);
    Vw2w_top d{&ctx};
    d.tb_txfifo = !direct;
    d.tb_break = uint8_t(brk);
    auto num = [&](const char* k) { return std::stoull(cfg.at(k)); };
    d.cfg_md_dport = num("md_dport"); d.cfg_base_px = num("base_px"); d.cfg_buy_px = num("buy_px"); d.cfg_qty = num("qty");
    d.cfg_en = num("en"); d.cfg_sig_en = num("sig_en"); d.cfg_sig_edge = num("sig_edge"); d.cfg_max_qty = num("max_qty");
    d.cfg_max_exp = num("max_exp"); d.cfg_col_lo = num("col_lo"); d.cfg_col_hi = num("col_hi"); d.risk_kill = num("kill");
    d.cfg_dst_mac = num("dst_mac"); d.cfg_src_mac = num("src_mac"); d.cfg_src_ip = num("src_ip"); d.cfg_dst_ip = num("dst_ip");
    d.cfg_sport = num("sport"); d.cfg_odport = num("o_dport"); d.cfg_tif = num("tif"); d.cfg_min_qty = num("min_qty");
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

    // ---- one loop pass = one clock edge
    Scrambler stx, srx;
    int fail = 0;
    uint64_t edge = 0;                                    // edge n captures receive block n
    long base = -1;                                       // receive block that holds wire byte 0
    size_t cur = 0;                                       // frame on the wire
    std::vector<uint64_t> rx_first;                       // per frame: edge at which mdp_itch_top captures its first beat
    std::vector<uint32_t> rx_beats;
    std::vector<uint64_t> ord_launch;                     // per order: edge that launches beat 0 on m_axis
    std::vector<double> hw;
    std::vector<uint8_t> tx;                              // order frame being received
    struct Out { uint64_t launch; int lane; bool ok; std::string hexs; };
    std::vector<Out> out;
    Out now{};
    int st = 0;                                           // 0 between frames, else bytes since the start character
    bool rx_open = false, ord_open = false;
    uint64_t lost = 0, bad_block = 0, bad_ifg = 0, bad_seen = 0, last_term = 0;
    std::map<uint64_t, uint64_t> rx_bad_at;               // edge that captures the beat flagged by the MAC
    uint64_t n_t = 0, n_d = 0, n_r = 0;

    auto pass = [&](bool traffic) {
        Ch c[8];
        for (int i = 0; i < 8; i++) c[i] = IDLE;
        if (traffic) {
            if (base < 0) base = long(edge);
            const uint64_t p = 8 * (edge - uint64_t(base));
            for (int i = 0; i < 8; i++) {
                while (cur < fr.size() && p + i > sop[cur] + 8 + fr[cur].size()) cur++;     // behind the terminate character
                if (cur >= fr.size() || p + i < sop[cur]) continue;
                const uint64_t k = p + i - sop[cur];
                c[i] = k == 0 ? START : k < 7 ? Ch{false, 0x55} : k == 7 ? Ch{false, 0xD5} : k < 8 + fr[cur].size() ? Ch{false, fr[cur][k - 8]} : TERM;
            }
        }
        if (enable_at >= 0) d.cfg_en = base >= 0 && 8 * (edge - uint64_t(base)) >= sop.at(size_t(enable_at));     // the pipeline is empty then
        const Block b = encode(c);
        d.serdes_rx_hdr = b.hdr;
        d.serdes_rx_data = stx.run(b.d, false);
        d.clk = 0; d.eval();
        // outputs before edge `edge`: launched at edge - 1
        if (!d.rst) {
            if (d.rx_v) {
                if (!rx_open) { rx_first.push_back(edge); rx_beats.push_back(0); }
                rx_beats.back()++;
                if (edge != rx_first.back() + rx_beats.back() - 1) { if (!fail++) std::printf("FAIL the MAC delivered a frame with a gap\n"); }
                rx_open = !d.rx_last;
                if (d.rx_last && d.rx_bad) { bad_seen++; rx_bad_at[rx_first.size() - 1] = edge; }
            }
            if (d.ord_v) { if (!ord_open) ord_launch.push_back(edge - 1); ord_open = !d.ord_last; }
            if (d.lat_valid) hw.push_back(double(d.lat_value) / 256);
            lost += d.lost; n_t += d.tap_tob_valid; n_d += d.tap_drop_valid; n_r += d.tap_rej_valid;
        }
        const Block t{unsigned(d.serdes_tx_hdr), srx.run(d.serdes_tx_data, true)};
        if (traffic) {
            const bool legal = decode(t, c);
            bad_block += !legal;
            for (int i = 0; i < 8; i++) {
                const uint64_t at = 8 * (edge - 1) + uint64_t(i);
                if (st == 0) {
                    if (c[i].ctl && c[i].v == START.v) {
                        if (last_term && at - last_term < 9) bad_ifg++;         // 12 on average; 9 is the least with deficit idle count
                        st = 1; now = {0, 0, true, ""}; tx.clear();
                    }
                } else if (c[i].ctl) {                                          // end of the frame: clean only with a terminate character
                    now.ok = now.ok && c[i].v == TERM.v && tx.size() > 4;
                    if (now.ok) {
                        const size_t n = tx.size() - 4;
                        uint32_t f;
                        std::memcpy(&f, &tx[n], 4);
                        now.ok = f == crc32(tx.data(), n);
                        tx.resize(n);
                    }
                    char h[3];
                    for (uint8_t x : tx) { std::snprintf(h, sizeof h, "%02x", x); now.hexs += h; }
                    out.push_back(now);
                    last_term = at; st = 0;
                } else {
                    if (st < 8) now.ok = now.ok && c[i].v == (st == 7 ? 0xD5 : 0x55);
                    else { if (st == 8) { now.launch = edge - 1; now.lane = i; } tx.push_back(c[i].v); }
                    st++;
                }
            }
        }
        d.clk = 1; d.eval();
        edge++;
    };
    d.rst = 1;
    for (int i = 0; i < 8; i++) pass(false);
    d.rst = 0;
    for (int i = 0; i < 10000 && !(d.o_ready && d.block_lock); i++) pass(false);
    for (int i = 0; i < 300; i++) pass(false);
    if (!d.o_ready || !d.block_lock) { std::printf("FAIL no block lock or o_ready\n"); return 1; }
    const uint64_t total = end + 1200;
    for (uint64_t i = 0; i < total; i++) pass(true);

    // ---- verdict
    auto check = [&](bool ok, const char* what, uint64_t got, uint64_t exp) {
        if (!ok) { std::printf("FAIL %s: %llu, expected %llu\n", what, (unsigned long long)got, (unsigned long long)exp); fail++; }
    };
    size_t good = 0, equal = 0;
    for (const Out& x : out) good += x.ok;
    for (size_t i = 0; i < std::min(out.size(), want.size()); i++) equal += out[i].ok && out[i].hexs == want[i];
    std::printf("%s: %zu frames in, %zu order frames out (%zu valid, %zu equal to the model's %zu), %llu m_axis beats lost, FIFO fill %u, "
                "%llu frames rejected by the MAC\n", dir.c_str(), fr.size(), out.size(), good, equal, want.size(), (unsigned long long)lost, d.tx_depth, (unsigned long long)bad_seen);
    std::printf("shadow trigger against the book: %u same, %u missed, %u false, %u other price or symbol; %u A/F/U met an older message in DX or RD\n",
                d.ft_same, d.ft_missed, d.ft_false, d.ft_other, d.ft_older);
    size_t first = out.size(), shorter = 0;
    for (size_t i = 0; i < std::min(out.size(), want.size()); i++) if (out[i].hexs != want[i]) { first = std::min(first, i); shorter += out[i].hexs.size() < want[i].size(); }
    if (first < out.size())
        std::printf("  %zu frames are shorter than the model's.  The first wrong one, order %zu, has %zu bytes instead of %zu and a %s checksum\n    sent %.48s...\n    want %.48s...\n",
                    shorter, first, out[first].hexs.size() / 2, want[first].size() / 2, out[first].ok ? "good" : "bad", out[first].hexs.c_str(), want[first].c_str());
    if (badfcs >= 0) {
        for (size_t i = 0; i < ord_launch.size(); i++) if (rx_bad_at.count(uint64_t(badfcs))) {
            const uint64_t f = rx_bad_at[uint64_t(badfcs)];
            std::printf("  order %zu: launched at edge %llu, the MAC flags frame %ld at edge %llu (%+lld cycles)\n", i, (unsigned long long)ord_launch[i], badfcs,
                        (unsigned long long)f, (long long)ord_launch[i] - (long long)f);
        }
    }
    check(rx_first.size() == fr.size(), "frames seen by the design", rx_first.size(), fr.size());
    check(d.cnt_frm_good + d.cnt_frm_bad == fr.size(), "frames counted by the design", d.cnt_frm_good + d.cnt_frm_bad, fr.size());
    check(n_t == n_tob, "book updates", n_t, n_tob);
    check(n_d == n_drop, "dropped messages", n_d, n_drop);
    check(n_r == n_rej, "orders refused by the risk gate", n_r, n_rej);
    check(d.cnt_ovf == 0, "FIFO overflows in the design", d.cnt_ovf, 0);
    check(lost == 0, "m_axis beats lost in front of the MAC", lost, 0);
    check(bad_block == 0, "illegal transmit blocks", bad_block, 0);
    check(bad_ifg == 0, "gaps below 9 bytes", bad_ifg, 0);
    check(out.size() == want.size(), "order frames", out.size(), want.size());
    check(good == out.size(), "order frames with a good checksum", good, out.size());
    check(equal == want.size(), "order frames equal to the model's", equal, want.size());
    const uint64_t sh_wrong = d.ft_missed + d.ft_false + d.ft_other, sh_all = d.ft_same + d.ft_missed + d.ft_other;
    check(sh_wrong == uint64_t(shadow_wrong), "wrong decisions of the shadow trigger", sh_wrong, uint64_t(shadow_wrong));
    check(sh_all == want.size() + n_rej, "decisions of the book that the shadow trigger was compared with", sh_all, want.size() + n_rej);
    if (fail) { std::printf("W2W FAILED\n"); return 1; }

    // ---- latency per order, split at the two AXI-Streams
    std::ofstream sf;
    if (!samples.empty()) sf.open(samples);
    std::vector<double> w2w, rx, de, txl;
    for (size_t i = 0; i < want.size(); i++) {
        const Pos p = ordpos[i];
        const uint64_t at = sop[p.frame] + 8 + p.byte;                          // wire byte of the message's last byte
        const uint64_t in = uint64_t(base) + at / 8;                            // edge that captures its block
        const int lane = int(at % 8);
        const uint64_t cap = rx_first[p.frame] + p.byte / 8;                    // edge at which mdp_itch_top captures it
        const double ns = double(out[i].launch - in) * CYCLE + (ui_behind(lane) + ui_before(out[i].lane)) * UI;
        if (hw.size() != want.size() || std::fabs(double(ord_launch[i] - cap) * CYCLE - hw[i]) > 0.01) { std::printf("FAIL order %zu: the design measured another latency\n", i); return 1; }
        w2w.push_back(ns); rx.push_back(double(cap - in)); de.push_back(double(ord_launch[i] - cap)); txl.push_back(double(out[i].launch - ord_launch[i]));
        if (sf) {
            // the message starts behind its 2-byte length: walk the packet to it
            size_t q = 62; const auto& f = fr[p.frame];
            while (q + 1 + (size_t(f[q]) << 8 | f[q + 1]) < p.byte) q += 2 + (size_t(f[q]) << 8 | f[q + 1]);
            sf << char(f[q + 2]) << ' ' << lane << ' ' << sop[p.frame] % 8 << ' ' << cap - in << ' ' << ord_launch[i] - cap << ' ' << out[i].launch - ord_launch[i] << ' ' << ns << '\n';
        }
    }
    std::printf("W2W PASSED\n");
    line("RX, block to AXI-Stream (cycles)", rx);
    line("mdp_itch_top (cycles)", de);
    line("TX, AXI-Stream to 1st DA block (cyc)", txl);
    line("digital wire to wire (ns)", w2w);
    return 0;
}
