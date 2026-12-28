// The whole pipeline (rtl/mdp_itch_top.sv, Verilator) and the C++ port behind a bad line: packets get lost, come late, twice or cut in other places, damaged, malformed, or are meant
// for somebody else.  Bench, traffic and the reference for the book are those of ../random/storm.cpp; which messages of a packet count, and all counters, come from rx.h.
//
//   line run SEED MESSAGES [FOLDER]     episodes of random configuration and traffic.  With FOLDER every episode is also written there for the Python model (../random/storm.py --model)
//   line window FOLDER [PACKET ...]     a window of real messages (tests/moonshot/real_windows.sh) without these packets, 24 bytes between two packets
//
// The exchange has a book of its own, which its next messages go by.  The receiver's book follows only what has arrived, so it drifts away from it: executions and Deletes come for
// orders it has never seen.  Old numbers sometimes carry other messages than the first time, so that one that is used by mistake shows.
// Compared as in storm.cpp: every book update, refusal, risk reject and order frame, on one clock also its cycle, and all counters.  Exit code 0: no difference.
#define STORM_PARTS
#include "../random/storm.cpp"

#include "rx.h"

namespace {
struct Line : Bench {
    mold::Receiver rx;
    std::vector<Msg> ms;                                                     // of the packet that is on its way: what the receiver takes out of it, and what comes of that
    std::vector<Out> os;
    uint64_t cover[3][6][3] = {}, foreign = 0, damaged = 0, news = 0, gone = 0, packets = 0;      // cover: see mold::Kind.  gone: messages about an order the receiver does not have
    using Bench::Bench;

    void begin(const Cfg& cfg) { start(cfg); rx = {}; }
    void frame(const Bytes& f, bool bad, double gaps, Dump* dump = nullptr) {                    // f: with 64 bytes of slack behind it
        const size_t len = f.size() - 64;
        ms.clear();
        os.clear();
        if (!bad) {                                                          // a damaged one changes nothing but cnt_fcs
            const mold::Packet p = mold::read(f.data(), len, c.md_dport, c.session);
            if (const auto k = rx.kind(p)) cover[k->what][k->where][k->whole]++; else foreign++;
            for (size_t i = rx.take(p); i < p.blocks.size(); i++) {
                Msg m;
                m.len = int(p.blocks[i].len);
                std::copy_n(&f[p.blocks[i].at], std::min(size_t(m.len), m.b.size()), m.b.begin());
                ms.push_back(m);
                os.push_back(ref->apply(m));
                gone += os.back().what == UNK_REF;
            }
            news += ms.size();
            compare_port(f, os);
            if (dump) dump->packet(c, f, os);
        } else damaged++;
        send(f.data(), len, bad, gaps, ms, os);
        packets++;
        const auto& k = rx.n;
        n.good = k.good; n.bad = k.bad; n.hb = k.heartbeats; n.eos = k.ends; n.gap = k.gaps; n.dup = k.again; n.cut = k.cut; n.msgs = k.fresh; n.far = k.far;
        if (dump) { dump->frames = k.good; dump->bad = k.bad; dump->hb = k.heartbeats; dump->eos = k.ends; dump->gaps = k.gaps; dump->dups = k.again; dump->cut = k.cut; dump->far = k.far; }
    }
};

struct Exchange {                                                            // its messages by number, and packets cut out of them anywhere
    Line& t;
    Rng& r;
    Ref book;
    Gen gen;
    uint64_t first;
    std::vector<Msg> said;

    Exchange(Line& line, Rng& rng, uint64_t number) : t(line), r(rng), book(line.c), gen(rng, line.c, book), first(number) {}
    Msg at(uint64_t number) {
        while (number - first >= said.size()) {
            if (gen.left <= 0) gen.phase(20000);
            const Msg m = gen.next();
            gen.done(m, book.apply(m));
            if (!gen.filling) gen.left--;
            said.push_back(m);
        }
        return said[size_t(number - first)];
    }
    // up to `most` messages from `number` on, in a frame of up to `room` bytes.  other: what the receiver has seen already now says something else
    Bytes packet(uint64_t number, size_t most, size_t room, int tail, bool other) {
        std::vector<Msg> ms;
        for (size_t len = mold::HEADERS + size_t(tail); ms.size() < most;) {
            Msg m = at(number + ms.size());
            if (other && number + ms.size() < t.rx.next) m = gen.next();
            if ((len += 2 + size_t(m.len)) > room) break;
            ms.push_back(m);
        }
        t.seq = number;
        return t.packet(ms, tail);
    }
};

// One thing wrong with an intact packet, as only a faulty sender makes it
void malform(Bytes& f, Rng& r, const Cfg& c) {
    auto n = [&](uint64_t m) { return r() % m; };
    const size_t len = f.size() - 64;
    const unsigned count = unsigned(get(&f[60], 2));
    const std::vector<mold::Block> blocks = mold::read(f.data(), len, c.md_dport, c.session).blocks;
    auto shorten = [&](size_t to) { f.resize(to); f.resize(to + 64); };
    const int how = int(n(blocks.empty() ? 2 : 8));
    uint8_t* const b = blocks.empty() ? nullptr : &f[blocks[n(blocks.size())].at - 2];     // a length
    switch (how) {
    case 0: put(&f[60], n(4) ? count + 1 + n(3) : n(65535), 2); break;       // count too high
    case 1: f.insert(f.begin() + long(len), size_t(1 + n(std::min<size_t>(40, 1514 - len) + 1)), uint8_t(r())); break;      // bytes behind the last message
    case 2: put(&f[60], count - 1 - n(count), 2); break;                     // count too low, or a heartbeat with messages in it
    case 3: put(b, n(12), 2); break;                                         // a length the specification allows and the design does not
    case 4: put(b, get(b, 2) + n(5) - 2, 2); break;                          // off by one or two: the next length is read from the wrong place
    case 5: put(b, n(2) ? n(65536) : n(100), 2); break;
    default: shorten(1 + n(len - 1));                                        // less of it than there should be, anywhere
    }
}

int run(uint64_t seed, long total, const std::string& folder) {
    auto t = std::make_unique<Line>(seed);
    Rng r(seed);
    auto n = [&](uint64_t m) { return r() % m; };
    auto p = [&](int percent) { return n(100) < uint64_t(percent); };
    while (long(t->news) < total) {
        if (TWO) t->core_period = p(30) ? 6400 : 3000 + long(n(6000));
        t->begin(random_cfg(r));
        std::unique_ptr<Dump> dump;
        if (!folder.empty()) dump = std::make_unique<Dump>(folder + "/" + std::to_string(t->episode), t->c);
        // The first number of the day is 1.  A design that starts later uses the second packet it sees.  Or just in front of a carry
        const uint64_t first = p(30) ? 1 : p(50) ? (1ull << (8 + n(55))) - n(3000) % (1ull << 8) : r() >> 1;
        Exchange x(*t, r, first);
        const bool cut_off = folder.empty() && p(25);                        // ends with a reset in the middle of a packet
        const double gaps = p(75) ? 0 : double(n(50)) / 100;
        const int fine = std::array{97, 85, 60, 25}[n(4)], cut = int(n(3)), damaged = p(50) ? 3 : 0, wrong = p(50) ? 2 : 12;
        uint64_t next = first;                                               // what the exchange sends next
        std::deque<std::pair<int, Bytes>> late;                              // packets on a detour, and how many others will come before them
        std::deque<Bytes> sent;
        auto offer = [&](const Bytes& f) {
            if (p(damaged)) {
                Bytes y(f);
                for (size_t i = 1 + n(6); i > 0; i--) y[n(y.size() - 64)] ^= uint8_t(1u << n(8));
                if (p(30)) y.resize(1 + n(y.size() - 64) + 64);
                t->frame(y, true, gaps);
                if (p(50)) t->idle(long(n(5)));
            }
            t->frame(f, false, gaps, dump.get());
            if (!p(60)) t->idle(p(60) ? 3 : p(90) ? long(n(20)) : long(n(400)));
        };
        const long stop = std::min<long>(total, long(t->news) + 300 + long(n(6000)));
        for (long i = 0; long(t->news) < stop && i < 4 * (stop - long(t->news)) + 2000; i++) {
            const size_t most = cut == 0 ? 1 + n(2) : cut == 1 ? 1 + n(20) : 200, room = p(70) ? 1514 : 140 + n(1375);
            const int tail = p(97) ? 0 : int(n(9));
            const uint64_t back = std::min<uint64_t>(next - first, 1 + n(p(60) ? 8 : 300));
            Bytes f;
            if (p(fine)) {                                                   // in order
                f = x.packet(next, most, room, tail, false);
                next += get(&f[60], 2);
            } else switch (n(12)) {
            case 0: case 1:                                                  // one or more packets are lost
                next += 1 + n(p(70) ? most : 100);
                f = x.packet(next, most, room, tail, false);
                next += get(&f[60], 2);
                break;
            case 2:                                                          // this one takes longer than the next ones
                f = x.packet(next, most, room, tail, false);
                next += get(&f[60], 2);
                late.emplace_back(1 + int(n(4)), std::move(f));
                continue;
            case 3:                                                          // an old one once more
                if (sent.empty()) continue;
                f = sent[n(sent.size())];
                break;
            case 4: case 5:                                                  // cut in another place: in front of what is expected, often reaching beyond it
                f = x.packet(next - back, p(50) ? back + n(4) : 1 + n(200), room, tail, p(50));
                next = std::max(next, next - back + get(&f[60], 2));
                break;
            case 6: case 7: {                                                // heartbeat, end of session.  Too high a number says that something is missing
                f = x.packet(p(60) ? next : p(70) ? next - back : next + 1 + n(5), 0, 100, tail, false);
                if (p(30)) put(&f[60], mold::END, 2);
                next = std::max(next, uint64_t(get(&f[52], 8)));
                break;
            }
            case 8:                                                          // a wrong number, in one bit or anywhere.  Sometimes the packet comes twice, and then the two agree
                f = x.packet(next, most, room, tail, false);
                put(&f[52], p(50) ? get(&f[52], 8) ^ 1ull << n(64) : p(50) ? next + mold::FAR - 2 + n(5) : r(), 8);
                if (p(10) && get(&f[52], 8) < next + 1000) offer(f);
                break;
            case 9: case 10:                                                 // a long outage, or one that is just not long
                next += p(40) ? mold::FAR - 2 + n(5) : mold::FAR + n(p(80) ? 200 : 5000);
                f = x.packet(next, most, room, tail, false);
                next += get(&f[60], 2);
                break;
            default:                                                         // for somebody else, or too short to be anything
                f = x.packet(next, most, room, tail, false);
                if (p(30)) { f.resize(1 + n(mold::HEADERS - 1)); f.resize(f.size() + 64); }
                else f[p(40) ? 12 + n(3) : p(30) ? 23 : p(50) ? 36 + n(2) : 42 + n(10)] ^= uint8_t(1u << n(8));
            }
            if (p(wrong) && f.size() - 64 >= mold::HEADERS) malform(f, r, t->c);
            offer(f);
            sent.push_back(f);
            if (sent.size() > 20) sent.pop_front();
            if (t->rx.next < next && next - t->rx.next < mold::FAR && t->rx.next >= first && p(50)) next = t->rx.next;      // the rest of a cut packet comes again in order
            for (auto& l : late) l.first--;
            while (!late.empty() && late.front().first < 0) { const Bytes y = std::move(late.front().second); late.pop_front(); offer(y); }
        }
        if (p(25)) {                                                         // finding 8 of docs/AUDIT.md: one number far ahead, and right ones behind it, which count
            t->seq = std::max(t->rx.next, first) + (1ull << n(62));
            Bytes f = t->packet({}, 0);
            offer(f);
            for (int i = 0; i < 20; i++) { f = x.packet(next, 1 + n(100), 1514, 0, false); next += get(&f[60], 2); offer(f); }
        }
        if (cut_off) {
            const Bytes f = x.packet(next, 200, 1514, 0, false);
            t->send(f.data(), f.size() - 64, false, gaps, {}, {}, n((f.size() - 64 + 7) / 8));
            t->resets++;
            t->account();
        } else t->finish();
    }
    std::printf("line %llu messages, %llu packets, %d episodes, %llu orders, %llu unknown, %llu resets, %llu cycles", (unsigned long long)t->news, (unsigned long long)t->packets, t->episode, (unsigned long long)t->orders,
                (unsigned long long)t->gone, (unsigned long long)t->resets, (unsigned long long)t->cycles);
    for (int w = 0; w < 3; w++) for (int k = 0; k < 6; k++) for (int c = 0; c < 3; c++) std::printf(" %d%d%d=%llu", w, k, c, (unsigned long long)t->cover[w][k][c]);
    std::printf(" foreign=%llu damaged=%llu: no difference\n", (unsigned long long)t->foreign, (unsigned long long)t->damaged);
    return 0;
}

int window(const std::string& dir, const std::vector<std::string>& lost) {
    Vectors v;
    if (!load(dir, v)) return 2;
    auto t = std::make_unique<Line>(1);
    t->begin(v.cfg);
    size_t i = 0, missing = 0;
    for (const auto& [at, len] : v.fr) {
        if (std::find(lost.begin(), lost.end(), std::to_string(i++)) != lost.end()) { missing++; continue; }
        t->frame(Bytes(v.arena.begin() + long(at), v.arena.begin() + long(at + len) + 64), false, 0);
        t->idle(3);
    }
    t->finish();
    std::printf("window %s without %zu of %zu packets: %llu messages, %u gaps, %u orders, %llu cycles: no difference\n", dir.c_str(), missing, v.fr.size(), (unsigned long long)t->news, t->rx.n.gaps, t->n.sent,
                (unsigned long long)t->cycles);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    const std::vector<std::string> a(argv + 1, argv + argc);
    if (a.size() >= 3 && a[0] == "run") return run(std::stoull(a[1]), std::stol(a[2]), a.size() > 3 ? a[3] : "");
    if (a.size() >= 2 && a[0] == "window") return window(a[1], {a.begin() + 2, a.end()});
    std::fprintf(stderr, "line run SEED MESSAGES [FOLDER] | line window FOLDER [PACKET ...]\n");
    return 2;
}
