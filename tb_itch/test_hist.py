"""cocotb testbench for mdp_lat_hist: the 64-bin latency histogram on its own.

The design only sees an order every 12 cycles or more.  Here events come in every cycle, mostly into the same few bins, so
that every read-modify-write hazard occurs, together with clears and host reads at any time.  Host reads are
compared in value and in their exact cycle.
"""
import bisect
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

UNIT = 1 << 10                         # 4 ns in timestamp units (1/256 ns)
LAT_W = 40
# Lower edge of every bin, written as a list of ranges (the RTL finds the leading one instead): 16 bins of 4 ns, then
# 8 bins per octave from 64 ns to 4,096 ns.
EDGES = [i * UNIT for i in range(16)] + [((8 + s) << o) * UNIT for o in range(1, 7) for s in range(8)]
N_EVENTS = int(os.environ.get("HIST_EVENTS", "60000"))


def bin_of(lat):
    return bisect.bisect_right(EDGES, lat) - 1


def edge_ns(b):
    return EDGES[b] / 256


async def reset(d):
    cocotb.start_soon(Clock(d.clk, 6400, unit="ps").start())
    for s in (d.valid, d.lat, d.clear, d.rd_en, d.rd_bin):
        s.value = 0
    d.rst.value = 1
    for _ in range(3):
        await RisingEdge(d.clk)
    d.rst.value = 0


async def read_all(d):
    """All 64 bins through the host port; d needs clk and the four read signals."""
    out = []
    for b in range(64):
        d.rd_en.value = 1
        d.rd_bin.value = b
        await RisingEdge(d.clk)
        d.rd_en.value = 0
        for _ in range(100):
            await RisingEdge(d.clk)
            if int(d.rd_valid.value):
                break
        else:
            raise AssertionError(f"no answer for bin {b}")
        out.append(int(d.rd_cnt.value))
    return out


@cocotb.test()
async def test_bin_edges(dut):
    """The first and the last value of every bin, the smallest and the largest latency; and an untouched bin reads 0."""
    assert len(EDGES) == 64 and EDGES == sorted(EDGES) and EDGES[63] == 3840 * 256
    assert all((b - a) / a <= 0.125 for a, b in zip(EDGES[16:], EDGES[17:]))
    await reset(dut)
    assert await read_all(dut) == [0] * 64
    lats = [v for i, e in enumerate(EDGES) for v in (e, e + 1, (EDGES[i + 1] if i < 63 else 4096 * 256) - 1)]
    lats += [4096 * 256, 4097 * 256] + [1 << k for k in range(20, LAT_W)] + [(1 << LAT_W) - 1]
    want = [0] * 64
    random.Random(1).shuffle(lats)
    for v in lats:
        dut.valid.value = 1
        dut.lat.value = v
        want[bin_of(v)] += 1
        await RisingEdge(dut.clk)
    dut.valid.value = 0
    for _ in range(6):
        await RisingEdge(dut.clk)
    assert await read_all(dut) == want
    assert min(want) >= 3 and sum(want) == len(lats)
    # a count close to its full width: the carry goes through all bits, then it wraps like lat_cnt
    dut.mem[5].value = 0xFFFFFFFD
    await RisingEdge(dut.clk)
    for i in range(4):
        dut.valid.value = 1
        dut.lat.value = EDGES[5]
        await RisingEdge(dut.clk)
    dut.valid.value = 0
    for _ in range(6):
        await RisingEdge(dut.clk)
    assert (await read_all(dut))[5] == 1


@cocotb.test()
async def test_hazards_clear_and_reads(dut):
    """Random traffic against a model without any pipeline inside: a count is what has been written, nothing is stale."""
    await reset(dut)
    rng = random.Random(7)
    cnt = [0] * 64
    s = [None] * 3                                     # bins of the events in S1, S2, S3
    req, hb, due = False, 0, {}
    n = dict(same1=0, same2=0, same3=0, clears=0, reads=0, waited=0)
    hist = [None] * 3
    dens, few, clr = 1.0, 2, 0.0
    for c in range(N_EVENTS):
        if c % 500 == 0:
            dens, few, clr = rng.choice((1.0, 0.9, 0.5, 0.1)), rng.choice((1, 2, 3, 64)), rng.choice((0.0, 0.01, 0.1))
        v, cl, re = rng.random() < dens, rng.random() < clr, rng.random() < 0.3
        b, rb = rng.randrange(few), rng.randrange(few)
        hi = EDGES[b + 1] if b < 63 else 1 << LAT_W
        lat = rng.randrange(EDGES[b], hi)
        dut.valid.value, dut.lat.value, dut.clear.value = int(v), lat, int(cl)
        dut.rd_en.value, dut.rd_bin.value = int(re), rb
        await RisingEdge(dut.clk)                      # values read here are those of cycle c
        got = int(dut.rd_cnt.value) if int(dut.rd_valid.value) else None
        assert got == due.pop(c, None), f"cycle {c}: host read"
        # ---- the model
        go = req and s[0] is None
        if go:
            due[c + 3] = cnt[hb]
            n["reads"] += 1
        n["waited"] += req and not go
        if cl:
            cnt, s = [0] * 64, [None] * 3
            n["clears"] += 1
        else:
            if s[2] is not None:
                cnt[s[2]] += 1
            s = [b if v else None, s[0], s[1]]
        req, hb = re or (req and not go), rb if re else hb
        if v:
            n["same1"] += hist[0] == b
            n["same2"] += hist[1] == b and hist[0] != b
            n["same3"] += hist[2] == b and b not in hist[:2]
        hist = [b if v else None] + hist[:2]
    dut.valid.value = dut.clear.value = dut.rd_en.value = 0
    for x in range(8):
        await RisingEdge(dut.clk)
        got = int(dut.rd_cnt.value) if int(dut.rd_valid.value) else None
        assert got == due.pop(N_EVENTS + x, None)
        if req and s[0] is None:
            due[N_EVENTS + x + 3], req = cnt[hb], False
        if s[2] is not None:
            cnt[s[2]] += 1
        s = [None, s[0], s[1]]
    assert await read_all(dut) == cnt
    dut._log.info(f"histogram hazards: {n}")
    assert all(v > N_EVENTS // 1000 for v in n.values()), n
