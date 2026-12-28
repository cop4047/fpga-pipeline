"""cocotb test for mdp_tx_fifo, compared in every cycle with a Python queue of frames.

The bench plays the transmitter (12 beats in a row, a new frame only while `room` is 1 and the kill is off, also right behind the last one), the MAC (any pattern of m_tready) and
the way mdp_itch_top holds the kill (until nothing is stored).  What has to hold:
  * a beat is on m_* in the cycle in which the transmitter brings it, if nothing waits in front of it, and stays there unchanged until the MAC takes it
  * m_* does not depend on m_tready: both values are tried in the same cycle
  * nothing is lost, whatever the MAC does
  * a frame is shown if the kill was off in the cycle before its first beat could be; otherwise it is taken out as a whole.  A frame that was shown is finished
  * the stamp comes with the handshake of the first beat, `dropped` once for every frame that is taken out"""
import random
from collections import Counter, deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

DEPTH, FRAME, SPARE = 64, 12, 2


class Bench:
    def __init__(self, dut, seed):
        self.d, self.rng, self.seen = dut, random.Random(seed), Counter()

    async def reset(self):
        d = self.d
        for s in (d.kill, d.s_tdata, d.s_tkeep, d.s_tvalid, d.s_tlast, d.s_first, d.s_stamp, d.m_tready):
            s.value = 0
        d.rst.value = 1
        for _ in range(3):
            await RisingEdge(d.clk)
        d.rst.value = 0
        await RisingEdge(d.clk)
        self.q = deque()                                                # beats that are stored: (frame number, beat, data, stamp)
        self.beat, self.nr = None, 0                                    # what the transmitter shows in the coming cycle
        self.kill_q, self.room_q = 0, 1                                 # kill and count <= ... of the cycle before
        self.fate = {}                                                  # frame -> shown?
        self.taken, self.gone, self.peak, self.word = [], [], 0, None

    async def run(self, cycles, ready, want=lambda t: True, kill=lambda t: False):
        """One clock per step.  ready(t, sent): may the MAC take a beat?  want(t): is there an order?  kill(t): the raw switch, before it is held."""
        d, rng, raw = self.d, self.rng, False
        for t in range(cycles):
            k = bool(raw or (self.kill_n and self.stored))
            raw = kill(t)
            self.kill_n, self.stored = k, len(self.q)
            s = None
            if self.beat is not None:
                if self.beat == 0:
                    self.stamp = rng.getrandbits(40)
                s = (self.nr, self.beat, rng.getrandbits(64), self.stamp)
            d.kill.value = int(k)
            d.s_tvalid.value = int(s is not None)
            d.s_tdata.value = s[2] if s else rng.getrandbits(64)
            d.s_tkeep.value = 0x07 if s and s[1] == FRAME - 1 else 0xFF
            d.s_tlast.value = int(s[1] == FRAME - 1) if s else 0
            d.s_first.value = int(s[1] == 0) if s else 0
            d.s_stamp.value = s[3] if s and s[1] == 0 else rng.getrandbits(40)
            r = int(ready(t, self.taken))
            # ---- what has to be there
            head = self.q[0] if self.q else s
            if head and head[1] == 0 and head[0] not in self.fate:
                self.fate[head[0]] = not self.kill_q
                self.seen["frame taken out"] += self.kill_q
            show = head is not None and self.fate[head[0]]
            for val in ((1 - r, r) if rng.random() < 0.3 else (r,)):
                d.m_tready.value = val
                await Timer(1, "ns")
                assert int(d.m_tvalid.value) == show, f"cycle {t}: tvalid"
                if show:
                    got = (int(d.m_tdata.value), int(d.m_tkeep.value), int(d.m_tlast.value))
                    assert got == (head[2], 0x07 if head[1] == FRAME - 1 else 0xFF, int(head[1] == FRAME - 1)), f"cycle {t}: frame {head[0]} beat {head[1]}"
                first = bool(show and val and head[1] == 0)
                assert int(d.m_first.value) == first
                if first:
                    assert int(d.m_stamp.value) == head[3], f"cycle {t}: stamp of frame {head[0]}"
                assert int(d.dropped.value) == (head is not None and not show and head[1] == FRAME - 1)
            assert int(d.count.value) == len(self.q)
            assert int(d.room.value) == self.room_q, f"cycle {t}: room"
            # ---- the edge
            go = head is not None and (not show or r)
            self.seen["stored and bypass"] += bool(s and self.q)
            self.seen["kill while the first beat waits"] += bool(k and show and head[1] == 0 and not r)
            self.seen["kill in the middle of a frame that is shown"] += bool(k and show and head[1] and self.q)
            self.seen["last beat of one frame, first of the next stored"] += bool(go and head[1] == FRAME - 1 and len(self.q) > 1)
            self.room_q, self.kill_q = int(len(self.q) <= DEPTH - FRAME - SPARE), k
            if s:
                self.q.append(s)
            if go:
                (self.taken if show else self.gone).append(self.q.popleft()[:2])
            assert len(self.q) <= DEPTH, "a beat is lost"
            self.peak = max(self.peak, len(self.q))
            idle = self.beat in (None, FRAME - 1)                       # the transmitter decides while its last beat is out
            if idle:
                go_on = int(d.room.value) and not k and want(t)
                self.nr += self.beat is not None
                self.beat = 0 if go_on else None
            else:
                self.beat += 1
            await RisingEdge(d.clk)

    kill_n, stored = False, 0

    def check(self):
        assert not self.q and self.beat is None, "not empty"
        whole = [(n, b) for n in range(self.nr) for b in range(FRAME)]
        assert sorted(self.taken + self.gone) == whole and self.taken == sorted(self.taken), "frames lost, cut or out of order"


@cocotb.test()
async def test_bypass(dut):
    """A MAC that is always ready: nothing is ever stored, so every beat is on m_* in its own cycle."""
    cocotb.start_soon(Clock(dut.clk, 6400, unit="ps").start())
    b = Bench(dut, 1)
    await b.reset()
    await b.run(1500, lambda t, x: True, want=lambda t: b.rng.random() < (0.05 if t < 700 else 1))
    await b.run(20, lambda t, x: True, want=lambda t: False)
    b.check()
    assert b.peak == 0 and b.nr > 80, (b.peak, b.nr)


@cocotb.test()
async def test_mac_that_stops(dut):
    """It takes nothing for a long time, from every beat of a frame on: five frames fit, or what is left of one and more, never a beat too many.  Then all of them leave."""
    cocotb.start_soon(Clock(dut.clk, 6400, unit="ps").start())
    b, peaks = Bench(dut, 2), set()
    for k in range(60):                                                 # so many beats are taken first
        await b.reset()
        slow = k >= 30                                                  # with some beats stored already
        await b.run(k + 90 if slow else k + 1, lambda t, x: t % 9 < 7 if slow else True)
        b.peak = len(b.q)
        await b.run(120, lambda t, x: False)
        assert b.beat is None and DEPTH - FRAME - SPARE < b.peak <= DEPTH
        peaks.add(b.peak)
        await b.run(DEPTH + 40, lambda t, x: True, want=lambda t: False)
        b.check()
    dut._log.info(f"stored behind a MAC that has stopped: {sorted(peaks)} beats")
    assert 60 in peaks and max(peaks) == DEPTH, peaks


@cocotb.test()
async def test_random(dut):
    """Every pace of the MAC, orders rare and dense, the kill switch short and long, also raised again while frames are being taken out."""
    cocotb.start_soon(Clock(dut.clk, 6400, unit="ps").start())
    b = Bench(dut, 3)
    rng, n = b.rng, Counter()
    for ep in range(60):
        await b.reset()
        p, busy, kills = rng.choice((0.05, 0.3, 0.5, 0.8, 0.83, 0.9, 1)), rng.choice((0.02, 0.2, 1, 1)), rng.choice((0, 0.004, 0.02, 0.1))
        burst, hold = rng.random() < 0.3, rng.choice((0, 0, 0.8, 0.98))
        state = dict(r=True, k=False)

        def ready(t, x):
            if burst:                                                   # long runs of one value
                state["r"] ^= rng.random() < 0.03
                return state["r"]
            return rng.random() < p

        def kill(t):
            state["k"] = rng.random() < (hold if state["k"] else kills)
            return state["k"]
        await b.run(600, ready, want=lambda t: rng.random() < busy, kill=kill)
        await b.run(FRAME + DEPTH + 40, lambda t, x: True, want=lambda t: False)
        b.check()
        n["sent"] += len(b.taken) // FRAME
        n["taken out"] += len(b.gone) // FRAME
    dut._log.info(f"{dict(n)}, {dict(b.seen)}")
    assert min(n.values()) > 150 and min(b.seen.values()) >= 20 and len(b.seen) == 5, (n, b.seen)
