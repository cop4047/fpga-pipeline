"""cocotb test for mdp_fifo (one clock) against a Python queue, compared in every cycle.

The pipeline tests rarely fill this FIFO and never read it while empty, so the corner cases are driven here: write while
full with and without a read in the same cycle, read while empty with and without a write, and a word that is written
and becomes the head at the same edge.  Each must occur, otherwise the test fails."""
import random
from collections import Counter, deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

W = 16
DEPTH = 8
PHASES = [(0.9, 0.2), (0.2, 0.9), (0.5, 0.5), (1.0, 1.0), (1.0, 0.0), (0.0, 1.0), (0.1, 0.1)]     # (write, read) duty


async def reset(dut):
    dut.rst.value = 1
    dut.wr_en.value = 0
    dut.rd_en.value = 0
    dut.wr_data.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst.value = 0


@cocotb.test()
async def test_against_queue(dut):
    """Data, order, occupancy, empty and the overflow pulse, with resets in the middle of the traffic."""
    cocotb.start_soon(Clock(dut.clk, 6400, unit="ps").start())
    seen = Counter()
    for seed in range(6):
        rng = random.Random(seed)
        await reset(dut)
        q, dropped, wr, rd, data = deque(), 0, 0, 0, 0
        for i in range(4000):
            await RisingEdge(dut.clk)                 # values before this edge
            assert int(dut.count.value) == len(q), f"count {int(dut.count.value)}, expected {len(q)}"
            assert int(dut.empty.value) == (not q)
            assert int(dut.ovf.value) == dropped, "overflow pulse"
            if q:
                assert int(dut.rd_data.value) == q[0], "head word"
            full, empty = len(q) == DEPTH, not q
            seen[f"full w{wr} r{rd}"] += full
            seen[f"empty w{wr} r{rd}"] += empty
            seen[f"one word w{wr} r{rd}"] += len(q) == 1
            if rd and not empty:
                q.popleft()
            if wr and not full:
                q.append(data)
            dropped = int(wr and full)
            p_w, p_r = PHASES[(i // 40) % len(PHASES)]
            wr, rd, data = int(rng.random() < p_w), int(rng.random() < p_r), rng.getrandbits(W)
            dut.wr_en.value = wr
            dut.rd_en.value = rd
            dut.wr_data.value = data
    dut._log.info(f"coverage: {dict(sorted(seen.items()))}")
    assert len(seen) == 12 and min(seen.values()) >= 30, seen
