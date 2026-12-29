"""cocotb testbench for mdp_itch_top with two receive lines (AB = 1): line A on s_* and clk_a, line B on sb_* and clk_b, everything else as in test_pipeline.py.

What has to come out is worked out without looking at the arbiter: each line has a receiver of its own (the packet part of model/itch50.py), and the book gets every message that
came on at least one of them, once and in order.  A line whose numbers contradict each other is the only exception, see Receiver.  So as long as the wait (cfg_ab_hold) is longer than the lines lie apart, the book, the orders and the counters are those of a
feed that has lost only what BOTH lines have lost.  Where the wait is too short on purpose, the test writes down by hand what is left.
"""
import json
import os
import random

import cocotb
from cocotb.triggers import RisingEdge, Timer

import itch50 as I
import test_pipeline as P
from test_pipeline import PERIOD_PS, add, frames_of, now_ps

ASYNC = P.ASYNC
RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"results_ab_{'two' if ASYNC else 'one'}_clock.json")
FRAMES = int(os.environ.get("ITCH_FRAMES", "1500"))
SEEDS = [int(x) for x in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]


def save(key, value):
    d = json.load(open(RESULTS)) if os.path.exists(RESULTS) else {}
    d[key] = value
    with open(RESULTS, "w") as f:
        json.dump(d, f, indent=2, sort_keys=True)


class Receiver:
    """One line: which messages came on it intact, and under which numbers (`got`).  Each of them has to reach the book.  A packet that does not start where the line has got to is
    in doubt until the next one comes (mdp_itch_frame, WITNESS = 1).  If that one contradicts it, its messages are in `unsure`: the other line may have vouched for them, but nobody
    promises that they are used.  If that one starts cfg.far or more behind it nothing is decided: the packet is put off (`waiting`), and the packets behind it decide.  One that starts
    in front of the end of those that wait does not decide either: the newest one waits with them, and `front` says that now only one side can be right."""
    def __init__(self, cfg):
        self.cfg, self.got, self.unsure, self.blocks = cfg, {}, {}, 0
        self.next, self.open_end, self.open, self.low = 1, None, {}, False   # number behind everything certain; behind the packet in doubt, its messages, does it repeat some?
        self.prev, self.waiting, self.put_off = None, {}, 0                  # number behind the newest packet that was put off, the messages of all of them; how many there were
        self.front = False                                                   # the packet in doubt stands in front of `prev`
        self.behind, self.behind_prev = 0, 0                                 # messages that came behind these two, but under numbers that are wrong
        self.st = dict(frm_good=0, frm_bad=0, heartbeats=0, eos=0, trunc=0, far=0, gaps=0)

    def decide(self, right):
        (self.got if right else self.unsure).update(self.open)
        self.open = {}

    def decide_waiting(self, right):
        (self.got if right else self.unsure).update(self.waiting)
        self.waiting, self.prev = {}, None

    def inside(self, seq, end, n):
        """Too near behind `end`: the line has brought n messages since."""
        return end is not None and 0 <= seq - end < min(n, self.cfg.far)

    def process_frame(self, f):
        p = I.Model(self.cfg)                                            # opens the packet: what is in it, counted from its own number
        p._message = lambda m: None
        seq = p.expected = I.be(f[52:60]) if len(f) >= I.BLOCKS_OFF else 1
        p.process_frame(f)
        for k in ("frm_good", "frm_bad", "heartbeats", "eos", "trunc"):
            self.st[k] += p.st[k]
        if not p.st["frm_good"]:
            return
        if seq >= 2**63:                                                 # no message will ever have such a number: the packet is not used, and says nothing
            self.st["far"] += 1
            self.behind += len(p.emitted)
            self.behind_prev += len(p.emitted)
            return
        self.blocks += len(p.emitted)
        new = {seq + i: m for i, m in enumerate(p.emitted) if seq + i >= self.next}
        c_in, p_in = self.inside(seq, self.open_end, self.behind), self.inside(seq, self.prev, self.behind_prev)
        in_front = self.prev is not None and (seq < self.prev or p_in)
        again = seq < max(self.next, self.open_end or 0) or c_in         # repeats a part of what the line has shown, or the number is too low
        end, low = max(seq, self.next) + len(new), again or in_front
        goes_on, was_right = seq == self.open_end and not c_in, seq == self.prev and not p_in      # it starts just where the packet in doubt ends, or the newest one that was put off
        near = self.prev is not None and 0 <= seq - self.prev < self.cfg.far and not p_in
        self.st["gaps"] += seq > self.prev and not p_in if self.front else seq > max(self.next, self.open_end or 0) and not c_in      # behind everything that the line has shown
        self.st["far"] += seq - self.next >= self.cfg.far and not goes_on and not near
        if (seq == self.next and self.prev is None) or (goes_on and (new or self.open)) or was_right:
            self.decide(goes_on)
            self.decide_waiting(was_right or not self.front)
            self.got.update(new)
            self.next, self.open_end, self.front = end, None, False
        elif goes_on:                                                    # a heartbeat for the second time
            self.next = self.next if self.front else self.prev or self.next
            self.decide_waiting(not self.front)
            self.front = False
        elif seq > self.next or new or (seq == self.next and self.prev is not None):
            up = self.open_end is not None and seq > self.open_end and not self.low and not c_in
            if up and seq - self.open_end >= self.cfg.far:               # behind a long outage, or a wrong number: no proof
                if self.open:
                    self.put_off += 1
                    self.waiting.update(self.open)
                    self.prev, self.open, self.behind_prev = self.open_end, {}, self.behind
                self.behind_prev += len(new)
            elif up:
                self.next = self.open_end if self.open else self.prev or self.next
                self.decide(True)
                self.decide_waiting(True)
            elif in_front and not self.front:                            # it or those that wait: the next packet says which
                if self.open:
                    self.put_off += 1
                    self.waiting.update(self.open)
                    self.prev, self.open, self.behind_prev = self.open_end, {}, self.behind
                self.front = True
            else:
                self.decide(False)
                if near:
                    self.next = self.prev
                    self.decide_waiting(True)
                elif not (in_front if self.front else again):            # a repeat has been counted already
                    self.behind_prev += len(new)
                self.front = self.front and in_front
            self.open_end, self.open, self.low, self.behind = end, new, low, 0


class Env(P.Env):
    def __init__(self, dut):
        super().__init__(dut)
        self.line_ps, self.phase, self.hold = [6399, 6401], [700, 3100], 400
        self.line_tasks, self.peak = [], [0, 0]

    @staticmethod
    async def line_clock(pin, period, phase):
        pin.value = 0
        await Timer(phase + 1, "ps")
        while True:
            pin.value = 1
            await Timer(period // 2, "ps")
            pin.value = 0
            await Timer(period - period // 2, "ps")

    async def start(self, cfg=None, **kw):
        d = self.dut
        for t in self.line_tasks:
            t.cancel()
        self.pins = [(d.s_tdata, d.s_tkeep, d.s_tvalid, d.s_tlast, d.s_tuser), (d.sb_tdata, d.sb_tkeep, d.sb_tvalid, d.sb_tlast, d.sb_tuser)]
        self.clks = [d.clk_a, d.clk_b]
        for p in self.pins[1]:
            p.value = 0
        d.cfg_ab_hold.value = self.hold
        self.line_tasks = [cocotb.start_soon(self.line_clock(c, t, p)) for c, t, p in zip(self.clks, self.line_ps, self.phase)]
        await super().start(cfg, **kw)
        self.rx = [Receiver(self.cfg), Receiver(self.cfg)]
        self.last_edge = [{}, {}]                                        # per line: packet -> edge that captured its last beat
        self.bad = 0
        self.peak = [0, 0]
        self.used, self.jumps, self.by_heartbeat = [], [], 0             # numbers handed to the book; numbers given up, as (first, next one due)
        self._mon.append(cocotb.start_soon(self._depth()))

    async def _depth(self):
        d, arb, jumped = self.dut, self.dut.g_ab.u_arb, None
        while True:
            await RisingEdge(d.clk)
            if jumped is not None:
                self.jumps.append((jumped, int(arb.exp_q.value)))
                jumped = None
            if int(arb.o_valid.value) and int(arb.o_rd.value):
                self.used.append(int(arb.exp_q.value))
            elif int(arb.jump.value) or int(arb.jump_s.value):
                jumped = int(arb.exp_q.value)
                self.by_heartbeat += int(arb.jump_s.value)
            self.peak = [max(self.peak[0], int(d.ha_count.value)), max(self.peak[1], int(d.g_ab.hb_count.value))]

    async def play(self, line, items, late=0, idle=0.0, seed=0):
        """One line.  items: (idle cycles in front, frame, fate) with fate "ok", "bad" (the MAC finds it damaged) or "lost" (the line is silent for as long).
        Both lines get the same items apart from the fates, so they stay `late` cycles apart."""
        data, keep, valid, last, user = self.pins[line]
        clk, rng, noise = self.clks[line], random.Random(seed), self.noise        # rng: the same draws on both lines
        await RisingEdge(clk)
        for _ in range(late):
            await RisingEdge(clk)
        for k, (gap, f, fate) in enumerate(items):
            for _ in range(gap):
                await RisingEdge(clk)
            beats = [f[i:i + 8] for i in range(0, len(f), 8)]
            for i, b in enumerate(beats):
                while idle and rng.random() < idle:
                    valid.value, user.value = 0, noise.getrandbits(1)
                    await RisingEdge(clk)
                end = i == len(beats) - 1
                data.value = int.from_bytes(b + bytes(8 - len(b)), "little")
                keep.value, last.value, valid.value = (1 << len(b)) - 1, int(end), int(fate != "lost")
                user.value = int(fate == "bad") if end else noise.getrandbits(1)
                await RisingEdge(clk)
            valid.value = 0
            if fate == "ok":
                self.last_edge[line][k] = now_ps()
                self.rx[line].process_frame(f)
            elif fate == "bad":
                self.bad += 1

    async def both(self, a, b, late=(0, 0), idle=0.0, seed=0):
        t = [cocotb.start_soon(self.play(i, x, late[i], idle, seed)) for i, x in enumerate((a, b))]
        for x in t:
            await x
        await self.drain(self.hold + 60)

    async def drain(self, extra=60, limit=400000):
        d, quiet = self.dut, 0
        for _ in range(limit):
            await RisingEdge(d.clk)
            busy = (int(d.ha_count.value) or int(d.g_ab.hb_count.value) or int(d.dbg_msgq_count.value) or int(d.dbg_ordq_count.value) or int(d.dbg_txq_count.value)
                    or int(d.u_book.busy.value) or int(d.m_tvalid.value) or int(d.a_tvalid.value) or int(d.g_ab.b_tvalid.value))
            quiet = 0 if busy else quiet + 1
            if quiet >= extra:
                return
        raise AssertionError("pipeline failed to drain")

    def check_union(self, used=None):
        """used: the messages (number -> message) that the book has to get; default: all that came on at least one line."""
        d, (a, b) = self.dut, self.rx
        for n in a.got.keys() & b.got.keys():
            assert a.got[n] == b.got[n], "the bench has sent two different messages with the same number"
        if used is None:
            used = {**a.got, **b.got}
            free = {n: m for n, m in {**a.unsure, **b.unsure, **a.waiting, **b.waiting}.items() if n not in used}
            used.update({n: free[n] for n in self.used if n in free})
            self.not_used = len(free.keys() - used.keys())
        assert self.used == sorted(used), f"numbers handed over: missing {sorted(used.keys() - set(self.used))[:9]}, too many {sorted(set(self.used) - used.keys())[:9]}"
        m = I.Model(self.cfg)
        due = 1
        gaps = 0
        for n in sorted(used):
            gaps, due = gaps + (n > due), n + 1
            m.emitted.append(used[n])
            m._message(used[n])
        given_up = [n for x, y in self.jumps for n in (x, y - 1)]
        assert not [n for x, y in self.jumps for n in used if x <= n < y], f"given up although it came: {self.jumps}"
        assert given_up == sorted(given_up)
        lost = sum(y - x for x, y in self.jumps)
        ends = [x.next for x in (a, b)] + [x.open_end or 0 for x in (a, b)] * bool(self.by_heartbeat)
        if not (a.open or b.open) and used:
            assert self.used[-1] + 1 == due and lost + len(used) in (due - 1, max(ends) - 1), f"{lost} given up, {len(used)} used, the last one is {due - 1}, the lines are at {ends}"
        if not self.by_heartbeat:
            assert len(self.jumps) == gaps, f"gaps: rtl={self.jumps} model={gaps}"
        gaps = len(self.jumps)
        for k in ("frm_good", "frm_bad", "heartbeats", "eos", "trunc", "far"):
            m.st[k] = a.st[k] + b.st[k]
        m.st["msgs"], m.st["gaps"] = len(used), gaps
        m.st["dups"] = a.blocks + b.blocks - len(used)
        self.model, self.n_bad = m, self.bad
        self.check(allow_ovf=True)
        assert int(d.cnt_ovf.value) == int(d.cnt_ab_cut_a.value) == int(d.cnt_ab_cut_b.value) == 0
        assert int(d.cnt_ab_lost.value) == lost, f"lost: rtl={int(d.cnt_ab_lost.value)} model={lost}"
        assert [int(d.cnt_ab_miss_a.value), int(d.cnt_ab_miss_b.value)] == [a.st["gaps"], b.st["gaps"]]
        assert int(d.cnt_ab_use_a.value) + int(d.cnt_ab_use_b.value) == len(used)
        # the latency statistics are about the same orders; their exact values are the business of test_pipeline.py and of test_latency here
        assert len(self.lats) == len(self.orders) == int(d.lat_cnt.value) and sum(self.lats) == int(d.lat_sum.value)
        return m


ok = lambda frames, gap=3: [(gap, f, "ok") for f in frames]


def one_message_per_number(frames, cfg):
    """gen_traffic's overlapping packets put new messages under old numbers.  On one line nobody sees that, because only the first ones are used; on two lines the feed would
    contradict itself.  Here such a packet repeats what was first sent under the number, as a retransmission does.  Everything else stays as it is, cut-off tails too."""
    out, sent = [], {}
    for f in frames:
        probe = I.Model(cfg)
        probe.process_frame(f)
        if probe.st["frm_good"] and I.be(f[60:62]) != I.EOS_COUNT:
            seq, pos, body = I.be(f[52:60]), I.BLOCKS_OFF, b""
            for i in range(I.be(f[60:62])):
                n = I.be(f[pos:pos + 2])
                if n < I.MIN_BLOCK or pos + 2 + n > len(f):
                    break
                m = sent.setdefault(seq + i, f[pos + 2:pos + 2 + n])
                body += len(m).to_bytes(2, "big") + m
                pos += 2 + n
            g = f[:I.BLOCKS_OFF] + body + f[pos:]
            d = len(g) - len(f)
            g = g[:16] + (I.be(g[16:18]) + d).to_bytes(2, "big") + g[18:38] + (I.be(g[38:40]) + d).to_bytes(2, "big") + g[40:]
            f = g + bytes(max(60 - len(g), 0))
        out.append(f)
    return out


def fates(items, which, fate="lost"):
    return [(g, f, fate if i in which else x) for i, (g, f, x) in enumerate(items)]


def story(cfg, n=12):
    """n packets with one message each; each second one sends an order: an offer below the threshold, then its Delete."""
    ms = []
    for i in range(n // 2):
        ms += [[add(10 + i, I.SIDE_S, 100, i % I.N_SYM, 20, cfg)], [I.pack_delete(10 + i)]]
    return frames_of(ms, cfg)


@cocotb.test()
async def test_first_copy_is_used(dut):
    """Both lines complete, one some cycles behind the other: every message once, all from the line that is in front."""
    env = Env(dut)
    for late, line in (((0, 40), 0), ((40, 0), 1), ((0, 300), 0), ((300, 0), 1), ((0, 0), None)):
        await env.start()
        items = ok(story(env.cfg))
        await env.both(items, items, late)
        m = env.check_union()
        assert len(env.orders) == 6 and len(m.emitted) == 12
        use = [int(dut.cnt_ab_use_a.value), int(dut.cnt_ab_use_b.value)]
        assert line is None or use == [12 * (line == 0), 12 * (line == 1)], use
        assert int(dut.cnt_dup.value) == 12 and int(dut.cnt_gap.value) == int(dut.cnt_ab_lost.value) == 0


@cocotb.test()
async def test_one_line_loses(dut):
    """Finding 11 of docs/AUDIT.md: every single packet, and every pair in a row, lost on one line, while the other one is 100 cycles behind.  Nothing may be missing.
    Then the same without the wait: now the book does miss it, so it is the wait that repairs."""
    env = Env(dut)
    for line in (0, 1):
        for width in (1, 2):
            for k in range(0, 12, 1 if width == 1 else 3):
                await env.start()
                items = ok(story(env.cfg))
                x = [fates(items, range(k, k + width)), items]
                late = (0, 100)
                if line:
                    x, late = x[::-1], late[::-1]
                await env.both(*x, late)
                env.check_union()
                assert len(env.orders) == 6 and int(dut.cnt_msg.value) == 12 and int(dut.cnt_gap.value) == 0
    env.hold = 0
    await env.start()
    items = ok(story(env.cfg))
    await env.both(fates(items, [4]), items, (0, 100))                   # packet 4 is an offer: its order never leaves
    env.check_union({n: m for n, m in env.rx[1].got.items() if n != 5})
    assert len(env.orders) == 5 and int(dut.cnt_gap.value) == int(dut.cnt_ab_lost.value) == 1


@cocotb.test()
async def test_both_lines_lose(dut):
    """The same packet lost on both lines: given up without a wait as soon as the second line shows a later message too, or after the wait if that line is silent."""
    env = Env(dut)
    env.hold = 3000
    for other in ("later message", "silent"):
        await env.start()
        items = ok(story(env.cfg))
        a = fates(items, [4])
        b = fates(items, [4] if other == "later message" else range(12))
        t0 = now_ps()
        await env.both(a, b, (0, 30))
        env.check_union()
        assert int(dut.cnt_gap.value) == int(dut.cnt_ab_lost.value) == 1 and len(env.orders) == 5
        # the order behind the gap comes from packet 6 (offer number 4 of the story)
        wait = (env.order_first_t[2] - env.last_edge[0][6]) / PERIOD_PS
        dut._log.info(f"{other}: the first order behind the gap leaves {wait:.1f} cycles after its message, started at {t0} ps")
        assert wait < 60 if other == "later message" else 2900 < wait < 3010


@cocotb.test()
async def test_damaged_copies(dut):
    """A damaged copy is no copy: the good one of the other line is used, whichever comes first, and the prices of the damaged one reach nobody."""
    env = Env(dut)
    for late in ((0, 25), (25, 0), (0, 0)):
        for line in (0, 1):
            await env.start()
            cfg = env.cfg
            good = ok(frames_of([[add(1, I.SIDE_S, 100, 0, 50, cfg)], [add(2, I.SIDE_S, 100, 0, 40, cfg)], [add(3, I.SIDE_S, 100, 0, 20, cfg)]], cfg))
            wrong = I.build_frame([add(2, I.SIDE_S, 100, 0, 0, cfg)], cfg, 2)   # far below the threshold: would send an order
            x = [[good[0], (3, wrong, "bad"), good[2]], good]
            await env.both(*(x[::-1] if line else x), late)
            env.check_union()
            assert len(env.orders) == 1 and int(dut.cnt_fcs.value) == 1 and int(dut.cnt_msg.value) == 3
            assert P.parse_ouch(env.orders[0])["price"] == P.px(cfg, 20)


@cocotb.test()
async def test_packets_cut_differently(dut):
    """The lines need not cut the feed into the same packets: messages are compared, not packets."""
    env = Env(dut)
    rng = random.Random(5)
    for k in range(12):
        await env.start()
        ms = [m for f in ([[add(100 + i, I.SIDE_S, 100, i % I.N_SYM, 10 + i % 40, env.cfg)], [I.pack_delete(100 + i)]] for i in range(60)) for g in f for m in g]
        cuts, end = [], (3, I.build_frame([], env.cfg, 1 + len(ms)), "ok")    # a heartbeat at the end: it decides about a last packet that came behind a loss
        for _ in range(2):
            c, i = [], 0
            while i < len(ms):
                n = rng.choice((1, 2, 5, 11))
                c.append(I.build_frame(ms[i:i + n], env.cfg, 1 + i))
                i += n
            cuts.append([(3, f, "lost" if rng.random() < 0.1 else "ok") for f in c] + [end])
        env_late = rng.choice(((0, 0), (0, 20), (20, 0)))
        await env.both(*cuts, env_late)
        env.check_union()


@cocotb.test()
async def test_latency(dut):
    """From the edge of the LINE clock that captures the last byte to the edge that launches the order, for eight phases of the line clock and both lines: the crossing included.
    And what the hardware reports, which starts behind the crossing."""
    env = Env(dut)
    seen, hw = [], []
    for line in (0, 1):
        for ph in range(0, 6400, 800):
            env.line_ps, env.phase = [6400, 6400], [ph + 37, ph + 37]
            await env.start()
            f = ok(frames_of([[add(1, I.SIDE_S, 100, 0, 20, env.cfg)]], env.cfg), gap=20)
            both = [f, fates(f, [0])]
            await env.both(*(both[::-1] if line else both))
            env.check_union()
            seen.append((env.order_first_t[0] - PERIOD_PS - env.last_edge[line][0]) / 1000)      # the monitor sees beat 0 one edge after its launch
            hw.append(env.lats[0] / 2**(P.TS_W - 32))
    dut._log.info(f"last byte captured on the line -> order launched: {min(seen):.1f} to {max(seen):.1f} ns; reported by the hardware: {min(hw):.1f} to {max(hw):.1f} ns")
    save("tick_to_trade_ns", dict(min=min(seen), max=max(seen), hardware_min=min(hw), hardware_max=max(hw)))
    if not ASYNC:
        assert all(abs(x - P.TTT * 6.4) < 0.01 for x in hw)               # the arbiter costs no cycle
        # Crossing: the first network edge that can see the pointer comes 0 to 1 cycle later (up to 1 ns more if the bit was still moving, see mdp_sync2), then the second flop, the
        # registered empty flag and the framer's own capture: 3 to 4 cycles
        assert (P.TTT + 3) * 6.4 <= min(seen) and max(seen) <= (P.TTT + 4) * 6.4 + 1.0


@cocotb.test()
async def test_start_in_the_middle(dut):
    """Switched on during the day: the first packet waits for the second one, and then nothing of either is missing (with one line it is, see mdp_itch_frame).  And a line that joins later.
    The numbers pass a multiple of 2^16 between two messages of one packet, which only line A brings."""
    seq = 78 * 2**16 - 41
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    ms = [[add(10 + i, I.SIDE_S, 100, 0, 30, cfg), I.pack_delete(10 + i)] for i in range(40)]
    items = ok(frames_of(ms, cfg, seq=seq), gap=10)
    await env.both(items, fates(items, range(25)), (0, 50))
    m = env.check_union()
    assert len(m.emitted) == 80 and int(dut.cnt_far.value) == 2 and int(dut.cnt_ab_lost.value) == seq - 1 and int(dut.cnt_gap.value) == 1


@cocotb.test()
async def test_other_clock_stands_still(dut):
    """Line B's clock stops after the reset, as with a dead transceiver.  Line A goes on alone; a loss then costs the wait and nothing else."""
    env = Env(dut)
    await env.start()
    env.line_tasks[1].cancel()
    items = ok(story(env.cfg))
    await env.play(0, fates(items, [2, 3]))
    await env.drain(env.hold + 60)
    env.check_union()
    assert len(env.orders) == 5 and int(dut.cnt_ab_lost.value) == 2


@cocotb.test()
async def test_largest_packets(dut):
    """Both lines at full rate with the largest packets, 103 messages each, three cycles between them; one in seven lost, on one line only, the other line up to 180 cycles behind.
    And a wait that is far too long: the queue of the line that waits must not overflow, it gives up in time."""
    env = Env(dut)
    msgs = lambda n: [I.pack_other(ord("S"))] * n
    for late, hold in (((0, 100), 400), ((180, 0), 400), ((0, 0), 400), ((0, 0), 60000)):
        env.hold = hold
        await env.start(I.Cfg(en=0))
        fr = [I.build_frame(msgs(103), env.cfg, 1 + 103 * i) for i in range(60)]
        a, b = ok(fr), ok(fr)
        if hold < 1000:
            a, b = fates(a, range(3, 60, 7)), fates(b, range(6, 60, 7))
            await env.both(a, b, late)
            env.check_union()
            assert int(dut.cnt_ab_lost.value) == 0
        else:
            env.hold = 400                                                # for the drain at the end: nobody waits then
            await env.both(fates(a, [10]), fates(b, range(60)), late)
            env.check_union()
            assert int(dut.cnt_ab_lost.value) == 103
        dut._log.info(f"late {late}, wait {hold}: most messages waiting {env.peak}")
        assert max(env.peak) <= 256


def renumber(f, by):
    return f[:52] + ((I.be(f[52:60]) + by) % 2**64).to_bytes(8, "big") + f[60:]


def pairs(cfg, n=10):
    """n packets with two messages each, an offer below the threshold and its Delete: one order per packet."""
    return frames_of([[add(10 + i, I.SIDE_S, 100, i % I.N_SYM, 20, cfg), I.pack_delete(10 + i)] for i in range(n)], cfg)


@cocotb.test()
async def test_one_wrong_number(dut):
    """Finding 18 of docs/AUDIT.md, and numbers that are too low: one packet of one line, intact, says a wrong number; the other line is perfect.  The book gets what the perfect line brings,
    whether the feed goes on at once or is silent for longer than the wait."""
    env = Env(dut)
    for k in (1, 3, 60, 127, 128, 2**40, -1, -2, -5):
        for line, pause in ((0, 3), (0, 600), (1, 600)):
            await env.start()
            fr = pairs(env.cfg)
            good = [(pause if i == 5 else 3, f, "ok") for i, f in enumerate(fr)]
            bad = [(g, renumber(f, k) if i == 4 else f, x) for i, (g, f, x) in enumerate(good)]
            await env.both(*((good, bad) if line else (bad, good)), (100, 0) if line else (0, 100))
            m = env.check_union({n: x for n, x in env.rx[1 - line].got.items()})
            assert len(m.emitted) == 20 and len(env.orders) == 10 and int(dut.cnt_gap.value) == int(dut.cnt_ab_lost.value) == 0, (k, line, pause)
            wrong = [int(dut.cnt_ab_wrong_a.value), int(dut.cnt_ab_wrong_b.value)]
            assert wrong == [int(line == i and k >= -1) for i in (0, 1)], (k, line, pause, wrong)       # 2 or more too low: only messages that are old anyway


@cocotb.test()
async def test_two_wrong_numbers(dut):
    """Finding 37 of docs/AUDIT.md: two packets of one line in a row, intact, say wrong numbers that have nothing to do with each other; the other line is perfect.  They are no witnesses for each other,
    whichever is larger, whether the feed goes on at once or is silent for longer than the wait."""
    env = Env(dut)
    for one, two in ((1000, 5000), (2**40, 2**41), (5000, 1000), (3, 131), (1, 2**62), (2, 1000), (1, 2**63 + 5)):
        for line, pause in ((0, 3), (0, 600), (1, 600)):
            await env.start()
            fr = pairs(env.cfg)
            good = [(pause if i in (5, 6) else 3, f, "ok") for i, f in enumerate(fr)]
            bad = [(g, renumber(f, {4: one, 5: two}.get(i, 0)), x) for i, (g, f, x) in enumerate(good)]
            await env.both(*((good, bad) if line else (bad, good)), (100, 0) if line else (0, 100))
            m = env.check_union({n: x for n, x in env.rx[1 - line].got.items()})
            assert len(m.emitted) == 20 and len(env.orders) == 10 and int(dut.cnt_gap.value) == int(dut.cnt_ab_lost.value) == 0, (one, two, line, pause)
            wrong = [int(dut.cnt_ab_wrong_a.value), int(dut.cnt_ab_wrong_b.value)]
            assert wrong == [2 * int(line == i) for i in (0, 1)], (one, two, line, pause, wrong)


@cocotb.test()
async def test_messages_in_between(dut):
    """The other line is dead.  A packet that came under a wrong number still says how many messages have been there: a later packet that starts too near behind the one in question contradicts it.
    Which packets have to be used is written down by hand."""
    env = Env(dut)
    B, W = 2**40, 2**63                                                   # far too high; a number that no message has
    hb = lambda n: ("hb", n)
    cases = (("a far number in between", [2] * 5, [0, (1, 1), (2, B), 3, 4], (0, 3, 4), 2),
             ("an impossible number in between", [2] * 5, [0, (1, 1), (2, W), 3, 4], (0, 3, 4), 2),
             ("the same behind a packet that waits", [2] * 5, [0, (1, 1), hb(B), (2, W), 3, 4], (0, 3, 4), 2),
             ("the same before the packet waits", [2] * 5, [0, (1, 1), (2, W), hb(B), 3, 4], (0, 3, 4), 2),
             ("four wrong ones, only the last has messages", [2] * 5, [0, (1, 1), hb(5000), hb(3000), (2, 9000), 3, 4], (0, 3, 4), 2),
             ("a wrong packet that comes twice counts once", [2] * 6, [0, 2, (3, 5000), (3, 5000), 4, 5], (0, 2, 4, 5), 2),
             ("the count starts again behind the next packet", [2] * 6, [0, 2, (3, W), 4, 5], (0, 2, 4, 5), 1),
             # packet 4 proves 2 right at once, not only the packet behind it, whose number is too low and contradicts both.  4 itself goes, 5 as well, and 7 confirms 6
             ("the verdict comes with the first proof", [2] * 8, [0, 2, (3, 5000), 4, (5, -5), 6, 7], (0, 2, 6, 7), 3),
             # packet 3 starts just where 2 ends, so it is certain.  What contradicts it later is itself the wrong one, and the only one that counts
             ("exactly behind a packet that waits", [2] * 7, [0, 2, hb(5000), 3, (4, -1), 5, 6], (0, 2, 3, 5, 6), 1),
             # two packets that do not belong here, then the line goes on where it was: both were wrong, and neither may block what is behind it
             ("two stray packets", [2] * 4, [0, (1, 1000), (2, 9000), 1, 2, 3], (0, 1, 2, 3), 2),
             ("256 messages in between", [2, 2, 64, 64, 64, 64, 2, 2], [0, (1, 200), (2, W), (3, W), (4, W), (5, W), 6, 7], (0, 6, 7), 5))
    for line in (0, 1):
        for what, sizes, come, used, wrong in cases:
            await env.start()
            first = [1 + sum(sizes[:i]) for i in range(len(sizes))]
            fr = [I.build_frame([I.pack_other(ord("S"))] * n, env.cfg, first[i]) for i, n in enumerate(sizes)]
            items = []
            for x in come:
                i, by = x if isinstance(x, tuple) else (x, 0)
                items.append((30, I.build_frame([], env.cfg, by) if i == "hb" else renumber(fr[i], by), "ok"))
            await env.play(line, items)
            await env.drain(env.hold + 60, 20000)                         # a packet that nobody decides about blocks the line
            assert env.used == [first[i] + j for i in used for j in range(sizes[i])], (line, what, env.used)
            env.check_union(dict(env.rx[line].got))
            assert int((dut.cnt_ab_wrong_b if line else dut.cnt_ab_wrong_a).value) == wrong, (line, what)


@cocotb.test()
async def test_in_front_of_those_that_wait(dut):
    """Findings 40, 42, 43 and 44 of docs/AUDIT.md.  The other line is dead.  Packets wait behind long outages, and then comes one that starts in front of them: a number that is too low, a copy, a late
    packet, or the right one if those that wait are stray.  Nobody is thrown away before the next packet has said which side is right.  Written down by hand."""
    env = Env(dut)
    hb = lambda n: ("hb", n)
    far = [130, 2, 130, 2, 2, 2, 2]                                       # first messages: 1, 131, 133, 263, 265, 267, 269.  Packets 0 and 2 are lost outages
    late = [130, 2, 2, 130, 2, 2, 2]                                      # 1, 131, 133, 135, 265, 267, 269
    three = [130, 2, 130, 2, 2, 130, 2, 2]                                # 1, 131, 133, 263, 265, 267, 397, 399
    cases = (("40: one number that is too low", far, [1, 3, (4, -256), 5, 6], (1, 3, 5, 6), 1),
             ("two of them in a row", far + [2], [1, 3, (4, -256), (5, -200), 6, 7], (1, 3, 6, 7), 2),
             ("and then a third outage", three, [1, 3, (4, -256), 6, 7], (1, 3, 6, 7), 1),
             ("a heartbeat that is too low", far, [1, 3, hb(9), 4, 5], (1, 3, 4, 5), 0),
             ("42: a second copy", far, [1, 3, 1, 4, 5], (1, 3, 4, 5), 1),
             ("a second copy of both", far, [1, 3, 1, 3, 4, 5], (1, 3, 4, 5), 1),       # packet 4 fits behind the copy of 3 and behind 3 itself: both are right
             ("43: the place where the line stood before its outages", far, [1, 3, (4, -264), 5, 6], (1, 3, 5, 6), 1),
             ("44: a packet that is late by an outage", late, [1, 4, 2, 5, 6], (1, 4, 5, 6), 1),
             # the other side is right: two stray packets, and the line goes on where it was.  The packet behind them needs one more behind it
             ("two stray packets", [2] * 5, [0, (1, 1000), (2, 9000), 1, 2, 3], (0, 1, 2, 3), 2),
             ("two stray packets, two heartbeats", [2] * 4, [0, (1, 1000), (2, 9000), hb(3), hb(3), 1, 2], (0, 1, 2), 2),
             # the price: if the line has lost something just there as well, the packet between the stray ones and the loss goes with them.  Two wrong numbers and a loss next to each other
             ("two stray packets, then a loss", [2] * 6, [0, (1, 1000), (2, 9000), 2, 4, 5], (0, 4, 5), 3),
             # a heartbeat at the place where the line stood says it as well as a packet: then packet 1 is certain, and the loss behind it costs nothing
             ("two stray packets, a heartbeat, then a loss", [2] * 5, [0, (1, 1000), (2, 9000), hb(3), 1, 3, 4], (0, 1, 3, 4), 2),
             # 43 again, with stray packets in front: the third wrong number says exactly that place, and two heartbeats show that all three are wrong
             ("three stray packets, the last one at the place where the line stood", [2] * 5, [0, (1, 1000), (2, 9000), (3, -4), hb(9), hb(9), 4], (0, 4), 3))
    for line in (0, 1):
        for what, sizes, come, used, wrong in cases:
            await env.start()
            first = [1 + sum(sizes[:i]) for i in range(len(sizes))]
            items = []
            for x in come:
                i, by = x if isinstance(x, tuple) else (x, 0)
                items.append((30, I.build_frame([], env.cfg, by) if i == "hb" else renumber(I.build_frame([I.pack_other(ord("S"))] * sizes[i], env.cfg, first[i]), by), "ok"))
            await env.play(line, items)
            await env.drain(env.hold + 60, 20000)
            assert env.used == [first[i] + j for i in used for j in range(sizes[i])], (line, what, env.used)
            env.check_union(dict(env.rx[line].got))
            assert int((dut.cnt_ab_wrong_b if line else dut.cnt_ab_wrong_a).value) == wrong, (line, what)


@cocotb.test()
async def test_a_packet_that_waits_hides_nothing(dut):
    """Finding 41 of docs/AUDIT.md: a long outage on both lines, one packet from the middle of it on one of them, and behind it an order that both lines have brought.  Nothing comes after that.
    The arbiter sees only the packet from the middle, which nothing confirms; it may not wait for longer than cfg_ab_hold."""
    env = Env(dut)
    size = 4
    for line in (0, 1):
        for reach in (1, 3):                                             # packets from the middle, each between two outages
            await env.start()
            n = 40 * (reach + 1)
            fr = [I.build_frame([I.pack_other(ord("S"))] * size, env.cfg, 1 + size * i) for i in range(n)]
            fr.append(I.build_frame([add(77, I.SIDE_S, 100, 0, 20, env.cfg)], env.cfg, 1 + size * n))
            middle = [40 * (k + 1) for k in range(reach)]
            more, less = ([(9, fr[i], "ok") for i in which] for which in ([0, *middle, n], [0, n]))
            await env.both(*((less, more) if line else (more, less)), (0, 60) if line else (60, 0))
            for _ in range((reach + 1) * (env.hold + 20)):               # no packet comes: before the change the order was still missing here
                await RisingEdge(dut.clk)
            assert len(env.orders) == 1 and int(dut.cnt_ab_wrong_a.value) == int(dut.cnt_ab_wrong_b.value) == 0, (line, reach, len(env.orders))
            assert [x for x in env.used if x > size] == [1 + size * i + j for i in middle for j in range(size)] + [1 + size * n], (line, reach, env.used)


@cocotb.test()
async def test_packets_between_long_outages(dut):
    """One line is dead, the other one loses 128 messages and more again and again, with one packet in between.  A packet behind an outage proves nothing about the one in front of it, but none
    may be thrown away: they wait until two packets follow each other.  Seven can wait.  Or until a heartbeat says the same number twice.  And a wrong number behind such a packet does it no harm."""
    env = Env(dut)
    size = 4
    for line in (0, 1):
        for out in (31, 32, 60):                                         # packets that are lost: 124, 128 and 240 messages
            for alone, end in ((1, "packet"), (2, "packet"), (6, "packet"), (1, "heartbeats"), (3, "heartbeats"), (1, "wrong"), (3, "wrong")):
                await env.start()
                frames = [I.build_frame([I.pack_other(ord("S"))] * size, env.cfg, 1 + size * i) for i in range((out + 1) * (alone + 1) + 3)]
                come = [0] + [(out + 1) * (k + 1) for k in range(alone)]
                n = come[-1] + 1                                         # the packet behind the last one between two outages
                items = [(30, frames[i], "ok") for i in come]
                if end == "packet":                                      # one more outage, and then the line is well again
                    n += out
                    items += [(30, frames[i], "ok") for i in (n, n + 1)]
                    n += 2
                elif end == "heartbeats":
                    n += out
                    items += [(30, I.build_frame([], env.cfg, 1 + size * n), "ok")] * 2
                else:                                                    # a number that is far too high, and then the line goes on as if nothing had been
                    items += [(30, renumber(frames[n], 10_000), "ok"), (30, frames[n + 1], "ok"), (30, frames[n + 2], "ok")]
                await env.play(line, items)
                await env.drain(env.hold + 60)
                rx = env.rx[line]
                assert not rx.open and not rx.waiting and not (rx.unsure and end != "wrong"), (line, out, alone, end)
                assert rx.put_off == (alone if out > 31 else end == "wrong"), (line, out, alone, end, rx.put_off)       # 124 messages are near enough for a proof
                want = {1 + size * i + j for i in come for j in range(size)}
                assert want <= set(rx.got) and want <= set(env.used), (line, out, alone, end, sorted(want - set(env.used))[:5])
                env.check_union(dict(rx.got))
                wrong = int((dut.cnt_ab_wrong_b if line else dut.cnt_ab_wrong_a).value)
                assert wrong == (end == "wrong"), (line, out, alone, end, wrong)


@cocotb.test()
async def test_wrong_number_in_a_bad_moment(dut):
    """Two holes of the first draft of the second witness, found with tests/lines (liar) and by a review.  The other line is perfect in both.
    1. The line has lost a packet, so the next one is in doubt; then comes one with a number one too low, which lies inside the one in doubt.  Any later packet seemed to confirm it.
    2. The very first packet says 2^64 - 1.  The number behind its last message was a small one again, so the next packet seemed to go on from there; and then a pause longer than the wait."""
    env = Env(dut)
    for line in (0, 1):
        for what in ("inside the one in doubt", "just below 2^64"):
            await env.start()
            fr = pairs(env.cfg)
            low = what != "just below 2^64"
            good = [(600 if i == 5 and not low else 3, f, "ok") for i, f in enumerate(fr)]
            bad = [(g, renumber(f, -1 if low else -2) if i == (4 if low else 0) else f, "lost" if low and i == 2 else x) for i, (g, f, x) in enumerate(good)]
            await env.both(*((good, bad) if line else (bad, good)), (100, 0) if line else (0, 100))
            m = env.check_union({n: x for n, x in env.rx[1 - line].got.items()})
            assert len(m.emitted) == 20 and len(env.orders) == 10 and int(dut.cnt_ab_lost.value) == 0, (line, what)
            wrong = [int(dut.cnt_ab_wrong_a.value), int(dut.cnt_ab_wrong_b.value)]
            assert wrong[line] >= 1 and wrong[1 - line] == 0, (line, what, wrong)


@cocotb.test()
async def test_long_outage(dut):
    """Finding 16: a line is out for 128 messages and more, and the other one loses the first packet that it brings again.  Nothing may be missing."""
    env = Env(dut)
    for size, out in ((10, 13), (40, 4), (1, 128)):
        for line in (0, 1):
            await env.start()
            ms = [I.pack_other(ord("S"))] * size
            frames = [I.build_frame(ms, env.cfg, 1 + size * i) for i in range(3 + out + 1 + 4)]
            one, two = fates(ok(frames, 30), range(3, 3 + out)), fates(ok(frames, 30), [3 + out])
            await env.both(*((two, one) if line else (one, two)), (0, 100))
            m = env.check_union()
            assert len(m.emitted) == size * len(frames) and int(dut.cnt_ab_lost.value) == 0 and int(dut.cnt_far.value) == 1


@cocotb.test()
async def test_heartbeat_reports_a_loss(dut):
    """Finding 17: what both lines have lost is counted with the next heartbeat, not only with the next message.  If one line is dead the other one has to say it twice, and twice is
    enough, also if the dead line has brought packets before (alive: how many)."""
    env = Env(dut)
    for dead, alive in ((None, 0), (0, 0), (1, 0), (0, 2), (1, 2)):
        await env.start()
        fr = pairs(env.cfg, 4)
        beat = I.build_frame([], env.cfg, 9)
        items = fates(ok(fr), [3])
        lines = [items + [(500, beat, "ok")], items + [(500, beat, "ok")]]
        if dead is not None:
            lines[dead] = fates(lines[dead], range(alive, 5))
        await env.both(*lines, (0, 50))
        counted = (int(dut.cnt_gap.value), int(dut.cnt_ab_lost.value))
        assert counted == ((1, 2) if dead is None else (0, 0)), (dead, alive, counted)
        if dead is not None:
            await env.play(1 - dead, [(500, beat, "ok")])
            await env.drain(env.hold + 60)
        assert (int(dut.cnt_gap.value), int(dut.cnt_ab_lost.value)) == (1, 2) and len(env.orders) == 3, (dead, alive)
        env.check_union()


@cocotb.test()
async def test_last_packet_behind_a_loss_waits(dut):
    """The price of the second witness, written down: a packet that comes behind a loss, on one line only, is not used before something comes behind it.  A heartbeat is enough."""
    env = Env(dut)
    await env.start()
    fr = pairs(env.cfg, 5)
    await env.play(0, fates(ok(fr), [3]))
    for _ in range(5 * env.hold):
        await RisingEdge(dut.clk)
    assert len(env.orders) == 3 and int(dut.ha_count.value) == 2 and int(dut.cnt_ab_lost.value) == 0
    await env.play(0, [(3, I.build_frame([], env.cfg, 11), "ok")])
    await env.drain(env.hold + 60)
    env.check_union()
    assert len(env.orders) == 4 and int(dut.cnt_ab_lost.value) == 2


@cocotb.test()
async def test_two_lines_vouch_for_each_other(dut):
    """Both lines have lost the same packet, and the next one is the last one for now: neither line can confirm it, but they show the same.  It is used without a wait, although
    each line has given the message a time stamp of its own."""
    env = Env(dut)
    for late in ((0, 50), (50, 0)):
        await env.start()
        items = fates(ok(pairs(env.cfg, 4)), [2])
        for t in [cocotb.start_soon(env.play(i, items, late[i])) for i in (0, 1)]:
            await t
        for _ in range(env.hold // 2):
            await RisingEdge(dut.clk)
        assert len(env.orders) == 3 and int(dut.cnt_ab_lost.value) == 2, late
        await env.drain()
        a, b = env.rx
        assert a.open == b.open and sorted(a.open) == [7, 8]
        env.check_union({**a.got, **a.open})


@cocotb.test()
async def test_the_line_goes_on_without_the_stray_packet(dut):
    """One line is dead.  On the other one comes a packet with a number that is too high, and behind it the same packet with the right one: the line goes on where it was, so the first
    one was wrong.  Its messages are thrown away, and everything behind it is used."""
    env = Env(dut)
    for line in (0, 1):
        await env.start()
        fr = pairs(env.cfg, 6)
        await env.play(line, ok(fr[:2] + [renumber(fr[2], 2)] + fr[2:]))
        for _ in range(2 * env.hold):
            await RisingEdge(dut.clk)
        assert len(env.orders) == 6 and int(dut.cnt_ab_lost.value) == 0, line
        assert [int(dut.cnt_ab_wrong_a.value), int(dut.cnt_ab_wrong_b.value)] == [int(line == i) for i in (0, 1)]
        await env.drain()
        env.check_union()


@cocotb.test()
async def test_random_two_lines(dut):
    """Random traffic with everything test_pipeline.py has in it, on two lines that lose and damage packets each on its own, up to 250 cycles apart, with clocks that drift."""
    env = Env(dut)
    for seed in SEEDS:
        for signal in (0, 1):
            rng = random.Random(1000 * seed + signal)
            cfg = I.Cfg(sig_en=1, sig_edge=9, buy_px=1_500_000 + 40 * 100, max_exp=30_000) if signal else I.Cfg()
            env.line_ps = [rng.choice((6399, 6400, 6401)) for _ in range(2)]
            env.phase = [rng.randrange(6400) for _ in range(2)]
            await env.start(cfg)
            frames = one_message_per_number((I.gen_quotes if signal else I.gen_traffic)(rng, cfg, FRAMES // 3), cfg)
            loss = rng.choice((0.01, 0.05, 0.2))
            gaps = [3 + rng.choice((0, 0, 0, 2, 30)) for _ in frames]
            last = max(I.be(f[52:60]) + I.be(f[60:62]) for f in frames if len(f) >= I.BLOCKS_OFF and I.be(f[60:62]) != I.EOS_COUNT)
            lines = [[(g, f, "lost" if rng.random() < loss else "bad" if rng.random() < loss / 2 else "ok") for g, f in zip(gaps, frames)] + [(40, I.build_frame([], cfg, last), "ok")] for _ in range(2)]
            late = rng.randrange(250)
            await env.both(*lines, (late, 0) if rng.random() < 0.5 else (0, late), idle=0.02, seed=seed)
            m = env.check_union()
            one = [len(r.got) for r in env.rx]
            dut._log.info(f"seed {seed}, signal {signal}: {len(frames)} packets, {loss:.0%} lost per line, {late} cycles apart: line A alone {one[0]} messages, B {one[1]}, together {len(m.emitted)}; "
                          f"{int(dut.cnt_ab_lost.value)} lost on both, {env.not_used} came intact but their line contradicted them; {len(env.orders)} orders; most messages waiting {env.peak}")
            assert len(m.emitted) > max(one) and len(env.orders) > 5
