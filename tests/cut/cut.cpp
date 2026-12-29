// cut_props.sv in simulation, with random modules in place of those that are cut out (prove.py writes them): does the checker accept the design as it is, and does it notice a planted fault?
//   cut <seed> <cycles> <coverage file>
// Short runs, each with an order `x` of its own, a MAC and a kill switch with a pace of their own, and a reset of 1 to 3 cycles in between.  A promise that fails ends it with a message from Verilator.
#include <cstdio>
#include <cstdlib>
#include <random>

#include "Vcut_props.h"
#include "verilated.h"
#include "verilated_cov.h"

int main(int argc, char** argv) {
    if (argc != 4) return 2;
    VerilatedContext ctx; ctx.randSeed(std::atoi(argv[1])); ctx.randReset(2);
    Vcut_props d{&ctx};
    std::mt19937_64 rng(std::strtoull(argv[1], nullptr, 10));
    auto roll = [&](int n) { return int(rng() % uint64_t(n)); };
    const long cycles = std::atol(argv[2]); long runs = 0;
    auto tick = [&] { d.eval(); ctx.timeInc(1); d.clk = d.clk_core = 1; d.eval(); ctx.timeInc(1); d.clk = d.clk_core = 0; d.eval(); };
    for (long c = 0; c < cycles && !ctx.gotFinish(); runs++) {
        d.rst = 1; d.x = 1 + roll(roll(2) ? 4 : 40); for (int i = 0; i < 16; i++) d.watch[i] = uint32_t(rng());
        for (int n = 1 + roll(3); n--; c++) tick();
        d.rst = 0;
        static constexpr int P[] = {0, 5, 50, 83, 100, 100};
        int pace = P[roll(6)], kill = 0, rest = roll(200); const int most = 1 + roll(roll(2) ? 2 : 60), gap = 1 + roll(roll(2) ? 20 : 400);
        // Every second run is a short one: the MAC stands still, one short kill, and then it takes everything
        const bool brief = roll(2); const int at = 10 + roll(70), open = at - 5 + roll(20);
        if (brief) d.x = 1 + roll(4);
        for (int n = brief ? 160 : 50 + roll(1500), i = 0; n--; i++, c++) {
            if (roll(60) == 0) pace = P[roll(6)];
            if (kill) { if (!--kill) rest = roll(gap); } else if (rest) rest--; else kill = 1 + roll(most);
            d.risk_kill = brief ? i == at || (i == at + 1 && most > 1) : kill > 0; d.m_tready = brief ? i >= open : roll(100) < pace;
            tick();
        }
    }
    ctx.coveragep()->write(argv[3]);
    std::printf("RESULT cycles=%ld runs=%ld\n", cycles, runs);
    return 0;
}
