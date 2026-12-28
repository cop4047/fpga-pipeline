"""cocotb testbench for mdp_itch_top with two receive lines (AB = 1): line A on s_* and clk_a, line B on sb_* and clk_b, everything else as in test_pipeline.py.

What has to come out is worked out without looking at the arbiter: each line has a receiver of its own (the packet part of model/itch50.py), and the book gets every message that
came on at least one of them, once and in order.  So as long as the wait (cfg_ab_hold) is longer than the lines lie apart, the book, the orders and the counters are those of a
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


class Receiver(I.Model):
    """The packet rules of one line: which messages it hands on, and with which numbers."""
    def __init__(self, cfg):
        super().__init__(cfg)
        self.got = {}

    def _message(self, m):
        pass

    def process_frame(self, f):
        n = len(self.emitted)
        super().process_frame(f)
        new = self.emitted[n:]
        for i, m in enumerate(new):
            self.got[self.expected - len(new) + i] = m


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
        self._mon.append(cocotb.start_soon(self._depth()))

    async def _depth(self):
        d = self.dut
        while True:
            await RisingEdge(d.clk)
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

    async def drain(self, extra=60):
        d, quiet = self.dut, 0
        for _ in range(400000):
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
        used = {**a.got, **b.got} if used is None else used
        m = I.Model(self.cfg)
        due = 1
        gaps = lost = 0
        for n in sorted(used):
            gaps, lost, due = gaps + (n > due), lost + n - due, n + 1
            m.emitted.append(used[n])
            m._message(used[n])
        for k in ("frm_good", "frm_bad", "heartbeats", "eos", "trunc", "far"):
            m.st[k] = a.st[k] + b.st[k]
        m.st["msgs"], m.st["gaps"] = len(used), gaps
        m.st["dups"] = a.st["dups"] + b.st["dups"] + len(a.got) + len(b.got) - len(used)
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
        cuts = []
        for _ in range(2):
            c, i = [], 0
            while i < len(ms):
                n = rng.choice((1, 2, 5, 11))
                c.append(I.build_frame(ms[i:i + n], env.cfg, 1 + i))
                i += n
            cuts.append([(3, f, "lost" if rng.random() < 0.1 else "ok") for f in c])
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
    """Switched on during the day: both lines need a second packet before they believe the number (mdp_itch_frame), then the feed goes on.  And a line that joins later.
    The numbers pass a multiple of 2^16 between two messages of one packet, which only line A brings."""
    seq = 78 * 2**16 - 41
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    ms = [[add(10 + i, I.SIDE_S, 100, 0, 30, cfg), I.pack_delete(10 + i)] for i in range(40)]
    items = ok(frames_of(ms, cfg, seq=seq), gap=10)
    await env.both(items, fates(items, range(25)), (0, 50))
    m = env.check_union()
    assert len(m.emitted) == 78 and int(dut.cnt_far.value) == 2 and int(dut.cnt_ab_lost.value) == seq + 1 and int(dut.cnt_gap.value) == 1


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
            lines = [[(g, f, "lost" if rng.random() < loss else "bad" if rng.random() < loss / 2 else "ok") for g, f in zip(gaps, frames)] for _ in range(2)]
            late = rng.randrange(250)
            await env.both(*lines, (late, 0) if rng.random() < 0.5 else (0, late), idle=0.02, seed=seed)
            m = env.check_union()
            one = [len(r.got) for r in env.rx]
            dut._log.info(f"seed {seed}, signal {signal}: {len(frames)} packets, {loss:.0%} lost per line, {late} cycles apart: line A alone {one[0]} messages, B {one[1]}, together {len(m.emitted)}; "
                          f"{int(dut.cnt_ab_lost.value)} lost on both; {len(env.orders)} orders; most messages waiting {env.peak}")
            assert len(m.emitted) > max(one) and len(env.orders) > 5
