// Packets that were put off (w_keep, RTL of 0146eb7) on two receive lines, played on the real mdp_itch_top (AB = 1) from a reset: test_putoff.py has the promises.  Driver, frames and messages are those of tests/witness.
//
//   putoff lie    <packets> <big> <B> <shard> <shards>   line A: each packet is there (2 messages), lost (2), or lost with <big> messages; one that is there says a wrong number, 25 or so per place
//   putoff copy   <packets> <big> <B> <shard> <shards>   the same without a wrong number: behind one packet of line A comes a second copy of the one that it brought in front of that
//                                                        B: 0 line B brings everything, 1 it is dead, 2 it brings everything but the <big> ones
//   putoff random <seed> <histories>                     losses only: 40 packets of 0 to 30 messages; short losses and outages of 128 messages and more, on one line or on both; line B dead in one of eight
//   putoff play   ...                                    one history in full, as `witness play`
// One line per history:  H <history, as play takes it> | missing extra altered not_accounted overflow | most packets put off at a time | missing messages | first message of each packet@cycle
#define main witness_main
#include "../witness/witness.cpp"
#undef main

namespace {
constexpr unsigned FAR = 128;

// The most packets of a line that wait at the same time if every number is right: each stands behind a loss, and the next one FAR or more behind its end
unsigned most_put_off(const History& h, int s) {
    if (s && h.dead_b) return 0;
    u64 n = 1, end = 1; unsigned waiting = 0, most = 0; bool doubt = false;
    for (size_t i = 0; i < h.size.size(); i++) {
        if (h.fate[s][i] != '.') {
            if (n - end >= FAR && doubt) most = std::max(most, ++waiting);
            else if (n - end < FAR) waiting = 0;
            if (h.size[i]) doubt = n != end;
            end = n + h.size[i];
        }
        n += h.size[i];
    }
    return most;
}
void show(const History& h, const Result& r) {
    std::printf("H %s | %u %u %u %u %u | %u |", h.str().c_str(), r.missing, r.extra, r.altered, unsigned(r.used.size() + r.lost != r.sent), r.ovf, std::max(most_put_off(h, 0), most_put_off(h, 1)));
    for (u64 n : r.gone) std::printf(" %llu", (unsigned long long)n);
    std::printf(" |");
    std::set<u64> firsts; u64 n = 1; for (unsigned m : h.size) { if (m) firsts.insert(n); n += m; }
    for (auto [x, c] : r.used) if (firsts.count(x)) std::printf(" %llu@%llu", (unsigned long long)x, (unsigned long long)c);
    std::printf("\n");
}

int every(bool copy, unsigned P, unsigned big, unsigned mode, unsigned shard, unsigned shards) {
    Bench b; u64 id = 0; unsigned all = 1; for (unsigned i = 0; i < P; i++) all *= 3;
    for (unsigned v = 0; v < all; v++) {
        History base; base.dead_b = mode == 1; std::vector<u64> first; u64 n = 1;
        for (unsigned i = 0, x = v; i < P; i++, x /= 3) {
            const unsigned c = x % 3; base.size.push_back(c == 2 ? big : 2); base.fate[0] += c ? '.' : '1'; base.fate[1] += mode == 1 || (mode == 2 && c == 2) ? '.' : '1';
            first.push_back(n); n += base.size.back();
        }
        for (unsigned p = 0; p < P; p++) {
            if (base.fate[0][p] != '1') continue;
            std::vector<History> some;
            if (copy) {
                if (base.fate[0].find('1') == p) continue;                     // nothing in front of it that could come twice
                History h = base; h.fate[0][p] = 'r'; some.push_back(h);
            } else {
                std::set<i64> says; const i64 t = i64(first[p]);
                for (i64 k = 1; k <= 6; k++) for (i64 x : {k, t - k, t + k}) says.insert(x);
                for (i64 k = -2; k <= 2; k++) for (i64 x : {t - i64(big) + k, t + i64(big) + k}) says.insert(x);
                says.insert(t + 1000); says.insert(t + (i64(1) << 40));
                for (i64 x : says) if (x >= 1 && x != t) { History h = base; h.lie[0][p] = x - t; some.push_back(h); }
            }
            for (History& h : some) for (auto [gap, lag] : {std::pair<unsigned, int>{4, 20}, {70, 20}}) {
                if (id++ % shards != shard) continue;
                h.gap = gap; h.lag = lag; show(h, b.play(h));
            }
        }
    }
    return 0;
}

int random_outages(u64 seed, unsigned count) {
    std::mt19937_64 rng(seed); auto below = [&](u64 n) { return unsigned(rng() % n); };
    Bench b;
    for (unsigned c = 0; c < count; c++) {
        History h; h.hold = 260; h.gap = 4 + below(below(3) ? 60 : 400); h.lag = int(below(401)) - 200; h.dead_b = below(8) == 0;
        const unsigned rate = 3 + below(12); unsigned left[2] = {0, 0};        // messages still to be lost
        for (int i = 0; i < 40; i++) {
            h.size.push_back(below(6) == 0 ? 0 : 1 + below(below(3) ? 30 : 4));
            auto length = [&] { return below(2) ? 1 + below(20) : FAR + below(60); };
            if (below(rate) == 0) for (unsigned& l : left) l = std::max(l, length());                    // both lines, each for as long as it likes
            for (int s = 0; s < 2; s++) {
                if (!left[s] && below(rate) == 0) left[s] = length();
                h.fate[s] += left[s] ? '.' : '1'; left[s] -= std::min(left[s], h.size.back());
            }
        }
        if (h.dead_b) h.fate[1] = std::string(40, '.');
        show(h, b.play(h));
    }
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::string what = argc > 1 ? argv[1] : ""; auto n = [&](int i) { return std::strtoull(argv[i], nullptr, 10); };
    if ((what == "lie" || what == "copy") && argc == 7) return every(what == "copy", unsigned(n(2)), unsigned(n(3)), unsigned(n(4)), unsigned(n(5)), unsigned(n(6)));
    if (what == "random" && argc == 4) return random_outages(n(2), unsigned(n(3)));
    if (what == "play" && argc >= 8) return play(argc, argv);
    std::fprintf(stderr, "see the head of putoff.cpp\n"); return 2;
}
