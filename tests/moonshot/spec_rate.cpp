// How often would a transmitter start an order frame if it did not wait for the end of the message?
//
//   zcat <Nasdaq daily file> | spec_rate FROM TO STOCK,STOCK,...        FROM and TO in seconds after midnight
//
// The trigger buys when a sell order appears at or below a threshold, so only an Add (A, F) with side S or a Replace (U) of a sell order can
// cause an order.  Counted per second and per minute of exchange time, for the points of the message at which a frame could start:
//   type     byte 0    A, F or U, any stock
//   side     byte 19   sell Add of any stock; U: the old reference (complete at byte 18) belongs to a sell order of a watched stock
//   locate   byte 2    A, F or U whose stock locate code belongs to a watched stock.  mdp_itch_top ignores this field
//   loc+side byte 19   locate and side: sell Add of a watched stock; U as above.  The stock name (byte 31) gives the same set 12 bytes later
// Every start that turns out not to be an order is a frame that has to be aborted.  These are upper bounds: a symbol whose ask is
// already at or below the threshold cannot trigger again and needs no start (scripts/moonshot_traffic.py counts with that rule).
// Compared with the only published limit that was found, Eurex: 30,000 frames per second and 600,000 per minute on an order-entry line,
// since 20 April 2026 counted by start blocks, so an aborted frame counts too.  Nasdaq's rule, if there is one, was not found.
// The scan also checks that the locate code identifies the stock: directory messages (R) against the name in every Add.
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <set>
#include <string>
#include <unordered_set>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 4) { std::fprintf(stderr, "usage: %s FROM TO STOCKS < file\n", argv[0]); return 2; }
    const uint64_t from = std::strtoull(argv[1], nullptr, 10), to = std::strtoull(argv[2], nullptr, 10);
    std::set<std::string> watch;
    for (char* p = std::strtok(argv[3], ","); p; p = std::strtok(nullptr, ",")) { std::string s(p); s.resize(8, ' '); watch.insert(s); }

    enum { ALL, TYPE, SIDE, LOCATE, LOCSIDE, N };
    static const char* NAME[N] = {"all messages", "type     (byte 0)", "side     (byte 19)", "locate   (byte 2)", "loc+side (byte 19)"};
    std::vector<uint32_t> sec[N];
    for (auto& v : sec) v.assign(to - from, 0);
    std::unordered_set<uint64_t> sells;                            // live sell orders of watched stocks (executed ones stay: harmless)
    std::vector<std::string> name(65536);                          // locate code -> stock, from the directory messages
    std::vector<uint8_t> mine_loc(65536, 0);
    std::vector<uint8_t> buf(1 << 22);
    size_t have = 0, pos = 0;
    uint64_t last = 0, adds = 0, wrong = 0, dir = 0;
    bool done = false;
    auto be64 = [](const uint8_t* p) { uint64_t v = 0; for (int i = 0; i < 8; i++) v = v << 8 | p[i]; return v; };
    while (!done) {
        std::memmove(buf.data(), buf.data() + pos, have - pos);
        have -= pos; pos = 0;
        const size_t n = std::fread(buf.data() + have, 1, buf.size() - have, stdin);
        if (!n) break;
        have += n;
        while (pos + 2 <= have) {
            const size_t len = size_t(buf[pos]) << 8 | buf[pos + 1];
            if (pos + 2 + len > have) break;
            const uint8_t* m = buf.data() + pos + 2;
            pos += 2 + len;
            if (len < 12) { std::fprintf(stderr, "not an ITCH file\n"); return 1; }
            uint64_t ns = 0;
            for (int i = 5; i < 11; i++) ns = ns << 8 | m[i];
            const uint64_t s = ns / 1000000000;
            last = s;
            if (s >= to) { done = true; break; }
            const bool on = s >= from;
            const unsigned loc = unsigned(m[1]) << 8 | m[2];
            const char t = char(m[0]);
            auto hit = [&](int k, bool c) { sec[k][s - from] += c; };
            if (on) hit(ALL, true);
            if (t == 'R') {
                name[loc].assign(reinterpret_cast<const char*>(m + 11), 8);
                mine_loc[loc] = uint8_t(watch.count(name[loc]));
                dir++;
            } else if (t == 'A' || t == 'F') {
                const std::string stock(reinterpret_cast<const char*>(m + 24), 8);
                const bool sell = m[19] == 'S', mine = mine_loc[loc];
                adds++;
                wrong += stock != name[loc] || mine != (watch.count(stock) > 0);
                if (sell && mine) sells.insert(be64(m + 11));
                if (on) { hit(TYPE, true); hit(SIDE, sell); hit(LOCATE, mine); hit(LOCSIDE, sell && mine); }
            } else if (t == 'U') {
                const bool mine = sells.erase(be64(m + 11));
                if (mine) sells.insert(be64(m + 19));
                if (on) { hit(TYPE, true); hit(SIDE, mine); hit(LOCATE, mine_loc[loc]); hit(LOCSIDE, mine); }
            } else if (t == 'D') sells.erase(be64(m + 11));
        }
    }
    const size_t n = std::min<uint64_t>(to, last) - from;           // whole seconds seen
    std::printf("%llu directory entries; %llu Adds, %llu of them with a stock name that is not the one of their locate code\n", (unsigned long long)dir, (unsigned long long)adds, (unsigned long long)wrong);
    std::printf("%zu whole seconds from second %llu\n%-20s %12s %12s %12s %13s %18s\n", n, (unsigned long long)from,
                "frame starts at", "total", "max/second", "max/minute", "sec > 30,000", "minutes > 600,000");
    for (int k = 0; k < N; k++) {
        uint64_t total = 0, best = 0, win = 0, bm = 0, over = 0, overm = 0;
        for (size_t i = 0; i < n; i++) {
            total += sec[k][i]; best = std::max<uint64_t>(best, sec[k][i]); over += sec[k][i] > 30000;
            win += sec[k][i];
            if (i >= 60) win -= sec[k][i - 60];                    // sliding minute
            if (i >= 59) { bm = std::max(bm, win); overm += win > 600000; }
        }
        std::printf("%-20s %12llu %12llu %12llu %13llu %18llu\n", NAME[k], (unsigned long long)total, (unsigned long long)best, (unsigned long long)bm,
                    (unsigned long long)over, (unsigned long long)overm);
    }
    return 0;
}
