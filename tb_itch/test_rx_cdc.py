"""cocotb test for mdp_rx_cdc: frames of a MAC on its own clock, seen from the network clock.

  * with clocks as they are on a real line (up to 200 ppm apart) every beat arrives, unchanged and in order, 1 to 3 cycles later
  * with a line clock that is much too fast frames get lost.  Each frame that leaves is then either one that came in, complete and with the MAC's own verdict, or it ends with
    "damaged" and what is in front of that end is the beginning of a frame that is lost.  `ovf` counts exactly the lost ones
Built with MDP_CDC_SIM: a bit that changes shortly before the sampling edge is seen old or new at random.
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer
from cocotb.utils import get_sim_time


def ps():
    return int(round(get_sim_time("ps")))


class Bench:
    def __init__(self, dut, seed):
        self.d, self.rng, self.tasks = dut, random.Random(seed), []

    async def start(self, line_ps, net_ps, phase_ps):
        d = self.d
        for t in self.tasks:
            t.cancel()
        self.out, self.cur, self.n_ovf, self.t_in, self.t_out = [], [], 0, [], []
        d.s_tvalid.value = 0
        for s in (d.s_tdata, d.s_tkeep, d.s_tlast, d.s_tuser):
            s.value = 0
        d.rst.value = d.rrst.value = 1

        async def late():
            await Timer(phase_ps + 1, "ps")
            await self.clock(d.rclk, line_ps)
        self.tasks = [cocotb.start_soon(self.clock(d.clk, net_ps)), cocotb.start_soon(late())]
        await Timer(8 * max(line_ps, net_ps), "ps")
        await RisingEdge(d.clk)
        d.rst.value = 0
        await RisingEdge(d.rclk)
        d.rrst.value = 0
        self.tasks += [cocotb.start_soon(self.watch()), cocotb.start_soon(self.count())]
        for _ in range(4):
            await RisingEdge(d.rclk)

    @staticmethod
    async def clock(pin, period):
        while True:
            pin.value = 1
            await Timer(period // 2, "ps")
            pin.value = 0
            await Timer(period - period // 2, "ps")

    async def watch(self):
        d = self.d
        while True:
            await RisingEdge(d.clk)
            if int(d.m_tvalid.value):
                self.t_out.append(ps())
                self.cur.append((int(d.m_tdata.value), int(d.m_tkeep.value)))
                if int(d.m_tlast.value):
                    self.out.append((self.cur, int(d.m_tuser.value)))
                    self.cur = []

    async def count(self):
        while True:
            await RisingEdge(self.d.rclk)
            self.n_ovf += int(self.d.ovf.value)

    async def send(self, beats, bad, idle=0.0, gap=0):
        d, rng = self.d, self.rng
        for i, (data, keep) in enumerate(beats):
            while rng.random() < idle:
                d.s_tvalid.value, d.s_tlast.value, d.s_tuser.value = 0, rng.getrandbits(1), rng.getrandbits(1)
                await RisingEdge(d.rclk)
            last = i == len(beats) - 1
            d.s_tdata.value, d.s_tkeep.value, d.s_tvalid.value, d.s_tlast.value = data, keep, 1, int(last)
            d.s_tuser.value = int(bad) if last else rng.getrandbits(1)
            await RisingEdge(d.rclk)
            self.t_in.append(ps())
        d.s_tvalid.value = 0
        d.s_tlast.value = rng.getrandbits(1)
        for _ in range(gap):
            await RisingEdge(d.rclk)

    def frame(self, n):
        return [(self.rng.getrandbits(64), 0xFF if i < n - 1 else (1 << self.rng.randrange(1, 9)) - 1) for i in range(n)]


@cocotb.test()
async def test_line_clocks(dut):
    """The worst a real line can do: 200 ppm apart in both directions, and 0; frames of 8 to 190 beats, three cycles of preamble, checksum and gap between them."""
    b, lags = Bench(dut, 1), set()
    for line_ps, phase in [(6400, p) for p in range(0, 6400, 800)] + [(6399, 0), (6401, 0), (6399, 3000), (6401, 3000)]:
        await b.start(line_ps, 6400, phase)
        sent = []
        for _ in range(60):
            f, bad = b.frame(b.rng.choice((8, 9, 20, 190))), b.rng.random() < 0.2
            sent.append((f, int(bad)))
            await b.send(f, bad, idle=b.rng.choice((0, 0, 0.1)), gap=3)
        for _ in range(20):
            await RisingEdge(dut.clk)
        assert b.out == sent and not b.cur and b.n_ovf == 0, f"{line_ps} ps, phase {phase}"
        lags |= {(o - i) / 6400 for i, o in zip(b.t_in, b.t_out)}
    dut._log.info(f"a beat is used {min(lags):.2f} to {max(lags):.2f} network cycles after the edge that captured it")
    assert 2 < min(lags) and max(lags) < 5


@cocotb.test()
async def test_does_not_fit(dut):
    """A line clock that is 1.1 to 3 times as fast as the network clock."""
    b, whole, cut, gone = Bench(dut, 2), 0, 0, 0
    for line_ps in (5800, 4000, 3000, 2133) * 2:
        for k in range(6):
            await b.start(line_ps, 6400, b.rng.randrange(6400))
            sent = []
            for _ in range(80):
                f, bad = b.frame(b.rng.choice((1, 2, 3, 8, 12, 20, 40, 190))), b.rng.random() < 0.2
                sent.append((f, int(bad)))
                await b.send(f, bad, idle=b.rng.choice((0, 0, 0.3)), gap=b.rng.choice((0, 0, 1, 3, 30)))
            for _ in range(60):
                await RisingEdge(dut.clk)
            assert not b.cur, "a frame without an end"
            i, lost = 0, 0
            for beats, bad in b.out:
                while i < len(sent) and not (sent[i] == (beats, bad) or (bad and beats[-1] == (0, 1) and len(beats) > 1 and sent[i][0][:len(beats) - 1] == beats[:-1])):
                    i, lost, gone = i + 1, lost + 1, gone + 1
                assert i < len(sent), f"a frame that nobody sent: {len(beats)} beats, damaged={bad}"
                complete = sent[i] == (beats, bad)
                whole, cut, lost = whole + complete, cut + (not complete), lost + (not complete)
                i += 1
            gone += len(sent) - i
            lost += len(sent) - i
            assert b.n_ovf == lost, f"{b.n_ovf} counted, {lost} lost"
    dut._log.info(f"{whole} frames complete, {cut} cut and marked as damaged, {gone} left out as a whole")
    assert min(whole, cut, gone) > 50
