"""cocotb tests for mdp_ouch_rx alone: UFO packets with OUCH 4.2 answers in, records out, against model/ouch_rx.py and, for the fields and the numbers, against values
written down by hand.  Everything that comes out is compared in every cycle: a record that shows up before its frame has been judged is a mistake."""
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

import itch50 as I
import ouch_rx as X

CFG = I.Cfg()
TOK = lambda n: X.token(CFG.tok_prefix, n)
SEEDS = [int(x) for x in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]


def num(s):
    """A field that this message does not have is unknown until some message had it.  Where the message has it, 0 is compared with what was sent."""
    return int(s.value) if s.value.is_resolvable else 0


class Env:
    def __init__(self, dut, seed=0):
        self.dut, self.rng, self.got, self.ev, self.pace = dut, random.Random(seed), [], [0, 0, 0, 0], 3
        self.running = False

    async def start(self, first=1):
        d, c = self.dut, CFG
        d.cfg_my_ip.value, d.cfg_ex_ip.value, d.cfg_my_port.value, d.cfg_ex_port.value = c.src_ip, c.dst_ip, c.sport, c.o_dport
        d.cfg_tok_prefix.value, d.cfg_first.value = int.from_bytes(c.tok_prefix, "big"), first
        d.s_tdata.value = d.s_tkeep.value = d.s_tvalid.value = d.s_tlast.value = d.s_tuser.value = d.o_rd.value = 0
        if not self.running:
            cocotb.start_soon(Clock(d.clk, 6400, unit="ps").start())
            cocotb.start_soon(self._reader())
            self.running = True
        d.rst.value = 1
        for _ in range(3):
            await RisingEdge(d.clk)
        d.rst.value = 0
        await RisingEdge(d.clk)
        self.got.clear()
        self.ev[:] = [0, 0, 0, 0]
        self.model = X.Session(c, first)
        self.want = []

    async def _reader(self):
        """Takes one record in `pace` cycles, as mdp_order_track does."""
        d, wait = self.dut, 0
        while True:
            await RisingEdge(d.clk)
            if int(d.rst.value):
                continue
            if int(d.o_rd.value) and int(d.o_valid.value):
                self.got.append(X.Rec(int(d.o_kind.value), bool(int(d.o_ours.value)), num(d.o_id), num(d.o_shares), bool(int(d.o_old.value))))
                wait = self.pace
            wait = max(0, wait - 1)
            d.o_rd.value = int(wait == 0)
            for i, s in enumerate((d.ev_pkt, d.ev_ahead, d.ev_bad, d.ev_msg)):
                self.ev[i] += int(s.value)

    async def frame(self, f, bad=False, idle=0.0, gap=0):
        d = self.dut
        self.want += self.model.frame(f, bad)
        for i in range(0, len(f), 8):
            while idle and self.rng.random() < idle:
                d.s_tvalid.value, d.s_tuser.value, d.s_tlast.value = 0, self.rng.getrandbits(1), self.rng.getrandbits(1)
                d.s_tdata.value = self.rng.getrandbits(64)
                await RisingEdge(d.clk)
            b, last = f[i:i + 8], i + 8 >= len(f)
            d.s_tdata.value = int.from_bytes(b + bytes(self.rng.getrandbits(8) for _ in range(8 - len(b))), "little")       # noise in the lanes that do not count
            d.s_tkeep.value, d.s_tvalid.value, d.s_tlast.value = (1 << len(b)) - 1, 1, int(last)
            d.s_tuser.value = int(bad) if last else self.rng.getrandbits(1)
            await RisingEdge(d.clk)
        d.s_tvalid.value = d.s_tlast.value = 0
        for _ in range(gap):
            await RisingEdge(d.clk)

    async def check(self, what=""):
        for _ in range(12 + 4 * 70):
            await RisingEdge(self.dut.clk)
            if len(self.got) >= len(self.want) and _ > 12:
                break
        d, m = self.dut, self.model
        key = lambda r: (r.kind, r.ours, r.old, r.id if r.ours else 0, r.shares if r.kind in (X.ACC, X.DEAD, X.EXE, X.CXL) else 0)
        assert list(map(key, self.got)) == list(map(key, self.want)), what
        assert (int(d.nxt.value), int(d.gap.value)) == (m.next, m.gap), what
        assert self.ev == [m.pkt, m.ahead, m.bad, m.msg], what


ALL = {     # message, record by hand.  The shares are different in every byte
    "A": (X.accepted(TOK(0x89ABCDEF), 0x01020304), (X.ACC, 0x01020304)), "A dead": (X.accepted(TOK(0x01234567), 0x000F4001, state=b"D"), (X.DEAD, 0x000F4001)),
    "E": (X.executed(TOK(0xFEDCBA98), 0x11223344), (X.EXE, 0x11223344)), "G": (X.executed_ref(TOK(0x76543210), 0x55667788), (X.EXE, 0x55667788)),
    "C": (X.canceled(TOK(0xA0B1C2D3), 0x99AABBCC), (X.CXL, 0x99AABBCC)), "D": (X.aiq_canceled(TOK(0xE4F50617), 0xDDEEFF01), (X.CXL, 0xDDEEFF01)),
    "J": (X.rejected(TOK(0x28394A5B)), (X.REJ, None)), "B": (X.broken(TOK(0x6C7D8E9F)), (X.BRK, None))}


@cocotb.test()
async def test_every_message_in_every_lane(dut):
    """Each message with a record behind each length from 10 to 17, so that it starts in every lane, and in front of another one; the lengths are those of the document."""
    e = Env(dut)
    await e.start()
    seq = 1
    for name, (m, (kind, shares)) in ALL.items():
        assert len(m) == X.MSG_LEN[name[0]]
        for fill in range(10, 18):
            for tail in (b"", X.other("S")):
                e.got.clear(); e.want.clear()
                ms = [b"S" + bytes([0x44]) * (fill - 1), m] + ([tail] if tail else [])
                await e.frame(X.frame(X.data(seq, ms), CFG), idle=0.3 * (fill & 1))
                seq += len(ms)
                await e.check((name, fill))
                assert len(e.got) == 1 and e.got[0].ours and e.got[0].kind == kind and shares in (None, e.got[0].shares), (name, fill, e.got)
                assert X.token(b"", e.got[0].id) == m[15:23], name


@cocotb.test()
async def test_messages_without_a_record(dut):
    """They take a number and give nothing; and types that do not exist, of every length around the ones that do."""
    e = Env(dut)
    await e.start()
    seq = 1
    for ms in [[X.other(t)] for t in X.OTHER_LEN] + [[bytes([t]) + bytes(n - 1)] for t in b"ZacejbO\0" for n in (10, 24, 28, 40, 66)]:
        await e.frame(X.frame(X.data(seq, ms + [X.rejected(TOK(seq))]), CFG))
        seq += 2
    await e.check()
    assert len(e.got) == (seq - 1) // 2 and int(dut.nxt.value) == seq
    # a known type with a wrong length: the token is still read if it is all there
    for t, n in X.MSG_LEN.items():
        for wrong in (n - 1, n + 1, 1465):
            m = (t.encode() + bytes(8) + TOK(77) + bytes(1500))[:wrong]
            e.got.clear(); e.want.clear()
            await e.frame(X.frame(X.data(seq, [m]), CFG))
            seq += 1
            await e.check((t, wrong))
            assert e.got[0].kind == X.ERR and e.got[0].ours and e.got[0].id == 77
    # and if it is not, the token of the message before it, which was ours, is not taken for it
    for t in X.MSG_LEN:
        for n in range(10, 24):
            e.got.clear(); e.want.clear()
            await e.frame(X.frame(X.data(seq, [X.rejected(TOK(77)), (t.encode() + bytes(8) + TOK(77))[:n]]), CFG))
            seq += 2
            await e.check((t, n))
            assert e.got[1].kind == X.ERR and e.got[1].ours == (n == 23), (t, n)


@cocotb.test()
async def test_tokens(dut):
    """Ours is the prefix and eight upper-case hex digits, nothing else.  Only the last two characters of the prefix wrong: from before a reset."""
    e = Env(dut)
    await e.start()
    good = TOK(0x0A1B2C3D)
    toks = [good] + [good[:i] + bytes([good[i] ^ (1 << b)]) + good[i + 1:] for i in range(14) for b in range(8)]
    toks += [good[:6 + i] + bytes([c]) + good[7 + i:] for i in range(8) for c in b"/0129:@AFGaf` "]
    for i, t in enumerate(toks):
        await e.frame(X.frame(X.data(1 + i, [X.canceled(t, 5)]), CFG))
    await e.check()
    assert e.got[0].ours and 0 < sum(r.ours for r in e.got) < len(toks) / 2
    assert not any(r.ours and r.old for r in e.got) and [i for i, r in enumerate(e.got) if r.old] == list(range(1 + 32, 1 + 48))      # the 16 with a bit of characters 4 and 5 wrong
    e.got.clear(); e.want.clear()
    seq = 1 + len(toks)
    a, b, c = CFG.tok_prefix[:4], CFG.tok_prefix[4:], good[6:]
    for t, old in ((a + b"02" + c, True), (a + b[:1] + b"\0" + c, True), (a + b"02" + c[:7] + b"G", False), (b"x" + a[1:] + b"02" + c, False), (a[:3] + b"x" + b"02" + c, False)):
        for m in (X.executed(t, 5), X.broken(t), X.rejected(t)):
            await e.frame(X.frame(X.data(seq, [m]), CFG))
            seq += 1
            await e.check((t, m))
            assert (e.got[-1].ours, e.got[-1].old) == (False, old), t


@cocotb.test()
async def test_numbers(dut):
    """Lost, late, repeated and overlapping packets, heartbeats and the end of the session.  By hand: what comes out, `next` and `gap`."""
    e = Env(dut)
    await e.start()
    m = [None] + [X.executed(TOK(i), i) for i in range(1, 60)]
    S = lambda a, b: X.frame(X.data(a, m[a:b]), CFG)

    async def step(f, new, nxt, gap, bad=False):
        n = len(e.got)
        await e.frame(f, bad)
        await e.check()
        assert [r.shares for r in e.got[n:]] == new and (int(dut.nxt.value), int(dut.gap.value)) == (nxt, gap)
    await step(S(1, 4), [1, 2, 3], 4, 0)
    await step(S(1, 4), [], 4, 0)                                          # again
    await step(S(2, 6), [4, 5], 6, 0)                                      # overlaps
    await step(X.frame(X.data(6, []), CFG), [], 6, 0)                      # heartbeat: nothing is missing
    await step(X.frame(X.data(8, []), CFG), [], 6, 1)                      # heartbeat: 6 and 7 are
    await step(S(8, 10), [], 6, 1)                                         # not used, although it is there
    await step(S(6, 7), [6], 7, 1)
    await step(S(7, 10), [7, 8, 9], 10, 0)                                 # everything up to what has been seen
    await step(S(10, 12), [], 10, 0, bad=True)                             # damaged: never came
    await step(S(12, 13), [], 10, 1)
    await step(S(9, 14), [10, 11, 12, 13], 14, 0)
    await step(X.frame(X.end_of_session(13), CFG), [], 14, 0)
    await step(X.frame(X.end_of_session(14), CFG), [], 14, 1)              # one more was sent
    await step(S(14, 15), [14], 15, 0)
    # a start in the middle of a session, and numbers with all 32 bits
    for first in (5, 0x0000FFFF, 0x7FFFFFFE, 0xFFFFFF00):
        await e.start(first)
        n, k = len(e.got), [X.executed(TOK(i), i) for i in range(1, 5)]
        await step(X.frame(X.data(first + 1, k[1:]), CFG), [], first, 1)
        await step(X.frame(X.data(first - 1, k), CFG), [2, 3, 4], first + 3, 1)
        await step(X.frame(X.data(first + 3, k[:1]), CFG), [1], first + 4, 0)


@cocotb.test()
async def test_wrong_number(dut):
    """One intact packet with too high a number (audit finding 25).  `gap` goes up, and down again once a heartbeat says that nothing is missing, but not on the word of a single packet."""
    e = Env(dut)
    HB, END = lambda n: X.frame(X.data(n, []), CFG), lambda n: X.frame(X.end_of_session(n - 1), CFG)
    m = [None] + [X.executed(TOK(i), i) for i in range(1, 60)]
    S = lambda a, b: X.frame(X.data(a, m[a:b]), CFG)
    for ahead in (1, 2, 1000, 2**30, 2**32 - 6):
        for wrong in (HB(5 + ahead), END(5 + ahead), S(5, 6)[:43] + (5 + ahead - 1).to_bytes(4, "big") + S(5, 6)[47:]):
            if ahead == 1 and wrong[42:43] == b"S" and wrong[47:49] == b"\0\1":
                continue                                                       # that one is not wrong
            for good in (HB, END):
                await e.start()

                async def step(f, nxt, gap):
                    await e.frame(f)
                    await e.check((ahead, nxt, gap))
                    assert (int(dut.nxt.value), int(dut.gap.value)) == (nxt, gap), (ahead, nxt, gap)
                await step(S(1, 5), 5, 0)
                await step(wrong, 5, 1)
                await step(good(5), 5, 1)                                      # one packet against one
                await step(good(5), 5, 0)                                      # two
                await step(wrong, 5, 1)                                        # and all over again
                await step(S(2, 5), 5, 1)                                      # a repeat says nothing
                await step(good(4), 5, 1)                                      # nor does a heartbeat from before
                await step(S(5, 6), 6, int(ahead > 1 or wrong[47:49] == b"\0\1"))
                if int(dut.gap.value):
                    await step(good(6), 6, 1)                                  # one message that fits is in front of the gap and says nothing about it (audit finding 26)
                    await step(good(6), 6, 0)                                  # the second heartbeat does
                await step(S(6, 9), 9, 0)
                await step(wrong[:43] + (min(10 + ahead, 2**32 - 1) - (wrong[42:43] == b"E")).to_bytes(4, "big") + b"\0\0" + bytes(11), 9, 1)      # wrong once more
                await step(S(6, 9), 9, 1)                                      # a repeat ...
                await step(good(9), 9, 1)                                      # ... does not make one heartbeat enough
                await step(good(8), 9, 1)                                      # and an old one takes nothing back, also when the next right one will
                await step(good(9), 9, 0)
    # a real loss is not talked away: 9..14 are missing, 15 has been seen.  First: what is behind the gap speaks for it, so a late heartbeat stays the only one against it
    await e.start()
    for f, nxt, gap in ((S(1, 9), 9, 0), (S(15, 16), 9, 1), (HB(16), 9, 1), (S(15, 16), 9, 1), (HB(9), 9, 1), (S(9, 16), 16, 0)):
        await e.frame(f)
        await e.check()
        assert (int(dut.nxt.value), int(dut.gap.value)) == (nxt, gap), (nxt, gap)
    await e.start()
    for f, nxt, gap in ((S(1, 9), 9, 0), (S(15, 16), 9, 1), (HB(9), 9, 1), (HB(16), 9, 1), (S(9, 12), 12, 1), (HB(16), 12, 1), (S(12, 16), 16, 0), (HB(16), 16, 0), (HB(17), 16, 1), (HB(18), 16, 1), (HB(16), 16, 1)):
        await e.frame(f)
        await e.check()
        assert (int(dut.nxt.value), int(dut.gap.value)) == (nxt, gap), (nxt, gap)


@cocotb.test()
async def test_late_heartbeat(dut):
    """Audit finding 26: a message that was used lies in front of the gap, so it does not make one heartbeat, which may be late, enough to take the gap back.  FITS packets with used
    messages do, because a heartbeat that is late by that many is not expected."""
    e = Env(dut)
    HB, END = lambda n: X.frame(X.data(n, []), CFG), lambda n: X.frame(X.end_of_session(n - 1), CFG)
    m = [None] + [X.executed(TOK(i), i) for i in range(1, 60)]
    S = lambda a, b: X.frame(X.data(a, m[a:b]), CFG)

    async def steps(*todo):
        for k, (f, nxt, gap) in enumerate(todo):
            await e.frame(f)
            await e.check(k)
            assert (int(dut.nxt.value), int(dut.gap.value)) == (nxt, gap), (k, nxt, gap)
    for hb in (HB, END):
        # the exchange says 1, a heartbeat, 2.  2 comes first and is not used: until it is, it is missing
        await e.start()
        await steps((S(2, 3), 1, 1), (S(1, 2), 2, 1), (hb(2), 2, 1), (S(2, 3), 3, 0), (hb(3), 3, 0))
        # the same with a loss that the host has asked for, message by message
        await e.start()
        await steps((S(1, 3), 3, 0), (S(6, 9), 3, 1), (S(3, 4), 4, 1), (S(4, 5), 5, 1), (hb(5), 5, 1), (S(5, 9), 9, 0))
        # exactly FITS packets, however many messages they have; repeats and heartbeats from before are none
        for n, gap in ((X.FITS - 1, 1), (X.FITS, 0)):
            await e.start()
            await steps((hb(50), 1, 1), (S(1, 4), 4, 1), *((S(4 + i, 5 + i), 5 + i, 1) for i in range(n - 1)), (S(1, 4), 3 + n, 1), (hb(3), 3 + n, 1), (hb(3 + n), 3 + n, gap))
        # nor do any number of them bring the count to the point where one used packet is enough
        await e.start()
        await steps((hb(50), 1, 1), (S(1, 4), 4, 1), *(((S(1, 4), S(3, 4), hb(3))[i % 3], 4, 1) for i in range(X.FITS + 2)), (S(4, 5), 5, 1), (hb(5), 5, 1), (hb(5), 5, 0))
        # a higher number starts the count again
        await e.start()
        await steps((hb(50), 1, 1), *((S(1 + i, 2 + i), 2 + i, 1) for i in range(X.FITS - 1)), (hb(51), X.FITS, 1), (S(X.FITS, X.FITS + 1), X.FITS + 1, 1), (hb(X.FITS + 1), X.FITS + 1, 1),
                    (hb(X.FITS + 1), X.FITS + 1, 0))


@cocotb.test()
async def test_malformed_and_foreign(dut):
    """Cut after every byte, wrong counts and lengths, damaged, and every header field that has to fit with a bit wrong: nothing is used, and the good packet right behind is."""
    e = Env(dut)
    await e.start()
    ms = [X.executed(TOK(1), 1), X.other("S"), X.accepted(TOK(2), 2), X.canceled(TOK(3), 3)]
    good = X.frame(X.data(1, ms), CFG)
    tries = [(good[:n], False) for n in range(1, len(good))] + [(good, True)]
    tries += [(X.frame(X.data(1, ms, count=c), CFG), False) for c in (5, 260, 0xFFFF)]
    # a block whose length is not possible, with as many bytes behind it as it says (or as its low 12 bits say), in every lane, and a good one behind that
    for n, there in ((0, 0), (1, 1), (9, 9), (1466, 1466), (2058, 2058), (0x1000 + 40, 40), (0x8000 + 40, 40)):
        for fill in range(10, 18):
            p = b"S" + (1).to_bytes(4, "big") + (3).to_bytes(2, "big") + fill.to_bytes(2, "big") + b"Z" * fill
            tries.append((X.frame(p + n.to_bytes(2, "big") + b"Z" * there + (40).to_bytes(2, "big") + X.executed(TOK(1), 1), CFG), False))
    for b in [12 * 8 + i for i in range(24)] + [20 * 8 + i for i in range(2, 16)] + [23 * 8 + i for i in range(8)] + list(range(26 * 8, 38 * 8)) + list(range(42 * 8, 43 * 8)):
        if b != 20 * 8 + 1:
            tries.append((good[:b // 8] + bytes([good[b // 8] ^ (0x80 >> b % 8)]) + good[b // 8 + 1:], False))
    for i, (f, bad) in enumerate(tries):
        n = int(dut.nxt.value)
        assert n == 1 and not e.got, (i, len(f))
        await e.frame(f, bad, gap=3)
        if i % 25 == 0:
            await e.check(i)
    await e.frame(good)
    await e.check()
    assert int(dut.nxt.value) == 5 and len(e.got) == 3 and e.ev[2] > 100
    # the limits themselves are fine, and so is every length whose two bytes are in different beats
    seq = 5
    for n in (10, 255, 256, 300, 1000, 1465 - 64, 1465):
        for fill in range(10, 18):
            e.got.clear(); e.want.clear()
            await e.frame(X.frame(X.data(seq, [b"Z" * fill, b"Z" * n, X.executed(TOK(n), n)]), CFG))
            seq += 3
            await e.check((n, fill))
            assert [(r.id, r.shares) for r in e.got] == [(n, n)] and int(dut.nxt.value) == seq, (n, fill)
    # a count that is too small is no fault anybody can see: what is behind the last message is padding
    await e.frame(X.frame(X.data(seq, ms, count=1), CFG))
    await e.check()
    assert int(dut.nxt.value) == seq + 1


@cocotb.test()
async def test_line_rate(dut):
    """The largest packets, full of the shortest messages with a record (56 rejects), without a pause, against a reader that takes one in three cycles: nothing is lost.  More records
    than places (only possible in a frame larger than UFO allows): the packet counts as not received, and comes in when it is sent again in two."""
    e = Env(dut)
    await e.start()
    seq = 1
    for _ in range(30):
        n = (1472 - 7) // 26
        assert n == 56
        await e.frame(X.frame(X.data(seq, [X.rejected(TOK(seq + i)) for i in range(n)]), CFG))
        seq += n
    await e.check()
    assert len(e.got) == 30 * 56 and e.ev[2] == 0
    big = [X.rejected(TOK(i)) for i in range(65)]
    await e.frame(X.frame(X.data(seq, big), CFG))
    await e.check()
    assert e.ev[2] == 1 and int(dut.nxt.value) == seq
    await e.frame(X.frame(X.data(seq, big[:33]), CFG))
    await e.frame(X.frame(X.data(seq, big), CFG), gap=200)                 # only 32 of its 65 are new
    await e.check()
    assert int(dut.nxt.value) == seq + 65


@cocotb.test()
async def test_random(dut):
    """Everything together: sizes, losses, repeats, damage, cuts, foreign frames, idle cycles; the exchange sends again from `next` on when it is asked."""
    e = Env(dut)
    for seed in SEEDS:
        e.rng = r = random.Random(seed)
        await e.start()
        make = [lambda: X.accepted(TOK(r.getrandbits(32)), r.getrandbits(32), state=r.choice((b"L", b"L", b"D"))), lambda: X.executed(TOK(r.getrandbits(32)), r.getrandbits(32)),
                lambda: X.canceled(TOK(r.getrandbits(32)), r.getrandbits(32)), lambda: X.rejected(TOK(r.getrandbits(32))), lambda: X.other(r.choice("SUPITM")),
                lambda: X.aiq_canceled(b"FOREIGN" + b"%07d" % r.randrange(10**7), 3), lambda: X.broken(TOK(9)), lambda: X.executed_ref(TOK(1), 7),
                lambda: bytes([r.choice(b"AEGCDJBZ")]) + bytes(r.choices(b"0AF", k=r.randrange(9, 90)))]
        hist, sent, seen = [None], 1, set()
        for _ in range(2500):
            x = r.random()
            if x < 0.25 and e.model.next < sent:
                a = e.model.next                                                     # asked for
            elif x < 0.35:
                a = r.randrange(1, sent + 1)
            else:
                a = sent
            b = a + r.choice((0, 1, 1, 1, 2, 3, r.randrange(1, 40)))
            while len(hist) < b:
                hist.append(r.choice(make)())
            while sum(len(m) + 2 for m in hist[a:b]) > 1465:
                b -= 1
            sent = max(sent, b)
            f = X.frame(X.data(a, hist[a:b]), CFG)
            y = r.random()
            if y < 0.1:
                seen.add("lost")
                continue
            if y < 0.15:
                f = f[:r.randrange(1, len(f))]
            elif y < 0.2:
                f = X.frame(X.end_of_session(sent - 1), CFG)
            elif y < 0.25:
                f = I.build_frame([], CFG, 1)
            n = (e.model.next, e.model.ahead)
            await e.frame(f, bad=r.random() < 0.07, idle=r.choice((0, 0, 0.3)), gap=r.choice((0, 0, 0, 1, 2, 30)))
            seen.add("gap" if e.model.gap else "ahead" if e.model.ahead > n[1] else "used" if e.model.next > n[0] else "nothing")
        await e.check()
        assert {"lost", "gap", "used", "nothing"} <= seen and e.model.next > 1000
        dut._log.info(f"seed {seed}: {e.model.msg} messages used, {len(e.got)} records, {e.model.ahead} packets behind a gap, {e.model.bad} damaged or malformed")
