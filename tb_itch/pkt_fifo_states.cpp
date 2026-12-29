// Every state mdp_pkt_fifo can be in, at the depth that the design uses, times every combination of its inputs: one clock cycle each,
// against a reference written from the rule.  test_pkt_fifo.py does the same for 8 places; this is the size that is built.
//
// A state is (read position, stored words, how many of them are readable).  It is put into the registers directly.  After the cycle the
// outputs, the pointers, the flags, the registers of the two oldest words and the memory have to be those of the reference, whose state is again one of
// the set tried here.  Together with the state after reset that covers every sequence of inputs, of any length, for this depth.
// The words are only 32 bits wide: nothing in the FIFO looks at them.
//
//   make itch-hold-states
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "Vmdp_pkt_fifo.h"
#include "Vmdp_pkt_fifo___024root.h"
#include "verilated.h"

constexpr unsigned DEPTH = 1u << FIFO_AW, WRAP = 2 * DEPTH, NEW = 5000, JUNK = 9999;
#define R(x) (d.rootp->mdp_pkt_fifo__DOT__##x)

int main() {
    VerilatedContext ctx;
    Vmdp_pkt_fifo d{&ctx};
    d.clk = 0; d.rst = 1;
    d.wr_en = d.wr_commit = d.wr_abort = d.rd_en = 0; d.wr_data = 0;
    for (int i = 0; i < 4; i++) { d.clk = !d.clk; d.eval(); }
    d.rst = 0; d.eval();
    if (R(wp) || R(cp) || R(rp) || R(rp_p1) != 1 || R(rp_p2) != 2 % DEPTH || R(any_q) || R(vis_q) || d.ovf) { std::puts("FAIL state after reset"); return 1; }

    uint32_t mem[DEPTH];                                  // all words differ, so a wrong one cannot pass for the right one
    for (unsigned i = 0; i < DEPTH; i++) R(mem)[i] = mem[i] = 1000 + i;
    uint64_t states = 0, steps = 0;
    for (unsigned rp = 0; rp < WRAP; rp++)
        for (unsigned n = 0; n <= DEPTH; n++)
            for (unsigned vis = 0; vis <= n; vis++, states++)
                for (unsigned in = 0; in < 12; in++, steps++) {
                    const bool wr = in & 1, rd = in & 2, commit = in / 4 == 1, abort = in / 4 == 2;
                    const unsigned at = (rp + n) % DEPTH;        // place behind the last word
                    // ---- this state, these inputs
                    R(rp) = rp; R(rp_p1) = (rp + 1) % WRAP; R(rp_p2) = (rp + 2) % DEPTH; R(cp) = (rp + vis) % WRAP; R(wp) = (rp + n) % WRAP;
                    R(any_q) = n > 0; R(vis_q) = vis > 0; R(head) = n ? mem[rp % DEPTH] : JUNK; R(nxt) = n > 1 ? mem[(rp + 1) % DEPTH] : JUNK;
                    R(ovf) = 0; R(ck_v) = 1; R(ck_vis) = vis; R(ck_hid) = n - vis; R(ck_lost_q) = 0;      // the counters of the assertions
                    d.wr_en = wr; d.wr_data = NEW; d.wr_commit = commit; d.wr_abort = abort; d.rd_en = rd;
                    d.clk = 0; d.eval();
                    // ---- the rule
                    const bool put = wr && n < DEPTH;                              // there is a place for the new word
                    const unsigned ready = commit ? n + put : vis;                 // readable in this cycle
                    const unsigned pop = ready && rd;
                    const bool stored = put && !abort && (n || !pop);              // with n = 0 it can go straight to the reader instead
                    const unsigned left = (abort ? vis : n + put) - pop, left_ready = ready - pop, r2 = (rp + (n ? pop : 0)) % WRAP;
                    bool ok = d.count == n && d.rd_valid == (ready > 0) && (!ready || d.rd_data == (n ? mem[rp % DEPTH] : NEW));
                    d.clk = 1; d.eval();
                    // ---- pointers, flags, lost word
                    ok = ok && R(rp) == r2 && R(rp_p1) == (r2 + 1) % WRAP && R(rp_p2) == (r2 + 2) % DEPTH && R(wp) == (r2 + left) % WRAP && R(cp) == (r2 + left_ready) % WRAP;
                    ok = ok && d.count == left && R(any_q) == (left > 0) && R(vis_q) == (left_ready > 0) && d.ovf == (wr && !put);
                    // ---- words: only the place behind the last one may have changed, and the two registers are the two oldest ones
                    const uint32_t* m = &R(mem)[0];
                    ok = ok && !std::memcmp(m, mem, at * 4) && !std::memcmp(m + at + 1, mem + at + 1, (DEPTH - at - 1) * 4);
                    ok = ok && (stored ? m[at] == NEW : put || m[at] == mem[at]);
                    ok = ok && (!left || R(head) == (n > pop ? mem[(rp + pop) % DEPTH] : NEW));
                    ok = ok && (left < 2 || R(nxt) == (n > pop + 1 ? mem[(rp + pop + 1) % DEPTH] : NEW));
                    if (!ok) {
                        std::printf("FAIL read position %u, %u stored, %u readable, wr=%d commit=%d abort=%d rd=%d\n", rp, n, vis, wr, commit, abort, rd);
                        return 1;
                    }
                    R(mem)[at] = mem[at];
                }
    d.final();
    std::printf("%u places: %llu states x 12 inputs = %llu steps, all right\n", DEPTH, (unsigned long long)states, (unsigned long long)steps);
}
