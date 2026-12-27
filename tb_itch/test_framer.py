"""cocotb testbench for mdp_itch_frame.

The Python model (model/itch50.py) consumes the same frames as the RTL.  For every
frame stream the testbench checks, in order:
  * each message handed over on m_* (length, and the first min(len, 40) bytes)
  * the packet counters: good/bad frames, heartbeats, end-of-session, gaps,
    duplicate messages, truncations, and the number of messages
  * the hardware timestamp that accompanies each message: it must equal the clock value in the
    cycle in which the beat holding the message's last byte was presented (the testbench drives
    `ts_now` with a free-running cycle count, so the expected value is known exactly)
  * the verdict: exactly one of m_commit and m_abort per frame, one cycle after its last beat, m_abort
    for the frames sent with s_tuser.  Messages count only from m_commit on.  The model never gets to see a
    damaged frame, so anything the RTL lets one of them change is a difference
  * fixed latency: every message, in every test, is on m_* in the cycle right after the one in which
    the beat holding its last byte was presented
Frames are driven with random idle cycles between beats and between frames, and
back to back, with partial tkeep on the last beat.  s_tuser carries random values except on a last beat.
"""
import itertools
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "model"))
import itch50 as I  # noqa: E402

PERIOD_PS = 6400
TS_W = 40
TS_MASK = (1 << TS_W) - 1


def now_ps():
    return int(round(cocotb.utils.get_sim_time("ps")))
MAXB = 40
FIXED_LATENCY = 1                        # cycles from the last byte's beat to m_valid, for every message


class Env:
    def __init__(self, dut):
        self.dut = dut
        self.cfg = I.Cfg()
        self.msgs = []                       # (len, bytes) as seen on m_*
        self.open = []                       # messages of the frame that has not been judged yet
        self.verdicts, self.want_verdicts = [], []       # (cycle, intact?) per frame, as seen and as sent
        self.noise = random.Random(99)       # for s_tuser where nobody may look at it
        self.ev = dict.fromkeys(("good", "bad", "hb", "eos", "gap", "far", "trunc", "msg", "dup"), 0)
        self._clk = False
        self._mon = None
        self._ts_task = None
        self.t0 = 0
        self.tss = []                        # m_ts as seen on m_*
        self.seen = []                       # cycle (same count as ts_now) in which each message was on m_*
        self.beat_ts = []                    # per frame: ts_now value in the cycle each beat was presented

    async def _ts_counter(self):
        """ts_now = number of cycles since t0, a pure function of simulation time."""
        d = self.dut
        while True:
            await RisingEdge(d.clk)
            d.ts_now.value = ((now_ps() - self.t0) // PERIOD_PS) & TS_MASK

    async def start(self, cfg=None):
        d = self.dut
        if cfg is not None:
            self.cfg = cfg
        self.msgs.clear()
        self.tss.clear()
        self.seen.clear()
        self.beat_ts.clear()
        self.open.clear()
        self.verdicts.clear()
        self.want_verdicts.clear()
        for k in self.ev:
            self.ev[k] = 0
        if self._mon is not None:
            self._mon.cancel()
        if not self._clk:
            cocotb.start_soon(Clock(d.clk, PERIOD_PS, unit="ps").start())
            self._clk = True
        d.rst.value = 1
        d.s_tdata.value = 0
        d.s_tkeep.value = 0
        d.s_tvalid.value = 0
        d.s_tlast.value = 0
        d.s_tuser.value = 0
        d.cfg_dport.value = self.cfg.md_dport
        d.cfg_session.value = int.from_bytes(self.cfg.session, "big")
        for _ in range(4):
            await RisingEdge(d.clk)
        d.rst.value = 0
        await RisingEdge(d.clk)
        if self._ts_task is not None:
            self._ts_task.cancel()
        self.t0 = now_ps()
        d.ts_now.value = 0
        self._ts_task = cocotb.start_soon(self._ts_counter())
        self._mon = cocotb.start_soon(self._monitor())

    async def _monitor(self):
        d = self.dut
        while True:
            await RisingEdge(d.clk)
            # sampled at the edge that ENDS the cycle in which the outputs were high
            now = ((now_ps() - self.t0) // PERIOD_PS - 1) & TS_MASK
            if int(d.m_valid.value):
                ln = int(d.m_len.value)
                data = int(d.m_data.value).to_bytes(40, "big")
                self.open.append(((ln, data[:min(ln, MAXB)]), int(d.m_ts.value), now))
            commit, abort = int(d.m_commit.value), int(d.m_abort.value)
            if commit or abort:
                assert commit != abort, "a frame cannot be good and damaged"
                for m, ts, seen in self.open if commit else ():
                    self.msgs.append(m)
                    self.tss.append(ts)
                    self.seen.append(seen)
                self.open.clear()
                self.verdicts.append((now, bool(commit)))
            for k in self.ev:                                       # pulses count 1, the message counts what they say
                self.ev[k] += int(getattr(d, "ev_" + k).value)

    async def send_frame(self, f, rng, gap_choices=(0, 0, 0, 1, 3), idle_in_frame=0.0, bad=False):
        """bad: the MAC flags the frame.  The model must not be told about it."""
        d = self.dut
        beats = [f[i:i + 8] for i in range(0, len(f), 8)]
        bts = []
        for i, b in enumerate(beats):
            while idle_in_frame and rng.random() < idle_in_frame:
                d.s_tvalid.value = 0
                d.s_tuser.value = self.noise.getrandbits(1)
                await RisingEdge(d.clk)
            n = len(b)
            bts.append(((now_ps() - self.t0) // PERIOD_PS) & TS_MASK)
            d.s_tdata.value = int.from_bytes(b + bytes(8 - n), "little")
            d.s_tkeep.value = (1 << n) - 1
            d.s_tvalid.value = 1
            d.s_tlast.value = int(i == len(beats) - 1)
            d.s_tuser.value = int(bad) if i == len(beats) - 1 else self.noise.getrandbits(1)
            await RisingEdge(d.clk)
        if not bad:
            self.beat_ts.append(bts)
        self.want_verdicts.append((bts[-1] + 1, not bad))
        d.s_tvalid.value = 0
        d.s_tlast.value = self.noise.getrandbits(1)
        d.s_tuser.value = self.noise.getrandbits(1)
        for _ in range(rng.choice(gap_choices)):
            await RisingEdge(d.clk)

    async def drain(self, n=60):
        for _ in range(n):
            await RisingEdge(self.dut.clk)

    def check(self, model, frame_msg_counts=None):
        m = model
        exp = [(len(x), x[:MAXB]) for x in m.emitted]
        for i, (a, b) in enumerate(zip(self.msgs, exp)):
            if a != b:
                where = ""
                if frame_msg_counts:
                    acc = 0
                    for fi, c in enumerate(frame_msg_counts):
                        acc += c
                        if i < acc:
                            where = f" (frame #{fi})"
                            break
                raise AssertionError(f"message #{i}{where}:\n rtl  len={a[0]} {a[1].hex()}\n"
                                     f" model len={b[0]} {b[1].hex()}")
        assert len(self.msgs) == len(exp), f"message count: rtl={len(self.msgs)} model={len(exp)}"
        st = m.st
        want = dict(good=st["frm_good"], bad=st["frm_bad"], hb=st["heartbeats"], eos=st["eos"],
                    gap=st["gaps"], far=st["far"], trunc=st["trunc"], msg=st["msgs"], dup=st["dups"])
        assert self.ev == want, f"counters rtl={self.ev} model={want}"
        assert len(self.msgs) == st["msgs"] and not self.open
        if self.want_verdicts:                                      # (two tests drive the beats themselves)
            assert self.verdicts == self.want_verdicts, "verdicts differ in time, order or number"
        # hardware timestamps: the cycle in which the beat with the message's last byte was presented
        assert len(self.beat_ts) == m.nframes, "testbench sent a different number of frames than the model saw"
        assert len(self.tss) == len(m.emit_pos)
        for i, ((fno, off), got) in enumerate(zip(m.emit_pos, self.tss)):
            exp = self.beat_ts[fno][off // 8]
            assert got == exp, (f"message #{i} (frame {fno}, last byte at offset {off}, beat {off // 8}): "
                                f"timestamp {got}, expected {exp}")
            lat = (self.seen[i] - exp) & TS_MASK
            assert lat == FIXED_LATENCY, (f"message #{i} (frame {fno}, last byte in lane {off % 8} of beat {off // 8}): "
                                          f"presented {lat} cycles after its last byte, expected {FIXED_LATENCY}")


def pad(f):
    return f


# ===================================================================== tests
@cocotb.test()
async def test_single_messages(dut):
    """One message of each known type, at the natural lane (block 0 at beat 7, lane 6)."""
    env = Env(dut)
    await env.start()
    cfg, b = env.cfg, env.cfg.base_px
    rng = random.Random(0)
    model = I.Model(cfg)
    seq = 1
    for m in (I.pack_add(5, I.SIDE_S, 100, b"AAPL    ", b + 1000),
              I.pack_add(6, I.SIDE_B, 7, b"MSFT    ", b + 300, mpid=True),
              I.pack_exec(5, 10), I.pack_exec(5, 3, with_price=True, px=b),
              I.pack_cancel(6, 2), I.pack_delete(5),
              I.pack_replace(6, 9, 50, b + 500), I.pack_other(ord("P"))):
        f = I.build_frame([m], cfg, seq)
        seq += 1
        model.process_frame(f)
        await env.send_frame(f, rng, gap_choices=(8,))
    await env.drain()
    env.check(model)
    assert len(env.msgs) == 8


@cocotb.test()
async def test_multi_message_frames(dut):
    """Several messages per frame so every start-lane / straddle case occurs."""
    env = Env(dut)
    await env.start()
    cfg, b = env.cfg, env.cfg.base_px
    rng = random.Random(1)
    model = I.Model(cfg)
    ref = 100
    seq = 1
    counts = []
    for n in range(200):
        msgs = []
        for _ in range(rng.randint(1, 8)):
            kind = rng.randrange(4)
            ref += 1
            if kind == 0:
                msgs.append(I.pack_add(ref, I.SIDE_S, 5, b"AAPL    ", b + 500))
            elif kind == 1:
                msgs.append(I.pack_delete(ref - 1))
            elif kind == 2:
                msgs.append(I.pack_other(rng.choice(list(I.IGNORED_LEN))))
            else:
                msgs.append(I.pack_replace(ref - 2, ref, 9, b + 800))
        f = I.build_frame(msgs, cfg, seq)
        seq += len(msgs)
        before = len(model.emitted)
        model.process_frame(f)
        counts.append(len(model.emitted) - before)
        await env.send_frame(f, rng, idle_in_frame=0.1)
    await env.drain()
    env.check(model, counts)


@cocotb.test()
async def test_random(dut):
    """Constrained-random traffic from the model's generator, several seeds."""
    env = Env(dut)
    seeds = [int(s) for s in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]
    nframes = int(os.environ.get("ITCH_FRAMES", "1500"))
    for seed in seeds:
        rng = random.Random(seed)
        cfg = I.Cfg()
        await env.start(cfg)
        frames = I.gen_traffic(random.Random(seed), cfg, nframes)
        model = I.Model(cfg)
        counts = []
        for f in frames:
            before = len(model.emitted)
            model.process_frame(f)
            counts.append(len(model.emitted) - before)
        for f in frames:
            await env.send_frame(f, rng, idle_in_frame=float(os.environ.get('ITCH_IDLE', '0.03')),
                                 gap_choices=((0,) if os.environ.get('ITCH_IDLE') == '0' else (0, 0, 0, 1, 3)))
        await env.drain()
        env.check(model, counts)
        dut._log.info(f"seed {seed}: {len(frames)} frames, {len(env.msgs)} messages, {env.ev}")


@cocotb.test()
async def test_damaged_frames(dut):
    """Random traffic with 0 to 2 damaged frames in front of every good one, most of them without an idle cycle between.  Everything has
    to come out as if they had never been there, the sequence numbers included."""
    env = Env(dut)
    for seed in (1, 2):
        rng, cfg = random.Random(seed), I.Cfg()
        await env.start(cfg)
        frames = I.gen_traffic(random.Random(100 + seed), cfg, int(os.environ.get("ITCH_FRAMES", "1500")) // 2)
        model, n_bad, longest = I.Model(cfg), 0, 0
        top = max(range(len(frames)), key=lambda i: len(frames[i]))
        for i, f in enumerate(frames):
            for k in range(rng.choice((0, 1, 1, 2)) + (i == top)):
                b = f if i == top and k == 0 else I.damaged(rng, frames, i)            # the longest one for certain: a short run may not have a long one by chance
                await env.send_frame(b, rng, bad=True, gap_choices=(0, 0, 0, 1), idle_in_frame=0.02)
                n_bad, longest = n_bad + 1, max(longest, len(b))
            model.process_frame(f)
            await env.send_frame(f, rng, gap_choices=(0, 0, 0, 1), idle_in_frame=0.02)
        await env.drain()
        env.check(model)
        dut._log.info(f"seed {seed}: {n_bad} damaged frames (longest {longest} bytes) among {len(frames)} good ones, {len(env.msgs)} messages")
        assert n_bad > 0.8 * len(frames) and longest > 700


@cocotb.test()
async def test_short_frame_sequences(dut):
    """Every sequence of three short frames without an idle cycle, each good or damaged.  Such a frame is over while its sequence number is
    still being compared, and the next one is right behind it: a runt of one beat, 61 bytes, heartbeat and end of session (62 bytes, over in
    beat 7), a cut-off packet, one and two shortest messages (over in beats 9 and 11).  Numbers in order, ahead and behind."""
    env = Env(dut)
    cfg = env.cfg
    rng = random.Random(5)
    msg = I.pack_other(ord("S"))
    make = [lambda s: I.build_frame([], cfg, s)[:8], lambda s: I.build_frame([], cfg, s)[:61], lambda s: I.build_frame([], cfg, s),
            lambda s: I.build_frame([], cfg, s, count=I.EOS_COUNT), lambda s: I.build_frame([msg], cfg, s)[:70],
            lambda s: I.build_frame([msg], cfg, s), lambda s: I.build_frame([msg, msg], cfg, s)]
    kinds = list(itertools.product(range(len(make)), (False, True)))
    seqs = list(itertools.product(kinds, repeat=3))
    rng.shuffle(seqs)
    for part in range(0, len(seqs), 343):                           # a new start now and then: the first frame may be a damaged one
        await env.start(cfg)
        model = I.Model(cfg)
        for three in seqs[part:part + 343]:
            for k, bad in three:
                f = make[k](max(1, model.expected + rng.choice((0, 0, 0, 2, -1, -2))))
                if not bad:
                    model.process_frame(f)
                await env.send_frame(f, rng, gap_choices=(0,), bad=bad)
        await env.drain()
        env.check(model)
        st = model.st
        assert min(st["gaps"], st["dups"], st["heartbeats"], st["eos"], st["trunc"], st["frm_bad"]) > 10, st


@cocotb.test()
async def test_sequence_edges(dut):
    """Numbers that are too high (finding 8 of docs/AUDIT.md): at both edges of the window, and in every one of the 64 bits.  Then a second packet that agrees with the
    first one, just agrees, or just does not, with an old packet or a heartbeat in between, and at last one with the right number, which has to count."""
    env = Env(dut)
    cfg, rng, far = env.cfg, random.Random(11), env.cfg.far
    msg = I.pack_other(ord("S"))
    data = lambda s, n=1: I.build_frame([msg] * n, cfg, s % 2**64)
    steps = [1, 2, far - 2, far - 1, far, far + 1, 2 * far - 1, 2 * far] + [1 << b for b in range(64)]
    cases = [(d, kind, c, between) for d in steps for kind, c, between in
             (("data", 0, None), ("data", far - 1, "old"), ("data", far, None), ("data", -1, None), rng.choice((("heartbeat", 0, None), ("end", 0, "old"))),
              rng.choice((("cut", 0, "heartbeat"), ("data", 0, "heartbeat"), ("data", 0, "right"), ("data", 0, "copy"), ("data", 1 << rng.randrange(8, 64), None))))]
    rng.shuffle(cases)
    n = dict(far=0, used=0)
    for part in range(0, len(cases), 60):
        await env.start(cfg)
        model = I.Model(cfg)

        async def send(f):
            model.process_frame(f)
            await env.send_frame(f, rng, gap_choices=(0, 0, 1))

        for d, kind, c, between in cases[part:part + 60]:
            if model.expected + d + far >= 2**64:                       # the numbers of this day are used up
                break
            right = model.expected
            await send(data(right, 2))
            place = right + 2 + d
            f = dict(data=data(place, rng.randint(1, 3)), heartbeat=I.build_frame([], cfg, place), end=I.build_frame([], cfg, place, count=I.EOS_COUNT),
                     cut=data(place)[:70])[kind]
            before = model.st["far"]
            await send(f)
            n["far"] += model.st["far"] - before
            shown = model.cand if model.cand is not None else model.expected
            if between:
                await send(dict(old=data(right), heartbeat=I.build_frame([], cfg, shown), right=data(model.expected), copy=f)[between])
            before = model.expected
            await send(data(shown + c, 2))
            n["used"] += model.expected >= before + far
            await send(data(right + 2, 2))                              # the feed goes on where it was
            await send(data(model.expected))
        await env.drain()
        env.check(model)
    for _ in range(3):                                                 # a reset forgets the number that waits for a second packet, whatever number was due
        await env.start(cfg)
        x = (1 << rng.randrange(20, 60)) + 1
        await env.send_frame(data(x, 3), rng)
        await env.drain()
        await env.start(cfg)
        model = I.Model(cfg)
        for f in (data(x + 3, 2), data(1)):
            model.process_frame(f)
            await env.send_frame(f, rng)
        await env.drain()
        env.check(model)
        assert model.st["far"] == 1 and model.st["msgs"] == 1
    dut._log.info(f"{len(cases)} cases: {n['far']} packets far ahead not used, {n['used']} times a second one confirmed the number")
    assert n["far"] > 200 and n["used"] > 100, n


@cocotb.test()
async def test_sequence_jumps(dut):
    """Random traffic with wrong numbers and long outages, and damaged frames in front of some packets."""
    env = Env(dut)
    for seed in (1, 2, 3):
        rng, cfg = random.Random(seed), I.Cfg()
        await env.start(cfg)
        frames = I.gen_traffic(random.Random(200 + seed), cfg, int(os.environ.get("ITCH_FRAMES", "1500")) // 3, max_msgs=4, jumps=0.3)
        model = I.Model(cfg)
        for i, f in enumerate(frames):
            if rng.random() < 0.1:
                await env.send_frame(I.damaged(rng, frames, i), rng, bad=True, gap_choices=(0, 0, 1))
            model.process_frame(f)
            await env.send_frame(f, rng, gap_choices=(0, 0, 0, 2), idle_in_frame=0.02)
        await env.drain()
        env.check(model)
        dut._log.info(f"seed {seed}: {len(frames)} frames, {env.ev}")
        assert min(env.ev["far"], env.ev["gap"], env.ev["dup"]) > 20, env.ev


@cocotb.test()
async def test_latency(dut):
    """Cycles from the clock edge that captures the beat holding a message's LAST byte to
    the cycle that message is presented on m_*.  Measured for every start-lane of a 38-byte
    block (an Add): a preceding ignored message of length 12..19 shifts the alignment."""
    env = Env(dut)
    await env.start()
    cfg, b = env.cfg, env.cfg.base_px
    rng = random.Random(0)
    d = dut
    results = {}
    seq = 1
    for padlen in range(12, 20):
        pre = I.pack_other(ord("S"), padlen)
        add = I.pack_add(5, I.SIDE_S, 100, b"AAPL    ", b + 1000)
        f = I.build_frame([pre, add], cfg, seq)
        seq += 2
        end_byte = 62 + (2 + padlen) + (2 + len(add))              # exclusive end of the Add block
        last_beat = (end_byte - 1) // 8
        start_lane = (62 + 2 + padlen) % 8                          # lane of the Add's length prefix
        beats = [f[i:i + 8] for i in range(0, len(f), 8)]
        env.msgs.clear()
        t_cap = None
        t_seen = None
        for i, bt in enumerate(beats):
            n = len(bt)
            d.s_tdata.value = int.from_bytes(bt + bytes(8 - n), "little")
            d.s_tkeep.value = (1 << n) - 1
            d.s_tvalid.value = 1
            d.s_tlast.value = int(i == len(beats) - 1)
            await RisingEdge(d.clk)
            if i == last_beat:
                t_cap = cocotb.utils.get_sim_time("ps")
            if len(env.msgs) >= 2 and t_seen is None:
                t_seen = cocotb.utils.get_sim_time("ps")
        d.s_tvalid.value = 0
        d.s_tlast.value = 0
        for _ in range(12):
            await RisingEdge(d.clk)
            if len(env.msgs) >= 2 and t_seen is None:
                t_seen = cocotb.utils.get_sim_time("ps")
        assert len(env.msgs) == 2 and t_seen is not None, f"padlen {padlen}: {len(env.msgs)} messages"
        # the monitor appends one edge after the output register is set; match the convention of
        # tb/test_mdpipe.py:test_latency  (launch edge relative to capture edge)
        lat = round((t_seen - t_cap) / PERIOD_PS) - 1
        results[start_lane] = lat
    dut._log.info(f"cycles after capture of the last byte's beat, by start lane of the 38-byte block: {results}")
    assert len(results) == 8 and set(results.values()) == {FIXED_LATENCY}, results


@cocotb.test()
async def test_fixed_latency_all_lanes(dut):
    """One single cycle count from a message's last byte to m_valid: all 8 start lanes, every body
    length 12..48 (so every end lane too), and every kind of continuation: frame ends with the
    message, another message follows, or idle cycles follow in the middle of the frame."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    model = I.Model(cfg)
    seq, frames, seen_cases = 1, 0, set()

    async def beat(b, last):
        n = len(b)
        dut.s_tdata.value = int.from_bytes(b + bytes(8 - n), "little")
        dut.s_tkeep.value = (1 << n) - 1
        dut.s_tvalid.value = 1
        dut.s_tlast.value = int(last)
        t = ((now_ps() - env.t0) // PERIOD_PS) & TS_MASK
        await RisingEdge(dut.clk)
        return t

    async def idle(n):
        dut.s_tvalid.value = 0
        dut.s_tlast.value = 0
        for _ in range(n):
            await RisingEdge(dut.clk)

    cases = []                                                      # (start lane, end lane, mode) per checked message
    for padlen in range(12, 20):
        for ln in range(12, 49):
            for mode in ("end", "next", "stall"):
                msgs = [I.pack_other(ord("S"), padlen), I.pack_other(ord("R"), ln)]
                if mode != "end":
                    msgs.append(I.pack_other(ord("S"), 25))
                f = I.build_frame(msgs, cfg, seq)
                seq += len(msgs)
                frames += 1
                model.process_frame(f)
                last_off = 62 + 2 + padlen + 2 + ln - 1
                beats = [f[i:i + 8] for i in range(0, len(f), 8)]
                bts = []
                for i, b in enumerate(beats):
                    bts.append(await beat(b, i == len(beats) - 1))
                    if mode == "stall" and i == last_off // 8:
                        await idle(5)                               # nothing may wait for the next beat
                env.beat_ts.append(bts)
                await idle(0 if mode == "next" else 2)
                cases.append((len(env.beat_ts) - 1, last_off, (62 + 2 + padlen) % 8, mode))
    await idle(20)
    env.check(model)                                                # data, stamps and the fixed latency of every message
    at = {pos: i for i, pos in enumerate(model.emit_pos)}
    by_lane = {}
    for fno, off, lane, mode in cases:
        i = at[(fno, off)]
        by_lane.setdefault(lane, set()).add(env.seen[i] - env.beat_ts[fno][off // 8])
        seen_cases.add((lane, off % 8, mode))
    dut._log.info(f"cycles from last byte to m_valid, by start lane: { {k: sorted(v) for k, v in sorted(by_lane.items())} }")
    assert set(by_lane) == set(range(8)), "not every start lane was exercised"
    assert len(seen_cases) == 8 * 8 * 3, "not every start lane x end lane x continuation was exercised"
    assert len(set().union(*by_lane.values())) == 1, f"latency depends on the start lane: {by_lane}"


@cocotb.test()
async def test_long_messages(dut):
    """Bodies far longer than the 40 bytes that are kept: later words must not overwrite the first ones."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    rng = random.Random(4)
    model = I.Model(cfg)
    seq = 1
    for padlen in range(12, 20):                                    # all start lanes
        for ln in (41, 63, 64, 65, 72, 80, 100, 129, 200, 700):
            body = bytes([ord("S")]) + bytes(rng.randrange(256) for _ in range(ln - 1))
            f = I.build_frame([I.pack_other(ord("S"), padlen), body, I.pack_other(ord("R"), 25)], cfg, seq)
            seq += 3
            model.process_frame(f)
            await env.send_frame(f, rng, idle_in_frame=0.05)
    await env.drain()
    env.check(model)
    assert max(n for n, _ in env.msgs) == 700


@cocotb.test()
async def test_duplicate_short_first_block(dut):
    """A 12..16-byte first block ends in beat 9, the very cycle in which the new duplicate count is being
    stored.  It must be judged by ITS packet's sequence number, not by the previous packet's count."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    rng = random.Random(3)
    model = I.Model(cfg)
    for ln in range(12, 20):
        base = int(model.st["msgs"]) + 1
        m = [I.pack_other(ord("S"), ln) for _ in range(4)]
        for seq, ms in ((base, m[:3]),                              # new
                        (base, m[:1]),                              # duplicate after a new packet
                        (base, m[:3]),                              # all duplicates
                        (base + 3, m[:1]),                          # new after duplicates (stale count = 3)
                        (base + 2, m[:4]),                          # two duplicates, then two new
                        (base + 6, m[:1])):                         # new again
            for idle in (0.0,):
                f = I.build_frame(ms, cfg, seq)
                model.process_frame(f)
                await env.send_frame(f, rng, gap_choices=(0, 1, 2), idle_in_frame=idle)
    await env.drain()
    env.check(model)
    assert env.ev["dup"] == 8 * 6 and env.ev["gap"] == 0, env.ev


@cocotb.test()
async def test_cut_in_last_beat(dut):
    """Frames cut 1 to 16 bytes before the end of their last block, for every lane that block can start and end in.  When the
    cut and the missing last byte fall into the same beat, only s_tkeep tells that the block never completed."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    rng = random.Random(8)
    model = I.Model(cfg)
    same_beat = 0
    for pad in range(12, 20):                                      # start lane of the second block
        for ln in range(19, 27):                                   # its end lane
            for cut in (*range(1, 9), rng.randint(9, 16)):
                seq = model.expected
                f = I.build_frame([I.pack_other(ord("S"), pad), I.pack_other(ord("D"), ln)], cfg, seq)
                same_beat += (len(f) - 1) // 8 == (len(f) - cut - 1) // 8
                f = f[:len(f) - cut]
                model.process_frame(f)
                await env.send_frame(f, rng, gap_choices=(0, 0, 1))
    await env.drain()
    env.check(model)
    assert model.st["trunc"] == 8 * 8 * 9 == model.st["msgs"] and same_beat > 200


@cocotb.test()
async def test_runt_block(dut):
    """A block shorter than 12 bytes ends the packet.  Good blocks behind it, up to the end of the frame, must not come out, and the
    next frame must be read normally: every runt length, in every start lane, first in the packet or not, with 0 to 5 blocks behind."""
    env = Env(dut)
    await env.start()
    cfg = env.cfg
    rng = random.Random(9)
    model = I.Model(cfg)
    n = behind_total = 0
    blk = lambda ln: bytes(rng.choice((0, 0, 12, 19, 36, rng.randrange(256))) for _ in range(ln))   # bytes that also look like lengths
    for runt in range(12):
        for lead in (0, *range(12, 20)):                           # 0: the runt is the first block
            for behind in (0, 1, rng.randint(2, 5)):
                msgs = ([blk(lead)] if lead else []) + [blk(runt)] + [blk(rng.randint(12, 40)) for _ in range(behind)]
                for ms in (msgs, [blk(rng.randint(12, 40)) for _ in range(3)]):
                    f = I.build_frame(ms, cfg, model.expected)
                    model.process_frame(f)
                    await env.send_frame(f, rng, gap_choices=(0, 0, 1))
                n += 1
                behind_total += behind
    await env.drain()
    env.check(model)
    assert model.st["trunc"] == n and model.st["msgs"] == 3 * n + n * 8 // 9 and behind_total > n
