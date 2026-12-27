// Wire-to-wire simulation: the frames of a replay folder (scripts/replay_itch_pcap.py or gen_cases.py) as 10GBASE-R blocks into
// w2w_top, and the order frames back out of its 10GBASE-R output.  The 64b/66b coding, scrambler and checksum on this side are
// written here from IEEE 802.3 clause 49 and share nothing with the MAC, so both have to agree.
//
//   Vw2w_top <folder> [--lane4] [--badfcs FRAME] [--damage SEED] [--ignore-fcs] [--samples FILE] [--direct] [--break N] [--enable-at FRAME]
//            [--shadow-wrong N]
//     --lane4     every second frame starts in lane 4 (if the gap allows it) instead of lane 0
//     --badfcs N  frame N goes out with a wrong checksum; a receiver has to discard it
//     --damage S  0 to 2 damaged frames in front of every frame, random with seed S: a wrong checksum on this, an earlier or a later frame,
//                 wrong bits, a frame that is cut off or stops without an end, bit errors on the line, an illegal block header.  All
//                 results have to be the same as without them
//     --ignore-fcs      the design is not told which frames the MAC found damaged: the bug that s_tuser cures
//     --direct    the design is told that the MAC is always ready: the bug that m_tready and the TX FIFO cure
//     --break N   plants fault N in the shadow trigger (fast_trigger.sv)
//     --enable-at N     the trigger is off until frame N starts
//     --shadow-wrong N  the shadow trigger has to be wrong exactly N times (default 0) while the design itself is right
//     --samples   per order: type, wire lane of the message's last byte, start lane, cycles in RX, beats of the frame behind that byte,
//                 cycles the book needs for the messages in front of it in the frame, cycles in the design / TX, ns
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
#include <random>
#include <sstream>
#include <string>
#include <vector>

#include "Vw2w_top.h"
#include "verilated.h"

namespace {
constexpr double CYCLE = 6.4, UI = CYCLE / 66;
constexpr uint64_t QUIET = 16;                            // the next trigger is then 29 cycles away or more; an order is gone after 25

struct Pos { uint32_t frame, byte; };
struct Wire {                                             // one frame on the line
    std::vector<uint8_t> b;                               // with its checksum
    uint64_t gap;                                         // cycles between the last beat of the frame in front and its first one
    bool good;
    size_t stop = 0;                                      // not 0: the line goes idle after so many bytes, without a terminate character
    long flip = -1, hdr = -1;                             // wrong bit on the line, block with an illegal header; counted from the start block
};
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

void add_fcs(std::vector<uint8_t>& f, uint32_t wrong = 0) {
    const uint32_t c = crc32(f.data(), f.size()) ^ wrong;
    for (int k = 0; k < 4; k++) f.push_back(uint8_t(c >> 8 * k));
}

// A frame that must not have any effect, to be sent in front of frame i.  Most of them would do harm if somebody believed them.
Wire damaged(const std::vector<std::vector<uint8_t>>& fr, size_t i, std::mt19937_64& rng) {
    auto below = [&](size_t n) { return size_t(rng() % n); };
    Wire w{fr[i], 3 + below(4), false};
    const size_t n = w.b.size();
    switch (below(8)) {
    case 0: add_fcs(w.b, 1u << below(32)); break;                                                    // the next frame, only its checksum is wrong
    case 1: w.b = fr[std::min(i + below(6), fr.size() - 1)]; add_fcs(w.b, 1u << below(32)); break;     // a later one
    case 2: w.b = fr[i - below(std::min<size_t>(i, 5) + 1)]; add_fcs(w.b, 1u << below(32)); break;     // an earlier one
    case 3: add_fcs(w.b); w.b[below(n)] ^= uint8_t(1u << below(8)); break;                            // one wrong bit
    case 4: {                                                                                       // up to 4 wrong bytes in a row
        add_fcs(w.b);
        const size_t at = below(n);
        w.b[at] ^= uint8_t(1 + below(255));
        for (size_t k = at + 1; k < std::min(at + 4, n); k++) w.b[k] = uint8_t(rng());
        break;
    }
    case 5: w.b.resize(1 + below(n - 1)); if (w.b.size() > 4) w.b.back() ^= 1; break;                 // cut off
    case 6: add_fcs(w.b); w.stop = 1 + below(n); break;                                             // stops without an end
    default:                                                                                        // errors on the line, in front of the last two blocks
        add_fcs(w.b);
        if (n < 48) w.b.back() ^= 1;
        else if (below(4)) w.flip = below(8) ? long(128 + below(64 * (n / 8 - 3))) : long(below(8));       // the last eight: type of the start block
        else w.hdr = below(4) ? long(3 + below(n / 8 - 4)) : 0;
        // Not in the preamble, and not in the header of the first data block, which this MAC ignores: the bytes of the frame would be intact and
        // the MAC right to take it for good.  Not in the last blocks either: an error on the line reaches 58 bits further, into the next frame.
    }
    return w;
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
    bool lane4 = false, direct = false, ignore_fcs = false;
    long badfcs = -1, damage = 0, brk = 0, enable_at = -1, shadow_wrong = 0;
    for (int i = 1; i < argc; i++) {
        const std::string a = argv[i];
        if (a == "--lane4") lane4 = true;
        else if (a == "--direct") direct = true;
        else if (a == "--ignore-fcs") ignore_fcs = true;
        else if (a == "--damage" && i + 1 < argc) damage = std::atol(argv[++i]);
        else if (a == "--break" && i + 1 < argc) brk = std::atol(argv[++i]);
        else if (a == "--badfcs" && i + 1 < argc) badfcs = std::atol(argv[++i]);
        else if (a == "--enable-at" && i + 1 < argc) enable_at = std::atol(argv[++i]);
        else if (a == "--shadow-wrong" && i + 1 < argc) shadow_wrong = std::atol(argv[++i]);
        else if (a == "--samples" && i + 1 < argc) samples = argv[++i];
        else dir = a;
    }
    if (dir.empty()) { std::fprintf(stderr, "usage: %s <replay folder> [--lane4] [--badfcs N] [--damage SEED] [--ignore-fcs] [--samples FILE] [--direct] [--break N] [--enable-at N] [--shadow-wrong N]\n", argv[0]); return 2; }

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

    // ---- wire: gaps longer than QUIET cycles shortened, damaged frames put in between
    std::vector<Wire> wire;
    std::vector<size_t> wi(fr.size());                    // place of every frame of the folder on the wire
    std::mt19937_64 rng{uint64_t(damage)};
    uint64_t prev_real = 0;
    for (size_t i = 0; i < fr.size(); i++) {
        const uint64_t gap = i ? starts[i] - prev_real : QUIET;
        if (gap < 3) { std::fprintf(stderr, "frame %zu starts before the previous one has left the wire\n", i); return 2; }
        prev_real = starts[i] + (fr[i].size() + 7) / 8;
        if (damage) for (size_t n = (rng() % 4 + 1) / 2; n--;) wire.push_back(damaged(fr, i, rng));      // 0, 1, 1 or 2
        wi[i] = wire.size();
        wire.push_back({fr[i], std::min(gap, QUIET), long(i) != badfcs});
        add_fcs(wire.back().b, long(i) == badfcs);
    }
    std::vector<uint64_t> sop(wire.size());               // byte position of every start character
    uint64_t end = 0;                                     // cycle after the previous frame's last beat
    for (size_t i = 0; i < wire.size(); i++) {
        const uint64_t next_gap = i + 1 < wire.size() ? wire[i + 1].gap : QUIET, s = end + wire[i].gap;
        sop[i] = 8 * (s - 1) + (lane4 && i % 2 && next_gap > 3 ? 4 : 0);
        end = s + (std::max<size_t>(wire[i].b.size(), 5) - 4 + 7) / 8;
    }

    // ---- design
    VerilatedContext ctx;
    ctx.commandArgs(argc, argv);
    Vw2w_top d{&ctx};
    d.tb_direct = direct;
    d.tb_break = uint8_t(brk);
    d.tb_nofcs = ignore_fcs;
    auto num = [&](const char* k) { return std::stoull(cfg.at(k)); };
    const auto per_stock = [&](auto& port, const char* k) {          // one value for all stocks, or one per stock with commas between them
        std::istringstream is(cfg.at(k));
        std::string one;
        for (int i = 0; i < 8; i++) { if (i == 0 || is.peek() != EOF) std::getline(is, one, ','); port[i] = uint32_t(std::stoull(one)); }
    };
    d.cfg_md_dport = num("md_dport"); per_stock(d.cfg_base_px, "base_px"); per_stock(d.cfg_buy_px, "buy_px"); d.cfg_qty = num("qty");
    d.cfg_trading = CData(cfg.count("trading") ? num("trading") : 0xFF);           // folders written before there was this key: every stock trades
    d.cfg_en = num("en"); d.cfg_sig_en = num("sig_en"); d.cfg_sig_edge = num("sig_edge"); d.cfg_max_qty = num("max_qty");
    d.cfg_max_exp = num("max_exp"); per_stock(d.cfg_col_lo, "col_lo"); per_stock(d.cfg_col_hi, "col_hi"); d.risk_kill = num("kill");
    d.cfg_x_guard = cfg.count("x_guard") ? num("x_guard") : 0;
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
    struct Rx { uint64_t first = 0; uint32_t beats = 0; bool flagged = false; };
    std::vector<Rx> rx_f(wire.size());                    // per frame on the wire: edge at which mdp_itch_top captures its first beat, ...
    size_t rx_i = 0;                                      // the frame that the MAC is handing on
    std::vector<uint64_t> ord_launch;                     // per order: edge that launches beat 0 on m_axis, or the last one before the MAC takes it
    std::vector<double> hw;
    std::vector<uint8_t> tx;                              // order frame being received
    struct Out { uint64_t launch; int lane; bool ok; std::string hexs; };
    std::vector<Out> out;
    Out now{};
    int st = 0;                                           // 0 between frames, else bytes since the start character
    bool rx_open = false, ord_open = false;
    uint64_t lost = 0, bad_block = 0, bad_ifg = 0, bad_seen = 0, last_term = 0;
    uint64_t n_t = 0, n_d = 0, n_r = 0;

    auto pass = [&](bool traffic) {
        Ch c[8];
        for (int i = 0; i < 8; i++) c[i] = IDLE;
        if (traffic) {
            if (base < 0) base = long(edge);
            const uint64_t p = 8 * (edge - uint64_t(base));
            for (int i = 0; i < 8; i++) {
                while (cur < wire.size() && p + i > sop[cur] + 8 + wire[cur].b.size()) cur++;     // behind the terminate character
                if (cur >= wire.size() || p + i < sop[cur]) continue;
                const Wire& w = wire[cur];
                const uint64_t k = p + i - sop[cur];
                if (w.stop && k >= 8 + w.stop) continue;
                c[i] = k == 0 ? START : k < 7 ? Ch{false, 0x55} : k == 7 ? Ch{false, 0xD5} : k < 8 + w.b.size() ? Ch{false, w.b[k - 8]} : TERM;
            }
        }
        if (enable_at >= 0) d.cfg_en = base >= 0 && 8 * (edge - uint64_t(base)) >= sop.at(wi.at(size_t(enable_at)));     // the pipeline is empty then
        const Block b = encode(c);
        d.serdes_rx_hdr = b.hdr;
        d.serdes_rx_data = stx.run(b.d, false);
        if (traffic && cur < wire.size() && edge - uint64_t(base) >= sop[cur] / 8) {
            const long blk = long(edge - uint64_t(base) - sop[cur] / 8);
            if (wire[cur].flip >= 0 && wire[cur].flip / 64 == blk) d.serdes_rx_data ^= 1ull << wire[cur].flip % 64;
            if (wire[cur].hdr == blk) d.serdes_rx_hdr ^= 1u << blk % 2;
        }
        d.clk = 0; d.eval();
        // outputs before edge `edge`: launched at edge - 1
        if (!d.rst) {
            if (d.rx_v) {
                if (!rx_open) {                           // which frame is it?  The last one whose start block came in 5 cycles ago or earlier
                    while (rx_i + 1 < wire.size() && uint64_t(base) + sop[rx_i + 1] / 8 + 5 <= edge) rx_i++;
                    if (rx_f[rx_i].beats && !fail++) std::printf("FAIL the MAC delivered frame %zu twice\n", rx_i);
                    rx_f[rx_i].first = edge;
                }
                rx_f[rx_i].beats++;
                if (edge != rx_f[rx_i].first + rx_f[rx_i].beats - 1) { if (!fail++) std::printf("FAIL the MAC delivered a frame with a gap\n"); }
                rx_open = !d.rx_last;
                if (d.rx_last && d.rx_bad) { bad_seen++; rx_f[rx_i].flagged = true; }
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
                "%llu frames flagged by the MAC\n", dir.c_str(), wire.size(), out.size(), good, equal, want.size(), (unsigned long long)lost, d.tx_depth, (unsigned long long)bad_seen);
    std::printf("shadow trigger against the book: %u same, %u missed, %u false, %u other price or symbol; %u A/F/U met an older message in DX or RD\n",
                d.ft_same, d.ft_missed, d.ft_false, d.ft_other, d.ft_older);
    size_t first = out.size(), shorter = 0;
    for (size_t i = 0; i < std::min(out.size(), want.size()); i++) if (out[i].hexs != want[i]) { first = std::min(first, i); shorter += out[i].hexs.size() < want[i].size(); }
    if (first < out.size())
        std::printf("  %zu frames are shorter than the model's.  The first wrong one, order %zu, has %zu bytes instead of %zu and a %s checksum\n    sent %.48s...\n    want %.48s...\n",
                    shorter, first, out[first].hexs.size() / 2, want[first].size() / 2, out[first].ok ? "good" : "bad", out[first].hexs.c_str(), want[first].c_str());
    if (badfcs >= 0) {
        const Rx& x = rx_f[wi.at(size_t(badfcs))];
        for (size_t i = 0; i < ord_launch.size(); i++) if (x.flagged) {
            const uint64_t f = x.first + x.beats - 1;
            std::printf("  order %zu: launched at edge %llu, the MAC flags frame %ld at edge %llu (%+lld cycles)\n", i, (unsigned long long)ord_launch[i], badfcs,
                        (unsigned long long)f, (long long)ord_launch[i] - (long long)f);
        }
    }
    size_t n_good = 0, good_ok = 0, let_in = 0, unseen = 0;
    for (size_t i = 0; i < wire.size(); i++) {
        const Rx& x = rx_f[i];
        if (wire[i].good) { n_good++; good_ok += x.beats && !x.flagged; }
        else { let_in += x.beats && !x.flagged; unseen += !x.beats; }
    }
    if (n_good < wire.size())
        std::printf("damaged frames: %zu put in between %zu good ones; %llu flagged by the MAC and %u counted by the design, %zu not recognised as a frame\n",
                    wire.size() - n_good, n_good, (unsigned long long)bad_seen, d.cnt_fcs, unseen);
    check(good_ok == n_good, "good frames that the MAC hands on as good", good_ok, n_good);
    check(let_in == 0, "damaged frames that the MAC takes for good", let_in, 0);
    check(d.cnt_fcs == bad_seen, "damaged frames counted by the design", d.cnt_fcs, bad_seen);
    check(d.cnt_frm_good + d.cnt_frm_bad == n_good, "other frames counted by the design", d.cnt_frm_good + d.cnt_frm_bad, n_good);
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
        const size_t wf = wi[p.frame];
        const uint64_t at = sop[wf] + 8 + p.byte;                               // wire byte of the message's last byte
        const uint64_t in = uint64_t(base) + at / 8;                            // edge that captures its block
        const int lane = int(at % 8);
        const uint64_t cap = rx_f[wf].first + p.byte / 8;                       // edge at which mdp_itch_top captures it
        const double ns = double(out[i].launch - in) * CYCLE + (ui_behind(lane) + ui_before(out[i].lane)) * UI;
        if (hw.size() != want.size() || std::fabs(double(ord_launch[i] - cap) * CYCLE - hw[i]) > 0.01) { std::printf("FAIL order %zu: the design measured another latency\n", i); return 1; }
        w2w.push_back(ns); rx.push_back(double(cap - in)); de.push_back(double(ord_launch[i] - cap)); txl.push_back(double(out[i].launch - ord_launch[i]));
        if (sf) {
            // the message starts behind its 2-byte length: walk the packet to it
            size_t q = 62, front = 0; const auto& f = fr[p.frame];
            auto len = [&] { return size_t(f[q]) << 8 | f[q + 1]; };
            for (; q + 1 + len() < p.byte; q += 2 + len()) front += f[q + 2] == 'U' && len() == 35 ? 2 : 1;
            sf << char(f[q + 2]) << ' ' << lane << ' ' << sop[wf] % 8 << ' ' << cap - in << ' ' << rx_f[wf].beats - 1 - p.byte / 8 << ' ' << front << ' '
               << ord_launch[i] - cap << ' ' << out[i].launch - ord_launch[i] << ' ' << ns << '\n';
        }
    }
    std::printf("W2W PASSED\n");
    line("RX, block to AXI-Stream (cycles)", rx);
    line("mdp_itch_top (cycles)", de);
    line("TX, AXI-Stream to 1st DA block (cyc)", txl);
    line("digital wire to wire (ns)", w2w);
    return 0;
}
