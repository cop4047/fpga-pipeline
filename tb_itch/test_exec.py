"""cocotb tests for the way back: mdp_itch_top with an exchange behind it that answers its orders (OUCH 4.2 in UFO packets on ox_axis).

What has to hold, whatever is lost, late, damaged or repeated on the way back (test_random_exchange looks in every cycle of the book's clock):
  * the exposure of the risk gate is never below the truth: shares of the orders decided since the last clear, minus those the exchange has cancelled or refused
  * once every answer has arrived it is exactly that, and position and open shares are those of the exchange
  * without cfg_pos_en the gate behaves as it did before there was a way back
The exchange is written from the documents, and keeps its own books; it shares only the packers with model/ouch_rx.py."""
import os
import random

import cocotb
from cocotb.triggers import RisingEdge

import itch50 as I
import ouch_rx as X
import test_pipeline as P
from test_pipeline import ASYNC, PERIOD_PS, Env, add, parse_ouch, px

SEEDS = [int(x) for x in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]


class Desk(Env):
    """Env, plus the line back from the exchange."""
    def __init__(self, dut):
        super().__init__(dut)
        self.hist = [None]                                   # the exchange's messages, number 1 first
        self.ref, self.seq = 1, 1

    async def begin(self, cfg, pos_en=1, first=1):
        self.hist = [None] * first
        self.ref, self.seq = 1, 1
        await self.start(cfg)
        self.dut.cfg_pos_en.value = pos_en
        if first != 1:                                       # taken over in a reset
            self.dut.cfg_ox_first.value = first
            self.dut.rst.value = 1
            for _ in range(4):
                await RisingEdge(self.dut.clk)
            assert int(self.dut.ox_next.value) == first          # a host that resets twice in a row reads it here
            self.dut.rst.value = 0
            while not int(self.dut.o_ready.value) or int(self.dut.rst.value):
                await RisingEdge(self.dut.clk)
            for _ in range(20):
                await RisingEdge(self.dut.clk)
            await self.set_rtc()

    async def trigger(self, sym=0, lvl=10):
        """One rise of the trigger.  Returns 0 (an order) or the reason of the refusal, as the model says."""
        m, r = self.model, self.ref
        self.ref += 1
        n = (len(m.orders_tx), len(m.rejects))
        for msg in (add(r, I.SIDE_S, 5, sym, lvl, self.cfg), I.pack_delete(r)):
            await self.send_frame(I.build_frame([msg], self.cfg, self.seq), gap=3)
            self.seq += 1
        await self.drain()
        assert len(m.orders_tx) - n[0] + len(m.rejects) - n[1] == 1
        return m.rejects[-1][1] if len(m.rejects) > n[1] else 0

    async def ox(self, f, bad=False, gap=0):
        d = self.dut
        for i in range(0, len(f), 8):
            b, last = f[i:i + 8], i + 8 >= len(f)
            d.ox_tdata.value, d.ox_tkeep.value, d.ox_tvalid.value = int.from_bytes(b, "little"), (1 << len(b)) - 1, 1
            d.ox_tlast.value, d.ox_tuser.value = int(last), int(bad and last)
            await RisingEdge(d.clk)
        d.ox_tvalid.value = d.ox_tlast.value = d.ox_tuser.value = 0
        for _ in range(gap):
            await RisingEdge(d.clk)

    async def packet(self, a, b, bad=False, gap=40):
        await self.ox(X.frame(X.data(a, self.hist[a:b]), self.cfg), bad, gap)

    async def say(self, *msgs, release=(), gap=40):
        """The exchange says this, everything arrives, and the model's exposure goes down by `release` = (stock, shares) ..."""
        a = len(self.hist)
        self.hist += msgs
        await self.packet(a, a + len(msgs), gap=gap)
        for s, n in release:
            self.model.exposure[s] -= n
        self.exposure()

    def exposure(self):
        got = [int(self.dut.u_book.exposure[i].value) for i in range(I.N_SYM)]
        assert got == self.model.exposure, f"exposure: rtl={got} model={self.model.exposure}"
        return got

    def tok(self, n):
        return X.token(self.cfg.tok_prefix, n)

    def books(self):
        d = self.dut
        w = lambda s: [int(s.value) >> (32 * i) & 0xFFFFFFFF for i in range(I.N_SYM)]
        return w(d.pos_shares), w(d.pos_open), int(d.pos_err.value)

    def counters(self):
        return {k: int(getattr(self.dut, "cnt_ox_" + k).value) for k in ("pkt", "ahead", "bad", "msg", "unk", "rej", "brk")}


def at(**kw):
    out = [0] * I.N_SYM
    for k, v in kw.items():
        out[int(k[1:])] = v
    return out


FULL = I.RJ_EXPOSURE


@cocotb.test()
async def test_limit_comes_back(dut):
    """Room for three orders.  A cancel, a refusal and a dead order give their shares back, to the share; a fill does not; another stock's answers do not."""
    e = Desk(dut)
    await e.begin(I.Cfg(qty=100, max_exp=300))
    T, S = e.tok, 1
    assert [await e.trigger(S) for _ in range(4)] == [0, 0, 0, FULL]                        # orders 1..3
    assert e.books() == (at(), at(s1=300), 0)
    await e.say(*[X.accepted(T(i), 100) for i in (1, 2, 3)])
    assert await e.trigger(S) == FULL
    await e.say(X.executed(T(1), 100))
    assert await e.trigger(S) == FULL and e.books() == (at(s1=100), at(s1=200), 0)          # a fill is a position: as much exposure as before
    await e.say(X.canceled(T(2), 99), release=[(S, 99)])
    assert await e.trigger(S) == FULL                                                       # one share short
    await e.say(X.canceled(T(2), 1), release=[(S, 1)])
    assert [await e.trigger(S) for _ in range(2)] == [0, FULL]                              # order 4
    await e.say(X.rejected(T(4)), release=[(S, 100)])
    assert [await e.trigger(S) for _ in range(2)] == [0, FULL]                              # order 5
    await e.say(X.accepted(T(5), 100, state=b"D"), release=[(S, 100)])
    assert [await e.trigger(S) for _ in range(2)] == [0, FULL]                              # order 6
    await e.say(X.accepted(T(6), 40), X.aiq_canceled(T(3), 40), release=[(S, 60), (S, 40)])  # accepted with fewer shares, and 40 taken off order 3
    assert [await e.trigger(S) for _ in range(2)] == [0, FULL]                              # order 7
    assert await e.trigger(2) == 0                                                          # order 8, another stock
    await e.say(X.canceled(T(8), 100), release=[(2, 100)])
    assert await e.trigger(S) == FULL
    await e.say(X.executed(T(3), 60), X.executed_ref(T(6), 40), X.executed(T(7), 100))
    assert await e.trigger(S) == FULL and e.books() == (at(s1=300), at(), 0)                # everything filled: 300 shares, and the limit is 300
    c = e.counters()
    assert c == dict(pkt=9, ahead=0, bad=0, msg=14, unk=0, rej=1, brk=0), c
    e.check()                                                                               # every order bit-exact, every refusal, the latencies


@cocotb.test()
async def test_switched_off(dut):
    """cfg_pos_en = 0: position and open shares are kept, and the gate counts the shares sent, as before."""
    e = Desk(dut)
    await e.begin(I.Cfg(qty=100, max_exp=300), pos_en=0)
    assert [await e.trigger(3) for _ in range(4)] == [0, 0, 0, FULL]
    await e.say(X.canceled(e.tok(1), 100), X.rejected(e.tok(2)), X.executed(e.tok(3), 70))
    assert await e.trigger(3) == FULL and e.books() == (at(s3=70), at(s3=30), 0)
    await e.change(clear=[3])
    assert await e.trigger(3) == 0
    e.check()


@cocotb.test()
async def test_lost_answers(dut):
    """A lost or damaged packet: nothing behind it is used, `ox_gap` and `ox_next` tell the host from where to ask, the limit stays used up; sent again, everything comes in once."""
    e = Desk(dut)
    await e.begin(I.Cfg(qty=100, max_exp=300), first=1000)
    d = dut
    assert [await e.trigger(0) for _ in range(4)] == [0, 0, 0, FULL]
    e.hist += [X.canceled(e.tok(1), 100), X.canceled(e.tok(2), 100), X.executed(e.tok(3), 100)]
    assert int(d.ox_next.value) == 1000
    await e.packet(1000, 1001, bad=True)
    await e.packet(1001, 1002)
    await e.packet(1002, 1003)
    e.exposure()
    assert (int(d.ox_next.value), int(d.ox_gap.value)) == (1000, 1) and e.books() == (at(), at(s0=300), 0)
    assert await e.trigger(0) == FULL
    await e.packet(1000, 1003)
    await e.packet(1000, 1002)                               # twice
    e.model.exposure[0] -= 200
    e.exposure()
    assert (int(d.ox_next.value), int(d.ox_gap.value)) == (1003, 0) and e.books() == (at(s0=100), at(), 0)
    assert [await e.trigger(0) for _ in range(3)] == [0, 0, FULL]
    assert e.counters() == dict(pkt=2, ahead=2, bad=1, msg=3, unk=0, rej=0, brk=0)


@cocotb.test()
async def test_clear_and_old_orders(dut):
    """The host clears the exposure: orders from before are not in the new count, and their shares must not come off it.  The clear comes in every cycle around the release."""
    e = Desk(dut)
    await e.begin(I.Cfg(qty=100, max_exp=300))
    n = 0
    for delay in range(0, 26):
        assert [await e.trigger(4) for _ in range(2)] == [0, 0]                             # orders n + 1, n + 2
        a = len(e.hist)
        e.hist.append(X.canceled(e.tok(n + 1), 100))
        send = cocotb.start_soon(e.packet(a, a + 1))
        for _ in range(delay):
            await RisingEdge(dut.clk)
        dut.risk_exp_clr.value = 1 << 4
        e.model.clear_exposure(4)
        await send
        dut.risk_exp_clr.value = 0
        for _ in range(8):
            await RisingEdge(dut.clk)
        e.exposure()
        assert [await e.trigger(4) for _ in range(4)] == [0, 0, 0, FULL]                    # all of the room, and no more than that
        await e.say(X.canceled(e.tok(n + 2), 100))                                          # from before the clear: gives nothing back
        assert await e.trigger(4) == FULL
        await e.say(*[X.canceled(e.tok(n + i), 100) for i in (3, 4, 5)], release=[(4, 300)])
        n += 5
    assert e.books() == (at(), at(), 0)
    e.check()


@cocotb.test()
async def test_order_while_shares_come_back(dut):
    """An order is decided in every cycle around the one in which shares of the same stock, or of another one, come off the exposure.  Both have to count, also in the same cycle."""
    e = Desk(dut)
    cfg = I.Cfg(qty=100, max_exp=1_000_000)
    await e.begin(cfg)
    together = {True: 0, False: 0}

    async def watch(s):
        b = dut.u_book
        while True:
            await RisingEdge(dut.clk_core if ASYNC else dut.clk)
            if int(b.rl_v.value) and int(b.ord_valid.value):
                assert int(b.ord_sym.value) == s
                together[int(b.rl_sym.value) == s] += 1
    n = {}                                                                                  # stock -> number of its last order
    for s in (2, 5):
        assert await e.trigger(s) == 0
        n[s] = len(e.orders)
    for s, back in ((2, 2), (2, 5)):
        w = cocotb.start_soon(watch(s))
        for offset in [*range(-14, 15)] * 6:                                                # two clocks: one sweep can step over the cycle
            if offset == -14 and together[back == s]:
                break
            a = len(e.hist)
            e.hist.append(X.canceled(e.tok(n[back]), 1))                                    # one share at a time: an order has 100
            for _ in range(max(0, -offset)):
                await RisingEdge(dut.clk)

            async def answer(wait):
                for _ in range(wait):
                    await RisingEdge(dut.clk)
                await e.packet(a, a + 1)
            t = cocotb.start_soon(answer(max(0, offset)))
            for _ in range(max(0, -offset)):
                await RisingEdge(dut.clk)
            assert await e.trigger(s) == 0
            await t
            e.model.exposure[back] -= 1
            e.exposure()
        w.cancel()
    dut._log.info(f"shares back in the cycle of an order: {together[True]} times of the same stock, {together[False]} of another one")
    assert together[True] and together[False]
    e.check()


@cocotb.test()
async def test_foreign_and_broken(dut):
    e = Desk(dut)
    await e.begin(I.Cfg(qty=100, max_exp=300))
    assert [await e.trigger(5) for _ in range(2)] == [0, 0]
    await e.say(X.canceled(b"OTHER " + b"%08X" % 1, 100), X.executed(X.token(b"ZZZZZZ", 2), 100), X.canceled(e.tok(3), 100), X.other("S"))      # not ours, not sent yet
    assert e.books() == (at(), at(s5=200), 0) and e.counters()["unk"] == 3
    await e.say(X.executed(e.tok(1), 100), X.broken(e.tok(1)))
    assert e.books() == (at(s5=100), at(s5=100), 1 << 5) and e.counters()["brk"] == 1       # the message has no share count: position and exposure stay too high
    assert [await e.trigger(5) for _ in range(2)] == [0, FULL]
    await e.say(X.executed(e.tok(900), 5))                                                  # ours, but unknown: which stock it was nobody can say
    assert e.books()[2] == (1 << I.N_SYM) - 1
    e.check()


@cocotb.test()
async def test_killed_orders_stay_counted(dut):
    """Orders that the kill switch takes out of the queue are never answered.  They stay in the exposure: too strict, until the host clears it."""
    e = Desk(dut)
    await e.begin(I.Cfg(qty=100, max_exp=1000))
    e.mac = lambda t, inside: False                          # the MAC takes nothing: six orders wait
    for i in range(6):
        for msg in (add(i + 1, I.SIDE_S, 5, 6, 10, e.cfg), I.pack_delete(i + 1)):
            await e.send_frame(I.build_frame([msg], e.cfg, e.seq), gap=3)
            e.seq += 1
    for _ in range(150):
        await RisingEdge(dut.clk)
    dut.risk_kill.value = 1
    for _ in range(100):
        await RisingEdge(dut.clk)
    dut.risk_kill.value = 0
    e.mac = lambda t, inside: True
    await e.drain()
    out = len(e.orders)
    assert sum(e.books()[1]) == 100 * out
    assert int(dut.cnt_kill.value) == 6 - out and out <= 1
    e.exposure()
    assert e.model.exposure[6] == 600
    if out:
        await e.say(X.canceled(e.tok(1), 100), release=[(6, 100)])
    await e.change(clear=[6])
    e.exposure()


@cocotb.test()
async def test_killed_orders_are_not_open(dut):
    """Audit finding 23: frames that wait for the MAC when the kill switch comes never leave.  Behind it only what has left is open, for every stock, and an answer to that is still understood.
    The exposure keeps them all.  With 0 to 8 orders waiting, and twice without a reset in between, so that the numbers go on."""
    e = Desk(dut)
    await e.begin(I.Cfg(qty=100, max_exp=10**6))
    ref, thrown = 1, 0
    for waiting in (0, 1, 2, 3, 5, 8, 1, 8):
        gone = len(e.orders)
        e.mac = lambda t, inside: False
        for i in range(waiting):
            for msg in (add(ref, I.SIDE_S, 5, i % 3 + 2, 10, e.cfg), I.pack_delete(ref)):
                await e.send_frame(I.build_frame([msg], e.cfg, e.seq), gap=3)
                e.seq += 1
            ref += 1
        for _ in range(150):
            await RisingEdge(dut.clk)
        cut = int(dut.dbg_txq_count.value) // 12                                            # frames in the TX FIFO, the one that has begun left out
        dut.risk_kill.value = 1
        for _ in range(30):
            await RisingEdge(dut.clk)
        e.mac = lambda t, inside: True
        for _ in range(120):
            await RisingEdge(dut.clk)
        dut.risk_kill.value = 0
        await e.drain()
        left = e.orders[gone:]
        assert len(left) == min(waiting, 1)                                                 # the one that had begun
        thrown += max(0, cut - 1)
        want = [0] * I.N_SYM
        for f in left:
            want[e.cfg.watch.index(parse_ouch(f)["stock"])] += 100
        assert e.books() == ([0] * I.N_SYM, want, 0), (waiting, e.books())
        for f in left:
            await e.say(X.canceled(parse_ouch(f)["token"], 100), release=[(e.cfg.watch.index(parse_ouch(f)["stock"]), 100)])
        assert e.books() == ([0] * I.N_SYM, [0] * I.N_SYM, 0) and e.counters()["unk"] == 0
    assert thrown >= 8, thrown
    e.exposure()                                                                            # all that never left is still in it
    assert sum(e.model.exposure) == 100 * (0 + 0 + 1 + 2 + 4 + 7 + 0 + 7)
    assert await e.trigger(2) == 0                                                          # and the next order has a number that fits
    await e.say(X.executed(parse_ouch(e.orders[-1])["token"], 100))
    assert e.books() == (at(s2=100), at(), 0)


@cocotb.test()
async def test_fill_from_before_a_reset(dut):
    """Audit finding 24: an order from before a reset is filled behind it.  No position knows it, so all of them get the warning, if the host has only changed the last two characters
    of the prefix.  A cancel, and a fill of somebody else's order, give none."""
    e = Desk(dut)
    old = I.Cfg(qty=100, max_exp=300)
    all_ = (1 << I.N_SYM) - 1
    for what, warn in ((X.canceled, 0), (X.executed, all_), (X.executed_ref, all_), (lambda t, n: X.broken(t), all_), (lambda t, n: X.executed(b"OTHR" + t[4:], n), 0)):
        await e.begin(old)
        assert await e.trigger(1) == 0
        await e.say(X.accepted(e.tok(1), 100))
        said, tok = e.hist, e.tok(1)
        await e.begin(I.Cfg(qty=100, max_exp=300, tok_prefix=old.tok_prefix[:4] + b"02"), first=len(said))
        assert e.books() == (at(), at(), 0) and int(dut.ox_next.value) == 2
        await e.say(what(tok, 100))
        assert e.books() == (at(), at(), warn) and e.counters()["unk"] == 1
        assert await e.trigger(1) == 0
        await e.say(X.executed(e.tok(1), 100))
        assert e.books() == (at(s1=100), at(), warn)


@cocotb.test()
async def test_reset_behind_a_packet(dut):
    """Audit finding 27: a packet with fills has been judged good, and the reset comes before all of them are booked, in every cycle behind its last beat.  The host does what docs/ITCH50.md asks: it notes
    ox_next and pos_shares together, and goes on from there with a new prefix.  Every share is in the position it has noted, or the warning is set behind the reset."""
    e = Desk(dut)
    all_, fills, cfg = (1 << I.N_SYM) - 1, 4, I.Cfg(qty=100, max_exp=300)
    await e.begin(cfg)
    noted = []
    for wait in range(3 * fills + 12):
        assert await e.trigger(1) == 0
        await e.say(X.accepted(e.tok(1), 100))
        start = len(e.hist)
        e.hist += [X.executed(e.tok(1), 10 + i) for i in range(fills)]
        bought = sum(10 + i for i in range(fills))
        await e.packet(start, len(e.hist), gap=wait)
        nxt, (pos, open_, _) = int(dut.ox_next.value), e.books()
        assert nxt in (start, len(e.hist)), (wait, nxt)
        assert nxt == start or (pos, open_) == (at(s1=bought), at(s1=100 - bought)), f"{wait} cycles behind the packet ox_next is {nxt}, and the position is {pos}"
        said = e.hist
        cfg = I.Cfg(qty=100, max_exp=300, tok_prefix=cfg.tok_prefix[:4] + b"%02d" % (wait + 2))
        await e.begin(cfg, first=nxt)
        e.hist = said
        await e.packet(nxt, len(said), gap=60)                                              # what the host has not noted as done, or a heartbeat
        assert int(dut.ox_next.value) == len(said) and not int(dut.ox_gap.value)
        assert e.books() == (at(), at(), all_ if nxt == start else 0), (wait, nxt, e.books())
        noted.append(nxt == len(said))
    assert noted == sorted(noted) and 3 * fills < noted.index(True) < len(noted) - 1, noted
    dut._log.info(f"{fills} fills: ox_next goes up {noted.index(True)} cycles behind the packet")


@cocotb.test()
async def test_wrong_heartbeat(dut):
    """Audit finding 25: a heartbeat with too high a number.  Nothing is lost, and once the next right ones say so, `ox_gap` goes down and can show a real loss again."""
    e = Desk(dut)
    await e.begin(I.Cfg(qty=100, max_exp=300))
    beat = lambda n: X.frame(X.data(n, []), e.cfg)
    assert await e.trigger(0) == 0
    await e.say(X.accepted(e.tok(1), 100))
    for n in (3, 1000, 2**30):
        await e.ox(beat(n), gap=20)
        assert int(dut.ox_gap.value) == 1
        await e.ox(beat(len(e.hist)), gap=20)
        await e.ox(beat(len(e.hist)), gap=20)
        assert int(dut.ox_gap.value) == 0
    e.hist.append(X.executed(e.tok(1), 100))                                                # lost
    await e.ox(beat(len(e.hist)), gap=20)
    assert (int(dut.ox_next.value), int(dut.ox_gap.value)) == (2, 1)
    await e.packet(2, 3)
    assert (int(dut.ox_next.value), int(dut.ox_gap.value)) == (3, 0) and e.books() == (at(s0=100), at(), 0)


@cocotb.test()
async def test_many_clears(dut):
    """Audit finding 22: order 1 stays open while the host clears its stock again and again.  Its cancel never comes off a later count, after 256 clears as little as after 2^13.  Orders of the
    count that runs give their shares back up to clear 8,190.  From 8,191 on none does: the number has stopped, and the gate is too strict, not too loose."""
    e = Desk(dut)
    await e.begin(I.Cfg(qty=100, max_exp=300))
    LAST, done, S = 2**13 - 1, 0, 6
    assert await e.trigger(S) == 0
    number = 1
    rest = [1]                                                                              # orders that rest at the exchange, one from before each stop below

    async def clear(n):
        for _ in range(n):
            for v in (1 << S, 0):
                dut.risk_exp_clr.value = v
                await RisingEdge(dut.clk)
                await RisingEdge(dut.clk)
        for _ in range(8):
            await RisingEdge(dut.clk)
        e.model.clear_exposure(S)
    for stop in (255, 256, 512, LAST - 1, LAST, LAST + 1, LAST + 255, 2 * LAST + 3):
        await clear(stop - done)
        done = stop
        e.exposure()
        await e.say(X.canceled(e.tok(rest[-1]), 40))                                        # nothing has been sent since: the count stays 0 and does not wrap
        assert [await e.trigger(S) for _ in range(4)] == [0, 0, 0, FULL]
        mine = [number + 1, number + 2, number + 3]
        number += 3
        await e.say(*[X.canceled(e.tok(n), 10) for n in rest])                              # from before the clear
        assert await e.trigger(S) == FULL
        await e.say(X.canceled(e.tok(mine[0]), 100), release=[(S, 100)] if done < LAST else [])
        if done < LAST:
            assert await e.trigger(S) == 0
            number += 1
        assert await e.trigger(S) == FULL
        rest = [mine[1]]
    e.check()


class Exchange:
    """Answers every order some time later: accepted in full, in part or dead, or refused; then fills and cancels until nothing is left.  Packets are lost, damaged, repeated."""
    def __init__(self, desk, rng):
        self.e, self.r, self.seen, self.todo, self.now = desk, rng, 0, [], 0
        self.pos, self.live, self.sym = [0] * I.N_SYM, {}, {}
        self.decided, self.epoch, self.truth = [], [0] * I.N_SYM, [0] * I.N_SYM
        self.cursor, self.lost, self.again, self.stop, self.slack = 1, 0, 0, False, 0

    # ---- the truth about the gate
    async def watch(self):
        d, late = self.e.dut, []
        clk = d.clk_core if ASYNC else d.clk
        while True:
            await RisingEdge(clk)
            for s, clear, qty in late:                       # what this edge's predecessor did to the counters
                if clear:
                    self.epoch[s] += 1
                    self.truth[s] = 0
                if qty:
                    self.decided.append((s, self.epoch[s]))
                    self.truth[s] += qty
            late = []
            for s in range(I.N_SYM):
                x = int(d.u_book.exposure[s].value)
                assert self.truth[s] <= x <= self.e.cfg.max_exp, f"stock {s}: exposure {x}, but {self.truth[s]} shares are at risk"
                self.slack += x > self.truth[s]
            clr = int(d.u_book.exp_clr.value) & ~int(d.u_book.exp_clr_q.value)
            fire = int(d.u_book.ord_valid.value)
            sym = int(d.u_book.ord_sym.value) if fire else -1
            for s in range(I.N_SYM):
                if clr >> s & 1 or sym == s:
                    late.append((s, clr >> s & 1, self.e.cfg.qty if sym == s else 0))

    def free(self, n, shares):
        """The exchange takes shares off order n: from now on they are not at risk."""
        s, ep = self.decided[n - 1]
        assert s == self.sym[n]
        self.live[n] -= shares
        if ep == self.epoch[s]:
            self.truth[s] -= shares

    # ---- the exchange
    def step(self):
        e, r = self.e, self.r
        while self.seen < len(e.orders):
            o = parse_ouch(e.orders[self.seen])
            self.seen += 1
            n = int(o["token"][6:], 16)
            assert n == self.seen and o["shares"] == e.cfg.qty
            self.sym[n], self.live[n] = e.cfg.watch.index(o["stock"]), o["shares"]
            self.todo.append((self.now + r.choice((0, 5, r.randrange(400))), n, "enter"))
        for item in sorted(t for t in self.todo if t[0] <= self.now):
            self.todo.remove(item)
            _, n, what = item
            tok, live = e.tok(n), self.live[n]
            if what == "enter":
                x = r.random()
                if x < 0.15:
                    self.free(n, live); e.hist.append(X.rejected(tok)); continue
                if x < 0.25:
                    self.free(n, live); e.hist.append(X.accepted(tok, live, state=b"D")); continue
                if x < 0.35:
                    self.free(n, r.randrange(1, live))
                e.hist.append(X.accepted(tok, self.live[n]))
            else:
                k = live if r.random() < 0.5 else r.randrange(1, live + 1)
                if r.random() < 0.35:
                    self.live[n] -= k
                    self.pos[self.sym[n]] += k
                    e.hist.append(r.choice((X.executed, X.executed_ref))(tok, k))
                else:
                    self.free(n, k)
                    e.hist.append(r.choice((X.canceled, X.aiq_canceled))(tok, k))
            if r.random() < 0.1:
                e.hist.append(X.other(r.choice("SPITM")))
            if self.live[n]:
                self.todo.append((self.now + r.randrange(300), n, "live"))

    async def clock(self):
        while True:
            await RisingEdge(self.e.dut.clk)
            self.now += 1
            self.step()

    async def line(self):
        e, r, d = self.e, self.r, self.e.dut
        while True:
            n, end = int(d.ox_next.value), len(e.hist)
            if n < self.cursor and (int(d.ox_gap.value) or r.random() < 0.05):
                a = n                                        # the host asks for what is missing
                self.again += 1
            elif self.cursor < end:
                a = self.cursor
            elif r.random() < 0.1:
                a = r.randrange(max(1, end - 5), end + 1)    # a repeat, or a heartbeat
            else:
                await RisingEdge(d.clk)
                continue
            b = min(end, a + r.choice((1, 1, 2, 4, 20)))
            self.cursor = max(self.cursor, b)
            x = r.random()
            if x < 0.1:
                self.lost += 1
                await RisingEdge(d.clk)
            else:
                await e.packet(a, b, bad=x < 0.17, gap=r.choice((0, 0, 1, 20)))


@cocotb.test()
async def test_random_exchange(dut):
    e = Desk(dut)
    for seed in SEEDS:
        r = random.Random(seed)
        cfg = I.Cfg(qty=r.choice((1, 100, 999_999, 300)) if seed != SEEDS[0] else 100)
        cfg.max_exp = cfg.qty * r.choice((2, 3, 5)) + r.randrange(cfg.qty)
        if cfg.qty == 1:
            cfg.qty = 2                                      # an order can be cancelled in parts
            cfg.max_exp = 7
        await e.begin(cfg)
        x = Exchange(e, r)
        tasks = [cocotb.start_soon(c) for c in (x.watch(), x.clock(), x.line())]
        clears = 0
        for i in range(500):
            msgs = []
            for _ in range(r.choice((1, 1, 2, 5, 12))):
                s = r.choice((0, 0, 1, r.randrange(I.N_SYM)))
                msgs += [add(e.ref, I.SIDE_S, 5, s, 10, cfg), I.pack_delete(e.ref)]
                e.ref += 1
            await e.send_frame(I.build_frame(msgs, cfg, e.seq), gap=r.choice((0, 0, 3, 30, 200)))
            e.seq += len(msgs)
            if r.random() < 0.03:
                clears += 1
                dut.risk_exp_clr.value = r.getrandbits(I.N_SYM)
                for _ in range(8):
                    await RisingEdge(dut.clk)
                dut.risk_exp_clr.value = 0
        await e.drain()
        for _ in range(60000):
            await RisingEdge(dut.clk)
            if not x.todo and x.seen == len(e.orders) and int(dut.ox_next.value) == len(e.hist):
                break
        else:
            raise AssertionError("the exchange does not come to an end")
        for _ in range(100 + 4 * 70):
            await RisingEdge(dut.clk)
        for t in tasks:
            t.cancel()
        dut.ox_tvalid.value = 0
        n, sent, c = len(e.orders), [0] * I.N_SYM, e.counters()
        for s in x.sym.values():
            sent[s] += cfg.qty
        assert int(dut.cnt_ovf.value) == 0 and int(dut.cnt_ord.value) == n == len(x.decided)
        assert [int(dut.u_book.exposure[s].value) for s in range(I.N_SYM)] == x.truth
        assert e.books() == ([p for p in x.pos], [0] * I.N_SYM, 0) and not any(x.live.values())
        assert c["msg"] == len(e.hist) - 1 and c["unk"] == c["brk"] == 0
        assert max(sent) > 3 * cfg.max_exp and int(dut.cnt_rej.value) > 50 and c["ahead"] > 5 and c["bad"] > 5 and clears > 3 and x.slack
        assert [t for t in map(lambda f: parse_ouch(f)["token"], e.orders)] == [e.tok(i + 1) for i in range(n)]
        dut._log.info(f"seed {seed}: {n} orders ({cfg.qty} shares, limit {cfg.max_exp}), {int(dut.cnt_rej.value)} refused by the gate, {len(e.hist) - 1} answers, "
                      f"{x.lost} packets lost, {c['bad']} damaged, {c['ahead']} behind a gap, {x.again} requests, {clears} clears, position {sum(x.pos)}")


@cocotb.test()
async def test_latency_with_answers(dut):
    """Answers at line rate without a pause while orders are made: the orders are the same, byte for byte, and as fast.  On one clock: four cycles for each one that finds the
    transmitter idle."""
    e = Desk(dut)
    cfg = I.Cfg(qty=100, max_exp=(1 << 32) - 1)
    await e.begin(cfg)
    stop, packets = [False], [0]

    async def flood():
        i = 0
        while not stop[0]:                                   # orders nobody has sent, foreign ones, and other messages
            ms = [X.rejected(e.tok(0x7000_0000 + i + k)) if k % 3 else X.canceled(b"OTHERS%08d" % k, 5) for k in range(48)]
            a = len(e.hist)
            e.hist += ms
            await e.packet(a, a + len(ms), gap=0)
            packets[0] += 1
            i += 48
    t = cocotb.start_soon(flood())
    r = random.Random(5)
    for i in range(150):
        await e.trigger(r.randrange(I.N_SYM))
        for _ in range(r.randrange(12)):
            await RisingEdge(dut.clk)
    stop[0] = True
    await t
    for _ in range(300):
        await RisingEdge(dut.clk)
    e.check()
    e.exposure()
    c = e.counters()
    assert len(e.orders) == 150 and packets[0] > 20 and c["bad"] == c["ahead"] == 0 and c["unk"] == packets[0] * 48 == c["msg"]
    cycles = {round(v / 2 ** (P.TS_W - 32) * 1000 / PERIOD_PS) for v in e.lats}
    dut._log.info(f"tick-to-trade with {packets[0]} packets of answers behind each other: {sorted(cycles)} cycles")
    if not ASYNC:
        assert cycles == {P.TTT}
