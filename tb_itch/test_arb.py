"""cocotb test for mdp_ab_arb: two lines with the same numbered messages in, one stream out, compared in every cycle with a model of the rule.

The rule, from the comment of the module and from docs/ITCH50.md, "Two lines":
  * the message that is due goes out as soon as one line shows it, line A's copy if both do
  * a copy whose number is already behind is thrown away, also while the output is blocked
  * what is due is given up at once if both lines show later numbers; if only one does and the other one is silent, after `hold` such cycles since the last message went out,
    or as soon as the line needs its places.  Then the smallest number at hand is due
  * a word in doubt is not used and does not say that its line is ahead.  If its line finds that the number is wrong it is thrown away.  It is right if the other line shows the
    same text under the same number, in doubt as well, or if the other line is ahead of it and has waited in vain
  * a line that is ahead waits `hold` cycles from its last message on, whatever the other line shows, but for a word in doubt in front of its own: that one gets `hold` cycles of its own
  * both heads in doubt, and one of them was put off by its line: after `hold` cycles, or if a line needs its places, the smaller one is right; with equal numbers the one that was put off
  * two lines that have nothing at hand and whose heartbeats say the same later number: it is due at once.  One line alone has to say it twice while the other one is not
    heard, and then `hold` cycles have to pass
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
        for s in (d.a_valid, d.b_valid, d.a_num, d.b_num, d.a_data, d.b_data, d.a_press, d.b_press, d.o_rd, d.cfg_hold, d.a_pend, d.b_pend, d.a_dead, d.b_dead, d.a_put, d.b_put,
                  d.a_live, d.b_live, d.a_say, d.b_say, d.a_say_rep, d.b_say_rep, d.a_say_vld, d.b_say_vld, d.a_say_num, d.b_say_num):
            s.value = 0
        d.rst.value = 1
        for _ in range(3):
            await RisingEdge(d.clk)
        d.rst.value = 0
        self.due, self.waited, self.lost, self.jumped, self.out = 1, 0, 0, False, []
        self.pending_lost, self.held, self.trust = 0, False, [False, False]
        self.alone, self.heard, self.told = [False, False], [False, False], None     # a line's heartbeat counts alone; line heard since the other one's heartbeat; (number, alone)
        self.jump_at = []

    async def run(self, lines, hold, ready=lambda t: True, press=lambda t: (False, False), limit=200000, beats=((), ()), rest=0):
        """lines: for A and B a list of (cycle from which on the message can be there, number), and for a word in doubt also (cycle in which the line decides, right?, text[, cycle in which it is put off]).
        text: True: the one of its number, False: another one, (n,): the one of message n, which is what a packet with a wrong number brings.
        beats: for A and B a list of (cycle, number or None): an intact packet, with a number: a heartbeat that says that messages in front of this number are missing.
        Runs until everything has been taken, and `rest` cycles more."""
        d, rng = self.d, self.rng
        d.cfg_hold.value = hold
        pos, t, quiet, verdict = [0, 0], 0, 0, {}
        lines = [[(*x, None, None, True, None) if len(x) == 2 else (*x, None)[:6] for x in q] for q in lines]
        beats, level, said = [dict(x) for x in beats], [None, None], [None, None]
        due_beats = [{}, {}]
        while quiet < 3 or t < rest:
            assert t < limit, f"stuck: {self.due} is due, {pos} of {[len(x) for x in lines]} taken"
            here = [q[p] if p < len(q) and q[p][0] <= t else None for q, p in zip(lines, pos)]
            heads = [h and h[1] for h in here]
            known = [None if h is None or h[2] is None else verdict.get((i, pos[i]), h[3] if h[2] <= t else None) for i, h in enumerate(here)]
            pend = [h is not None and h[2] is not None and k is None for h, k in zip(here, known)]
            dead = [h is not None and h[2] is not None and k is False for h, k in zip(here, known)]
            put = [p and h[5] is not None and h[5] <= t for h, p in zip(here, pend)]
            r, pr = int(ready(t)), press(t)
            text = [None if h is None else word(h[4][0]) if isinstance(h[4], tuple) else word(h[1]) ^ (not h[4]) for h in here]
            for i, (v, n, w, p, x, y, z) in enumerate(((d.a_valid, d.a_num, d.a_data, d.a_press, d.a_pend, d.a_dead, d.a_put), (d.b_valid, d.b_num, d.b_data, d.b_press, d.b_pend, d.b_dead, d.b_put))):
                v.value = int(heads[i] is not None)
                n.value = heads[i] if heads[i] is not None else rng.choice((self.due, self.due + 1, rng.getrandbits(64)))     # without `valid` it means nothing
                w.value = text[i] | i << 15 if heads[i] is not None else rng.getrandbits(16)
                p.value, x.value, y.value, z.value = int(pr[i]), int(pend[i]), int(dead[i]), int(put[i])
            # what the framers say: `live` now, `say` two cycles later, and the level from then on until something new comes
            live, say, rep = [False, False], [False, False], [False, False]
            for i in (0, 1):
                if t in beats[i]:
                    live[i] = True
                    due_beats[i][t + 2] = beats[i][t]
                if t in due_beats[i]:
                    n = due_beats[i].pop(t)
                    say[i], rep[i], level[i] = n is not None, n is not None and n == level[i], n
            for i, (l, s, q, v, n) in enumerate(((d.a_live, d.a_say, d.a_say_rep, d.a_say_vld, d.a_say_num), (d.b_live, d.b_say, d.b_say_rep, d.b_say_vld, d.b_say_num))):
                l.value, s.value, q.value, v.value = int(live[i]), int(say[i]), int(rep[i]), int(level[i] is not None)
                n.value = level[i] if level[i] is not None else rng.getrandbits(64)
            d.o_rd.value = r
            await Timer(1, "ns")
            # ---- the rule
            sure = [h is not None and not p and not x for h, p, x in zip(heads, pend, dead)]
            giver = next((i for i in (0, 1) if sure[i] and heads[i] == self.due), None)
            old = [h is not None and (x or h < self.due) for h, x in zip(heads, dead)]
            ahead = [s and h > self.due for h, s in zip(heads, sure)]
            open_ = [p and not o for p, o in zip(pend, old)]
            silent = [h is None for h in heads]
            take = giver is not None and r
            assert int(d.o_valid.value) == (giver is not None), f"cycle {t}: heads {heads}, due {self.due}: o_valid"
            if giver is not None:
                assert int(d.o_data.value) == text[giver] | giver << 15, f"cycle {t}: message {self.due}, line {'AB'[giver]}"
            pops = [bool(old[i] or (take and giver == i)) for i in (0, 1)]
            assert [int(d.a_rd.value), int(d.b_rd.value)] == pops, f"cycle {t}: heads {heads}, due {self.due}: taken from the lines"
            assert [int(d.ev_a.value), int(d.ev_b.value)] == [take and giver == i for i in (0, 1)], f"cycle {t}: which line"
            assert int(d.ev_old.value) == sum(old), f"cycle {t}: copies thrown away"
            assert int(d.ev_jump.value) == self.jumped, f"cycle {t}: gap reported"
            assert int(d.lost.value) == self.lost & MASK, f"cycle {t}: lost"
            assert [int(d.a_trust.value), int(d.b_trust.value)] == self.trust, f"cycle {t}: heads {heads}, in doubt {pend}: vouched for"
            for i in (0, 1):
                if self.trust[i] and known[i] is None:
                    verdict[i, pos[i]] = True
            self.lost += self.pending_lost
            self.pending_lost, self.jumped = 0, False
            # ---- what the edge does
            out_of_time = self.waited >= hold
            front = [open_[i] and ahead[1 - i] and heads[i] < heads[1 - i] for i in (0, 1)]       # a word in doubt in front of a certain one
            stuck = all(open_) and any(put)
            tired = [ahead[i] and (((silent[1 - i] or (open_[1 - i] and (self.held or not front[1 - i]))) and out_of_time) or ((silent[1 - i] or open_[1 - i]) and pr[i])) for i in (0, 1)]
            vouch = [open_[i] and tired[1 - i] and heads[i] < heads[1 - i] for i in (0, 1)]     # the other line has a hole there for certain, so nothing contradicts this word
            if stuck and ((self.held and out_of_time) or any(pr)):
                small = heads.index(min(heads)) if heads[0] != heads[1] else put.index(True)
                vouch[small] = True
                self.seen["vouched for: put off, both in doubt" if heads[0] != heads[1] else "vouched for: put off, the same number"] += 1
            twins = all(open_) and heads[0] == heads[1] and text[0] == text[1]
            held = any(front) or stuck
            behind = any(ahead[i] and open_[1 - i] and not front[1 - i] for i in (0, 1))
            alone = any((ahead[i] or open_[i]) and silent[1 - i] for i in (0, 1))
            told = self.told is not None and all(silent)
            why = to = None
            if all(ahead):
                why = "both ahead"
            elif any(tired[i] and not vouch[1 - i] for i in (0, 1)):
                who = ahead.index(True)
                why = ("waited" if silent[1 - who] else "waited for a word in doubt") if out_of_time and (silent[1 - who] or self.held or not front[1 - who]) else "press"
            if why:
                to = min(h for h, x in zip(heads, ahead) if x)
            elif told and (not self.told[1] or out_of_time):
                why, to = "one line says it twice" if self.told[1] else "both lines say it", self.told[0]
            for i in (0, 1):
                self.seen["vouched for: the other line has a hole"] += vouch[i] and ahead[1 - i]
            self.seen["vouched for: twins"] += twins
            self.seen["same text, another number"] += all(open_) and heads[0] != heads[1] and text[0] == text[1]
            self.seen["same number, another text"] += all(open_) and heads[0] == heads[1] and text[0] != text[1]
            self.seen["wrong number thrown away"] += sum(dead)
            self.seen["thrown away while in doubt"] += sum(o and p for o, p in zip(old, pend))
            before = self.due
            if take:
                self.out.append(self.due)
                self.due += 1
                self.seen["other line ahead" if any(ahead) else "in step"] += 1
            elif why:
                assert to > self.due
                self.pending_lost, self.jumped, self.due = to - self.due, True, to
                self.jump_at.append((t, to))
                self.seen[why] += 1
            if take or why or (held and not self.held):
                self.waited = 0
            elif alone or held or behind or told:
                self.waited += 1
                self.seen["the clock goes on behind a word in doubt"] += behind
            elif any(ahead) or any(open_):
                self.seen["clock stands still"] += self.waited > 0
            else:
                self.waited = 0
            # what the heartbeats have said: both the same, or one line twice while the other one is not heard
            later = [n is not None and n > before for n in level]
            both = later[0] and level[1] == level[0]
            lone = [i for i in (0, 1) if later[i] and self.alone[i]]
            self.told = (level[0], False) if both else (level[lone[0]], True) if lone else None
            if not all(silent) or (told and why):
                self.told = None
            alone_n = [False if any(live) else self.alone[i] for i in (0, 1)]
            for i in (0, 1):
                if say[i]:
                    alone_n[i] = rep[i] and not self.heard[1 - i] and not live[1 - i]
            self.heard = [live[i] or (self.heard[i] and not say[1 - i]) for i in (0, 1)]
            self.alone, self.held = alone_n, held
            self.trust = [vouch[0] or twins, vouch[1] or twins]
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


@cocotb.test()
async def test_words_in_doubt(dut):
    """Every order of two lines around one word in doubt, by hand: when is it used, and what does a wrong one do?"""
    b = await begin(dut, 5)
    good, bad = (40, True, True), (40, False, True)
    for name, a, c, hold, want in (
            ("line A is wrong, line B silent for longer than the wait: nothing happens", [(0, 1), (3, 9, *bad), (45, 2)], [(0, 1), (45, 2), (46, 3)], 5, [1, 2, 3]),
            ("line A is right, and nothing comes from line B: used when it is decided", [(0, 1), (3, 9, *good)], [(0, 1)], 5, [1, 9]),
            ("the word that is due waits for the verdict if it is in doubt", [(0, 1), (3, 2, *good)], [], 5, [1, 2]),
            ("line B brings it without a doubt in between", [(0, 1), (3, 2, *good), (41, 3)], [(20, 2)], 5, [1, 2, 3]),
            ("both lines have lost 2 and show 3: two witnesses, no wait", [(0, 1), (3, 3, 900, True, True)], [(0, 1), (9, 3, 900, True, True)], 800, [1, 3]),
            ("the same number with another text is no witness", [(0, 1), (3, 3, *bad)], [(0, 1), (9, 3, 40, True, False)], 800, [1, 3]),
            ("the same text under another number is no witness", [(0, 1), (3, 9, 40, False, (3,))], [(0, 1), (9, 3, 200, True, True)], 800, [1, 3]),
            ("line B is ahead for certain and has waited: the word in front of it is right", [(0, 1), (3, 3, 900, True, True)], [(0, 1), (3, 5)], 20, [1, 3, 5]),
            ("and one behind it is not touched", [(0, 1), (3, 9, 300, False, True)], [(0, 1), (3, 5)], 20, [1, 5]),
            # finding 41: line A has brought 3 between two outages, and 9 stands behind it; line B has brought 9 as well.  Only 3 was put off
            ("put off: the smaller of two words in doubt is right after the wait", [(0, 1), (3, 3, 900, True, True, 6), (6, 9, 900, True, True)], [(0, 1), (9, 9, 900, True, True)], 20, [1, 3, 9]),
            ("not put off: both wait for their lines, and one of them is wrong", [(0, 1), (3, 3, 900, False, True)], [(0, 1), (9, 9, 950, True, True)], 20, [1, 9]),
            ("the larger one was put off, the smaller one is right", [(0, 1), (3, 3, 900, True, True)], [(0, 1), (3, 9, 900, True, True, 6)], 20, [1, 3, 9]),
            ("put off, and the other line is silent: nobody vouches for it", [(0, 1), (3, 3, 900, False, True, 6)], [(0, 1)], 20, [1]),
            ("put off, with the same number and another text: the other one may be wrong", [(0, 1), (3, 3, 900, True, True, 6)], [(0, 1), (3, 3, 900, False, False)], 20, [1, 3])):
        await b.reset()
        await b.run([a, c], hold)
        assert b.out == want, f"{name}: {b.out}"
        await b.reset()
        await b.run([c, a], hold)
        assert b.out == want, f"{name}, lines the other way round: {b.out}"
    # the exact cycle, and what must not start the wait again: line A certain of 5 from cycle 3 on, line B in doubt about a larger, the same or a smaller number from cycle 13 on
    for number, jump in ((9, 23), (5, 23), (4, 36)):                       # 23 = 3 + 20, as next to a silent line; 36: 13 + 1 + 20, and two cycles for the verdict
        for turn in (0, 1):
            lines = [[(0, 1), (3, 5)], [(0, 1), (13, number, 900, False, False)]]
            await b.reset()
            await b.run(lines[::-1] if turn else lines, 20)
            assert (b.jump_at[0][0], b.out[:2]) == (jump, [1, 4 if number == 4 else 5]), (number, b.jump_at, b.out)
    # a line whose every word is wrong and too high does not hold up the other one: before 2026-12-29 each new one started the wait again (finding 36)
    for turn in (0, 1):
        lines = [[(0, 1), (3, 5)], [(0, 1)] + [(5 + 12 * i, 900 + 9 * i, 5 + 12 * i + 11, False, True) for i in range(20)]]
        await b.reset()
        await b.run(lines[::-1] if turn else lines, 30)
        assert b.out == [1, 5] and b.jump_at[0][0] < 3 + 30 + 20, b.jump_at
    # line A is ahead for certain and has waited for `hold` cycles, and just then line B shows a word in doubt: that one gets `hold` cycles of its own.  Here it is wrong, which
    # line B says 10 cycles later.  The cycle in which both meet is one of these; the model in run() has the exact one
    for at in range(18, 30):
        a, c = [(0, 1), (3, 5)], [(0, 1), (at, 3, at + 10, False, True)]
        for lines in ([a, c], [c, a]):
            await b.reset()
            await b.run(lines, 20)
            assert b.out == [1, 5], f"word in doubt in cycle {at}: {b.out}"


@cocotb.test()
async def test_heartbeats(dut):
    """Messages that both lines have lost are given up when a heartbeat says so: at once if both agree, after the second one and the wait if one line is dead."""
    b = await begin(dut, 6)
    first = [[(0, 1)], [(0, 1)]]
    for name, beats, hold, want in (
            ("both lines say 5", (((20, 5),), ((50, 5),)), 30, [(53, 5)]),               # 50: the packet; 52: what it says; one register
            ("one line says it once", (((20, 5),), ()), 30, []),
            ("one line says it twice, the other one is dead", (((20, 5), (60, 5)), ()), 30, None),
            ("the lines do not agree", (((20, 5),), ((50, 6),)), 30, []),
            ("the other line was heard in between", (((20, 5), (60, 5)), ((40, None),)), 30, []),
            ("the other line is heard during the wait", (((20, 5), (60, 5)), ((80, None),)), 30, []),
            ("a new number during the wait has to be said twice itself", (((20, 5), (60, 5), (85, 9)), ()), 30, []),
            ("an old number", (((20, 1), (60, 1)), ((30, 1), (70, 1))), 0, [])):
        for turn in (0, 1):
            await b.reset()
            await b.run(first, hold, beats=beats[::-1] if turn else beats, rest=300)
            if want is None:
                assert len(b.jump_at) == 1 and b.jump_at[0][1] == 5 and 92 <= b.jump_at[0][0] <= 98, f"{name}: {b.jump_at}"
            else:
                assert b.jump_at == want, f"{name}: {b.jump_at}"
            assert int(dut.lost.value) == (3 if b.jump_at else 0)
    # a line says 5 twice, and 9 for the first time in any cycle around the end of the wait: 5 may be believed, 9 never
    ends = Counter()
    for at in range(82, 102):
        for turn in (0, 1):
            beats = (((20, 5), (60, 5), (at, 9)), ())
            await b.reset()
            await b.run(first, 30, beats=beats[::-1] if turn else beats, rest=300)
            ends[tuple(n for _, n in b.jump_at)] += 1
    assert set(ends) == {(), (5,)}, ends


@cocotb.test()
async def test_random_doubt(dut):
    """Random lines with words in doubt, right and wrong ones, verdicts that come early, late or together with the arbiter's, and heartbeats; every cycle against the model."""
    b = await begin(dut, 7)
    rng, total = b.rng, 0
    for k in range(400):
        await b.reset()
        nums, x = [], rng.choice((1, 1, 2, (1 << 32) - 40, rng.getrandbits(62)))
        for _ in range(rng.choice((20, 120))):
            nums.append(x)
            x += 1 if rng.random() < 0.95 else rng.choice((2, 3, 200))
        lag, loss, hold = rng.choice((0, 0, 1, 7)), rng.choice((0.02, 0.2, 0.5)), rng.choice((0, 1, 3, 20, 60))
        lines = []
        for i in (0, 1):
            out = []
            for t, n in timetable(rng, nums, lag * i, loss, spread=rng.choice((2, 8))):
                u = rng.random()
                if u < 0.12:                                             # a wrong number: too high or too low
                    out.append((t, max(1, n + rng.choice((-3, -1, 1, 2, 9, 500))), t + rng.choice((0, 1, 2, 5, 30, 90)), False, rng.choice((True, False, (n,), (n,))), t + rng.choice((0, 1, 3, 20, 999))))
                elif u < 0.4:
                    out.append((t, n, t + rng.choice((0, 1, 2, 5, 30, 90)), True, rng.random() < 0.9, t + rng.choice((0, 1, 3, 20, 999))))
                else:
                    out.append((t, n))
            lines.append(out)
        if rng.random() < 0.15:
            lines[rng.randrange(2)] = []
        end = max([q[-1][0] for q in lines if q] or [0])
        beats = [[], []]
        for i in (0, 1):
            t, n = rng.randrange(8, 60), nums[0] + 1
            while t < end + 400:
                n = rng.choice((n, n, n + 1, nums[min(t // 4, len(nums) - 1)], nums[-1] + 1, nums[-1] + 1))
                beats[i].append((t, rng.choice((n, n, None))))
                t += rng.choice((8, 9, 20, 70))
        p, pp = rng.choice((1, 1, 0.5)), rng.choice((0, 0, 0.02, 0.3))
        await b.run(lines, hold, lambda t: rng.random() < p, lambda t: (rng.random() < pp, rng.random() < pp), beats=beats if rng.random() < 0.6 else ((), ()), rest=end + 400)
        total += len(b.out)
    dut._log.info(f"{total} messages; {dict(b.seen)}")
    for x in ("in step", "both ahead", "waited", "waited for a word in doubt", "press", "both lines say it", "one line says it twice", "vouched for: twins", "vouched for: the other line has a hole",
              "same number, another text", "same text, another number", "wrong number thrown away", "thrown away while in doubt", "clock stands still",
              "vouched for: put off, both in doubt", "the clock goes on behind a word in doubt"):
        assert b.seen[x] > 20, (x, b.seen[x])
