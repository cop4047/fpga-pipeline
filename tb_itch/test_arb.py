"""cocotb test for mdp_ab_arb: two lines with the same numbered messages in, one stream out, compared in every cycle with a model of the rule.

The rule, from the comment of the module and from docs/ITCH50.md, "Two lines":
  * the message that is due goes out as soon as one line shows it, line A's copy if both do
  * a copy whose number is already behind is thrown away, also while the output is blocked
  * what is due is given up at once if both lines show later numbers; if only one does and the other one is silent, after `hold` such cycles since the last message went out,
    or as soon as the line needs its places.  Then the smallest number at hand is due
A second check looks only at what came out: with a wait longer than one line lags behind the other, every message that came on at least one line is there, once and in order.
"""
import random
from collections import Counter

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

MASK = (1 << 64) - 1


def word(num):
    """What a message says: here a function of its number, and different on the two lines in the top bit, to see which copy was used."""
    return (num * 0x9E37 ^ num >> 16) & 0x7FFF


class Bench:
    def __init__(self, dut, seed):
        self.d, self.rng, self.seen = dut, random.Random(seed), Counter()

    async def reset(self):
        d = self.d
        for s in (d.a_valid, d.b_valid, d.a_num, d.b_num, d.a_data, d.b_data, d.a_press, d.b_press, d.o_rd, d.cfg_hold):
            s.value = 0
        d.rst.value = 1
        for _ in range(3):
            await RisingEdge(d.clk)
        d.rst.value = 0
        self.due, self.waited, self.lost, self.jumped, self.out = 1, 0, 0, False, []
        self.pending_lost = 0

    async def run(self, lines, hold, ready=lambda t: True, press=lambda t: (False, False), limit=200000):
        """lines: for A and B a list of (cycle from which on the message can be there, number).  Runs until everything has been taken."""
        d, rng = self.d, self.rng
        d.cfg_hold.value = hold
        pos, t, quiet = [0, 0], 0, 0
        while quiet < 3:
            assert t < limit, f"stuck: {self.due} is due, {pos} of {[len(x) for x in lines]} taken"
            heads = [q[p][1] if p < len(q) and q[p][0] <= t else None for q, p in zip(lines, pos)]
            r, pr = int(ready(t)), press(t)
            for i, (v, n, w, p) in enumerate(((d.a_valid, d.a_num, d.a_data, d.a_press), (d.b_valid, d.b_num, d.b_data, d.b_press))):
                v.value = int(heads[i] is not None)
                n.value = heads[i] if heads[i] is not None else rng.choice((self.due, self.due + 1, rng.getrandbits(64)))     # without `valid` it means nothing
                w.value = word(heads[i]) | i << 15 if heads[i] is not None else rng.getrandbits(16)
                p.value = int(pr[i])
            d.o_rd.value = r
            await Timer(1, "ns")
            # ---- the rule
            giver = next((i for i in (0, 1) if heads[i] == self.due), None)
            old = [h is not None and h < self.due for h in heads]
            ahead = [h is not None and h > self.due for h in heads]
            take = giver is not None and r
            assert int(d.o_valid.value) == (giver is not None), f"cycle {t}: heads {heads}, due {self.due}: o_valid"
            if giver is not None:
                assert int(d.o_data.value) == word(self.due) | giver << 15, f"cycle {t}: message {self.due}, line {'AB'[giver]}"
            pops = [bool(old[i] or (take and giver == i)) for i in (0, 1)]
            assert [int(d.a_rd.value), int(d.b_rd.value)] == pops, f"cycle {t}: heads {heads}, due {self.due}: taken from the lines"
            assert [int(d.ev_a.value), int(d.ev_b.value)] == [take and giver == i for i in (0, 1)], f"cycle {t}: which line"
            assert int(d.ev_old.value) == sum(old), f"cycle {t}: copies thrown away"
            assert int(d.ev_jump.value) == self.jumped, f"cycle {t}: gap reported"
            assert int(d.lost.value) == self.lost & MASK, f"cycle {t}: lost"
            self.lost += self.pending_lost
            self.pending_lost, self.jumped = 0, False
            # ---- what the edge does
            if take:
                self.out.append(self.due)
                self.due, self.waited = self.due + 1, 0
                self.seen["other line ahead" if any(ahead) else "in step"] += 1
            elif giver is None and any(ahead):
                who = ahead.index(True)
                silent = heads[1 - who] is None
                why = "both ahead" if all(ahead) else "waited" if silent and self.waited >= hold else "press" if silent and pr[who] else None
                if why:
                    to = min(h for h, x in zip(heads, ahead) if x)
                    self.pending_lost, self.jumped = to - self.due, True
                    self.due, self.waited = to, 0
                    self.seen[why] += 1
                elif silent:
                    self.waited += 1
                else:
                    self.seen["clock stands still"] += self.waited > 0
            elif not any(ahead):
                self.waited = 0
            await RisingEdge(d.clk)
            pos = [p + x for p, x in zip(pos, pops)]
            quiet = quiet + 1 if all(p == len(q) for p, q in zip(pos, lines)) else 0
            t += 1
        assert self.out == sorted(set(self.out))


def timetable(rng, nums, lag, loss, spread=3, burst=0.3):
    """One line: every message with the cycle in which it arrives.  Some are lost, now and then several in a row."""
    out, t, miss = [], 0, 0
    for n in nums:
        t += 0 if rng.random() < burst else rng.randrange(spread)
        miss = miss - 1 if miss else rng.choice((0, 0, 1, 5)) + 1 if rng.random() < loss else 0
        if not miss:
            out.append((t + lag, n))
    return out


async def begin(dut, seed):
    b = Bench(dut, seed)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    await b.reset()
    return b


@cocotb.test()
async def test_small_cases(dut):
    """Every way in which four messages can be lost on two lines, for three lags and three waits; what has to come out is written down here."""
    b = await begin(dut, 1)
    n = 0
    for hold, lag in ((0, 0), (0, 3), (9, 0), (9, 3), (9, 8), (2, 8)):
        for ma in range(16):
            for mb in range(16):
                await b.reset()
                a, c = ([(5 * i + lag * k, i + 1) for i in range(4) if m >> i & 1] for k, m in enumerate((ma, mb)))
                await b.run([a, c], hold)
                got, either = set(b.out), {i + 1 for i in range(4) if (ma | mb) >> i & 1}
                if hold > lag:
                    assert got == either, f"hold {hold} lag {lag} A {ma:04b} B {mb:04b}: {b.out}"
                else:                                                    # A's messages are always used; one that only B has is lost once A has shown a later one long enough
                    assert {x for _, x in a} <= got <= either
                n += 1
    # lag 8, wait 2: A has lost 2 and shows 3 in cycle 10; B's copy of 2 comes in cycle 13
    await b.reset()
    await b.run([[(0, 1), (10, 3)], [(8, 1), (13, 2), (18, 3)]], 2)
    assert b.out == [1, 3]
    await b.reset()
    await b.run([[(0, 1), (10, 3)], [(8, 1), (13, 2), (18, 3)]], 3)
    assert b.out == [1, 2, 3]
    dut._log.info(f"{n} cases")


@cocotb.test()
async def test_random(dut):
    b = await begin(dut, 2)
    rng, total = b.rng, 0
    for k in range(160):
        await b.reset()
        nums, x = [], rng.choice((1, 1, 2, 200, (1 << 32) - 40, (1 << 63) - 40, rng.getrandbits(63)))
        for _ in range(rng.choice((30, 300))):
            nums.append(x)
            x += 1 if rng.random() < 0.98 else rng.choice((2, 3, 1 << 16, 1 << 32, 1 << 48))             # some come on neither line
        lag, loss = rng.choice((0, 0, 1, 2, 7, 40)), rng.choice((0, 0.02, 0.2, 0.6))
        lines = [timetable(rng, nums, 0, loss), timetable(rng, nums, lag, rng.choice((loss, 0)))]
        if rng.random() < 0.5:
            lines.reverse()
        if rng.random() < 0.1:
            lines[rng.randrange(2)] = []
        hold, p = rng.choice((0, 1, 3, 20, 60)), rng.choice((1, 1, 0.9, 0.4))
        pp = rng.choice((0, 0, 0.02, 0.5))
        await b.run(lines, hold, lambda t: rng.random() < p, lambda t: (rng.random() < pp, rng.random() < pp))
        total += len(b.out)
    dut._log.info(f"{total} messages; {dict(b.seen)}")
    assert all(b.seen[x] > 20 for x in ("in step", "other line ahead", "both ahead", "waited", "press", "clock stands still"))


@cocotb.test()
async def test_nothing_is_lost(dut):
    """The promise: the wait is longer than the lines lie apart, so whatever came on one of them comes out.  And the control: without the wait it does not."""
    b = await begin(dut, 3)
    rng, short = b.rng, 0
    for k in range(60):
        nums = list(range(1, 400))
        lag = rng.choice((1, 10, 50))
        state = rng.getstate()
        a = timetable(rng, nums, 0, 0.1, spread=4)
        rng.setstate(state)
        full = timetable(rng, nums, 0, 0, spread=4)                      # the same departure times cannot be had with another number of draws, so take these for both
        times = dict((n, t) for t, n in full)
        gone = [set(rng.sample(nums, 40)), set(rng.sample(nums, 40))]
        lines = [[(times[n] + lag * i, n) for n in nums if n not in gone[i]] for i in (0, 1)]
        if k % 2:
            lines.reverse()
        want = [n for n in nums if not (n in gone[0] and n in gone[1])]
        await b.reset()
        await b.run(lines, lag + 5, lambda t: True)
        assert b.out == want
        assert int(dut.lost.value) == max(want) - len(want)
        await b.reset()
        await b.run(lines, 0, lambda t: True)
        short += len(want) - len(b.out)
        del a
    dut._log.info(f"without the wait {short} messages would have been lost that one line had")
    assert short > 200


@cocotb.test()
async def test_wait_is_exact(dut):
    """A line whose partner is silent goes on after exactly `hold` cycles, also for waits that need all 16 bits; and the count starts again with every message."""
    b = await begin(dut, 4)
    for hold in (0, 1, 2, 100, 255, 256, 5000, 65535):
        await b.reset()
        await b.run([[(0, 1), (0, 3), (0, 4), (0, 9)], []], hold)       # the model in run() has the exact cycle
        assert b.out == [1, 3, 4, 9]
        assert int(dut.lost.value) == 5
