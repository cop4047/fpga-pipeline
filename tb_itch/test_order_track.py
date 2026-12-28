"""cocotb tests for mdp_order_track alone, with a ring of 8 orders and 4 stocks, so that places are given away all the time.  Against the Ledger of model/ouch_rx.py, after every
record, and against numbers written down by hand."""
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

import ouch_rx as X

N_SYM, RING = 4, 8
SEEDS = [int(x) for x in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]


class Env:
    def __init__(self, dut):
        self.dut, self.running, self.rel, self.ev = dut, False, [], [0, 0, 0]

    async def start(self):
        d = self.dut
        for s in (d.tx_v, d.tx_id, d.tx_sym, d.tx_ep, d.tx_qty, d.i_valid, d.i_kind, d.i_ours, d.i_old, d.i_id, d.i_shares, d.cut_v, d.cut_id):
            s.value = 0
        if not self.running:
            cocotb.start_soon(Clock(d.clk, 6400, unit="ps").start())
            cocotb.start_soon(self._watch())
            self.running = True
        d.rst.value = 1
        for _ in range(3):
            await RisingEdge(d.clk)
        d.rst.value = 0
        await RisingEdge(d.clk)
        self.rel.clear(); self.ev[:] = [0, 0, 0]
        self.m = X.Ledger(N_SYM, RING)

    async def _watch(self):
        d = self.dut
        while True:
            await RisingEdge(d.clk)
            if int(d.rst.value):
                continue
            if int(d.rel_v.value):
                self.rel.append((int(d.rel_sym.value), int(d.rel_ep.value), int(d.rel_sh.value)))
            for i, s in enumerate((d.ev_unk, d.ev_rej, d.ev_brk)):
                self.ev[i] += int(s.value)

    async def send(self, sym, qty, ep=0):
        d = self.dut
        d.tx_v.value, d.tx_id.value, d.tx_sym.value, d.tx_ep.value, d.tx_qty.value = 1, self.m.send(sym, qty, ep), sym, ep, qty
        await RisingEdge(d.clk)
        d.tx_v.value = 0
        for _ in range(2):                                               # as close as the module allows; mdp_ouch_tx needs 12 cycles for an order
            await RisingEdge(d.clk)

    def offer(self, r):
        d = self.dut
        d.i_valid.value, d.i_kind.value, d.i_ours.value, d.i_id.value, d.i_shares.value = 1, r.kind, int(r.ours), r.id, r.shares
        d.i_old.value = int(r.old)

    async def cut(self, n):
        """Order n never leaves."""
        self.dut.cut_v.value, self.dut.cut_id.value = 1, n
        await RisingEdge(self.dut.clk)
        self.dut.cut_v.value = 0
        self.m.cut(n)

    async def cut_done(self):
        for _ in range(5):
            await RisingEdge(self.dut.clk)

    async def answer(self, *r):
        """One record, and wait until it is worked off."""
        r = X.Rec(*r)
        self.offer(r)
        while True:
            await RisingEdge(self.dut.clk)
            if int(self.dut.i_rd.value):
                break
        self.dut.i_valid.value = 0
        self.m.answer(r)
        for _ in range(5):
            await RisingEdge(self.dut.clk)

    def state(self):
        d = self.dut
        words = lambda s: [int(s.value) >> (32 * i) & 0xFFFFFFFF for i in range(N_SYM)]
        return words(d.pos), words(d.open), [bool(int(d.pos_err.value) >> i & 1) for i in range(N_SYM)]

    def check(self, what=""):
        m = self.m
        assert self.state() == (m.pos, m.open, m.err), what
        assert self.rel == m.released, what
        assert self.ev == [m.unk, m.rej, m.brk], what


@cocotb.test()
async def test_by_hand(dut):
    e = Env(dut)
    await e.start()

    async def step(r, pos, open_, rel, err=False):
        n = len(e.rel)
        await e.answer(*r)
        e.check(r)
        p, o, er = e.state()
        assert (p[2], o[2], er[2], e.rel[n:]) == (pos, open_, err, rel), r
        assert not any(p[i] or o[i] or er[i] for i in (0, 1, 3))
    await e.send(2, 500, 7)                                              # order 1
    await step((X.ACC, True, 1, 500), 0, 500, [])
    await step((X.EXE, True, 1, 100), 100, 400, [])                      # a fill moves shares from open to position: nothing comes back
    await step((X.CXL, True, 1, 150), 100, 250, [(2, 7, 150)])
    await step((X.EXE, True, 1, 250), 350, 0, [])
    await e.send(2, 300, 8)                                              # order 2: accepted with fewer shares
    await step((X.ACC, True, 2, 200), 350, 200, [(2, 8, 100)])
    await step((X.ACC, True, 2, 999), 350, 200, [])                      # more than it has: nothing to give back
    await step((X.REJ, True, 2, 0), 350, 0, [(2, 8, 200)])
    await step((X.REJ, True, 2, 0), 350, 0, [])                          # and not twice
    await e.send(2, 999_999)                                             # order 3: dead on arrival
    await step((X.DEAD, True, 3, 999_999), 350, 0, [(2, 0, 999_999)])
    for r in ((X.EXE, False, 3, 5), (X.EXE, False, 1, 5), (X.REJ, True, 0, 0), (X.CXL, True, 4, 10), (X.ACC, True, 2**32 - 1, 10)):
        await step(r, 350, 0, [])                                        # not ours, or never sent
    assert e.ev == [5, 2, 0]
    await e.send(2, 40)                                                  # order 4: the trade is broken, how many shares nobody says
    await step((X.EXE, True, 4, 30), 380, 10, [])
    await step((X.BRK, True, 4, 0), 380, 10, [], err=True)
    await step((X.CXL, True, 4, 10), 380, 0, [(2, 0, 10)], err=True)


@cocotb.test()
async def test_too_many_shares(dut):
    """More than an order still had: the position follows the exchange, no more comes back than was open, and the flag of this stock says that something is wrong."""
    e = Env(dut)
    for kind, n in ((X.EXE, 101), (X.CXL, 101), (X.EXE, 2**20 + 1), (X.CXL, 2**20 + 1), (X.EXE, 2**32 - 1), (X.ERR, 0)):
        await e.start()
        await e.send(1, 100, 3)
        await e.answer(kind, True, 1, n)
        e.check((kind, n))
        assert e.state()[2] == [False, True, False, False]
        assert e.rel == ([(1, 3, 100)] if kind == X.CXL else [])
    # an execution, a broken trade or something unreadable for an order that nobody knows: any stock may be the one.  The same for an order from before a reset, whatever its number
    for kind, all_ in ((X.EXE, True), (X.BRK, True), (X.ERR, True), (X.ACC, False), (X.CXL, False), (X.REJ, False), (X.DEAD, False)):
        for ours, n, old in ((True, 5, False), (False, 5, True), (False, 1, True), (False, 1, False)):
            await e.start()
            await e.send(0, 100)
            await e.answer(kind, ours, n, 1, old)
            e.check(kind)
            assert e.state() == ([0] * N_SYM, [100, 0, 0, 0], [all_ and (ours or old)] * N_SYM) and e.ev[0] == 1 and not e.rel, (kind, ours, n, old)


@cocotb.test()
async def test_place_given_away(dut):
    """An answer to the oldest order that is still in the ring, while the order that takes its place leaves: in every cycle around it.  Either the answer counts for the old order, or it is
    unknown, and never does it touch the new one."""
    e, seen = Env(dut), set()
    for kind in (X.CXL, X.EXE, X.REJ):
        for delay in range(-4, 8):
            await e.start()
            for i in range(RING):
                await e.send(i % N_SYM, 100 + i, i)
            r = X.Rec(kind, True, 1, 60)

            async def tx():
                for _ in range(4 + delay):
                    await RisingEdge(dut.clk)
                d = dut                                                  # not through the model: when it counts is what this test is about
                d.tx_v.value, d.tx_id.value, d.tx_sym.value, d.tx_ep.value, d.tx_qty.value = 1, RING + 1, 3, 9, 700
                await RisingEdge(d.clk)
                d.tx_v.value = 0
            t = cocotb.start_soon(tx())
            for _ in range(4):
                await RisingEdge(dut.clk)
            e.offer(r)
            await RisingEdge(dut.clk)
            dut.i_valid.value = 0
            for _ in range(14):
                await RisingEdge(dut.clk)
            await t
            a, b = X.Ledger(N_SYM, RING), X.Ledger(N_SYM, RING)          # answer first; order first
            for m in (a, b):
                for i in range(RING):
                    m.send(i % N_SYM, 100 + i, i)
            a.answer(r); a.send(3, 700, 9)
            b.send(3, 700, 9); b.answer(r)
            got = (*e.state(), e.rel)
            which = [got == (m.pos, m.open, m.err, m.released) for m in (a, b)]
            assert any(which), (kind, delay, got)
            seen.add(which[0])
            e.m = a if which[0] else b
            await e.answer(X.CXL, True, RING + 1, 700)                   # the new order has all of its shares
            assert e.rel[-1] == (3, 9, 700)
            e.check()
    assert seen == {True, False}


@cocotb.test()
async def test_never_left(dut):
    """An order that the kill switch took out of the TX FIFO (audit finding 23): not open any more, nothing comes back to the exposure, no counter and no warning.  Then in every cycle around
    a record about another order and an order that leaves: each of the three counts once."""
    e = Env(dut)
    await e.start()
    for i in range(3):
        await e.send(i, 100 * (i + 1), i)
    await e.answer(X.EXE, True, 1, 100)
    await e.cut(3)
    await e.cut_done()
    e.check()
    assert e.state() == ([100, 0, 0, 0], [0, 200, 0, 0], [False] * 4) and e.rel == [] and e.ev == [0, 0, 0]
    for kind in (X.CXL, X.EXE, X.REJ, X.ACC, X.BRK):
        for a in range(0, 9):                                                # the cut, the record and the order: each in one of nine cycles
            for b in range(0, 9):
                await e.start()
                for i in range(RING - 1):
                    await e.send(i % N_SYM, 100 + i, i)
                r, d, taken = X.Rec(kind, True, 5, 60), dut, False
                d.i_kind.value, d.i_ours.value, d.i_id.value, d.i_shares.value = r.kind, 1, r.id, r.shares
                d.tx_id.value, d.tx_sym.value, d.tx_ep.value, d.tx_qty.value, d.cut_id.value = RING, 2, 9, 700, 6
                for t in range(26):
                    d.cut_v.value, d.tx_v.value = int(t == a), int(t == b)
                    d.i_valid.value = int(t >= 4 and not taken)
                    await RisingEdge(d.clk)
                    taken = taken or (t >= 4 and bool(int(d.i_rd.value)))
                assert taken
                e.m.answer(r); e.m.cut(6); e.m.send(2, 700, 9)
                e.check((kind, a, b))
                await e.answer(X.CXL, True, RING, 700)
                assert e.rel[-1] == (2, 9, 700)
                e.check((kind, a, b))


@cocotb.test()
async def test_random(dut):
    e = Env(dut)
    for seed in SEEDS:
        r = random.Random(seed)
        await e.start()
        kinds = set()
        for _ in range(4000):
            x = r.random()
            if x < 0.3:
                await e.send(r.randrange(N_SYM), r.choice((1, 100, 999_999, r.randrange(1, 1000))), r.randrange(8192))
            elif x < 0.4 and e.m.sent:
                await e.cut(r.randrange(max(1, e.m.sent - 4), e.m.sent + 1))                    # one of the last five: more do not fit into the TX FIFO
                await e.cut_done()
            else:
                n = e.m.sent - r.choice((0, 0, 1, 2, 3, RING - 1, RING, RING + 1, -1, 2**r.randrange(3, 31)))
                o = e.m.order.get(n)
                sh = r.choice((1, o[2], o[2], o[2] // 2, o[2] + 1, r.randrange(1000))) if o else r.randrange(1000)
                k = r.choice((X.ACC, X.EXE, X.EXE, X.CXL, X.CXL, X.REJ, X.DEAD, X.BRK, X.ERR))
                kinds.add((k, o is not None))
                ours = r.random() < 0.95
                await e.answer(k, ours, n % 2**32, sh, not ours and r.random() < 0.05)
            await RisingEdge(dut.clk)
            await RisingEdge(dut.clk)
            e.check((seed, _))
        assert len(kinds) == 14


@cocotb.test()
async def test_rate(dut):
    """One record in three cycles, while an order leaves in every twelfth: 24 + 2 bytes, the shortest message, need 3.25 cycles."""
    e = Env(dut)
    await e.start()
    for i in range(6):
        await e.send(i % N_SYM, 900_000)
    recs = [X.Rec(X.CXL if i % 2 else X.EXE, True, 1 + i % 6, 1 + i) for i in range(400)]
    sent = [0]

    async def tx():
        while True:
            for _ in range(11):
                await RisingEdge(dut.clk)
            dut.tx_v.value, dut.tx_id.value, dut.tx_sym.value, dut.tx_ep.value, dut.tx_qty.value = 1, 7 + sent[0], 0, 0, 1
            sent[0] += 1
            await RisingEdge(dut.clk)
            dut.tx_v.value = 0
            if sent[0] == 2:
                return
    cocotb.start_soon(tx())
    cycles = 0
    for r in recs:
        e.offer(r)
        while True:
            await RisingEdge(dut.clk)
            cycles += 1
            if int(dut.i_rd.value):
                break
        e.m.answer(r)
    dut.i_valid.value = 0
    for _ in range(6):
        await RisingEdge(dut.clk)
    e.m.send(0, 1); e.m.send(0, 1)
    e.check()
    assert cycles <= 3 * len(recs) + 2, cycles
