"""cocotb testbench for mdp_itch_book on its own: one message offered in EVERY cycle.

The wire cannot do this (the shortest message block is 14 bytes, 1.75 beats), so the pipeline tests never put two
dependent messages in neighbouring slots for long.  Here the input is driven directly, from very few orders, levels and
symbols, so that nearly every message depends on the ones just in front of it.

Checked against model/itch50.py: top of book, drop reasons, risk rejects, orders and which stocks trade, each in its exact cycle:
  accept + 3 for a drop / ignored message or a change of the trading state, + 4 for an update, + 5 for a replace.  A replace whose new order cannot be stored is both:
  the drop at + 3, and the update without the old order at + 4.  A message is accepted in every cycle except the one after a
  replace.  Any stall anywhere fails the test.
"""
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "model"))
import itch50 as I  # noqa: E402

S, B = I.SIDE_S, I.SIDE_B


def trading_bits(model):
    return sum(t << i for i, t in enumerate(model.trading))


def two_slots(m):
    """A replace takes two slots; a U with a wrong length is dropped and takes one."""
    return m[0] == ord("U") and len(m) == 35


def two_steps(m, dropped):
    """The book is written a second time, one cycle later: a replace whose new order could be stored."""
    return two_slots(m) and not dropped


SEEDS = [int(s) for s in os.environ.get("ITCH_SEEDS", "1,2,3").split(",")]
N_MSG = int(os.environ.get("BOOK_MSGS", "6000"))
WALK = 2 * I.N_SYM * 64 + 10                              # cycles until a changed threshold or collar is in force (docs/ITCH50.md)

# forwarding paths and cache moves; every one has to be exercised (names of 1-bit signals in the RTL, see cover())
COVER = {}


def cover(d):
    """One dict of path name -> hit in this cycle."""
    def g(n):                                              # a level entry that was never used compares as X: not a hit
        v = getattr(d, n).value
        return int(v) if v.is_resolvable else 0

    out = {}
    if g("dx_v") and not g("dx_ph"):
        fa, fw, fl = g("f_a"), g("f_w"), g("f_l")
        out["order d=1"] = fa
        out["order d=2"] = fw and not fa
        out["order d=2, an old order that went alone"] = fw and not fa and g("drop_valid")      # applied and reported: only such a replace
        out["order d=3"] = fl and not fw and not fa
    if g("dx_v") and (g("dx_ph") or g("is_a") or g("is_f")):   # a new order looks for a place; full before = in the RAM, or after the older steps
        full = (1 << I.N_WAY) - 1
        ram, old, now = g("q_vld") == full, g("u0") == full, g("u1") == full
        out["last place taken d=1"] = g("a_ok") and now and not old
        out["only place freed d=1"] = g("a_ok") and old and not now
        for dist, hit in (("d=2", g("s_w")), ("d=3", g("s_l") and not g("s_w"))):
            out["last place taken " + dist] = hit and old and not ram
            out["only place freed " + dist] = hit and ram and not old
    if g("a_ok"):
        rep = g("t_rep") and not g("a_ph")
        out["level d=1"] = g("f_lvl")
        out["best d=1"] = g("f_sym")
        gone = g("gone")
        out["second d=1"] = gone and g("f_side")
        out["best removed twice in a row"] = gone and g("f_side") and g("w_gone")
        out["replace accepted"] = rep
        out["replace: only the old order goes"] = rep and g("dec_drop")
    if g("w_v"):
        out["second refilled"] = g("up2")
        out["third refilled"] = g("up3")
        out["insert at second"] = g("in2") and not g("w_better")
        out["insert at third"] = g("in3")
        out["insert at fourth"] = g("in4")
        out["fourth refilled"] = g("up4")
        out["third changes size"] = g("eq3") and g("w_new")
        out["second changes size"] = g("eq2")
    return out


class Bench:
    def __init__(self, dut):
        self.d = dut
        self.started = False

    async def start(self, cfg, reset=4):
        d = self.d
        self.cfg = cfg
        self.model = I.Model(cfg)
        if not self.started:
            cocotb.start_soon(Clock(d.clk, 6400, unit="ps").start())
            self.started = True
        d.rst.value = 1
        d.in_valid.value = 0
        d.in_len.value = 0
        d.in_data.value = 0
        d.in_ts.value = 0
        self.prices()
        d.cfg_qty.value = cfg.qty
        d.cfg_en.value = cfg.en
        d.cfg_trading.value = cfg.trading
        d.cfg_sig_en.value = cfg.sig_en
        d.cfg_sig_edge.value = cfg.sig_edge
        d.cfg_max_qty.value = cfg.max_qty
        d.cfg_max_exp.value = cfg.max_exp
        d.cfg_x_guard.value = cfg.x_guard
        d.kill.value = 0
        d.exp_clr.value = 0
        d.rel_valid.value = 0
        d.rel_sym.value = d.rel_ep.value = d.rel_sh.value = 0
        d.cfg_watch.value = sum(int.from_bytes(w, "big") << (64 * i) for i, w in enumerate(cfg.watch))
        for _ in range(reset):
            await RisingEdge(d.clk)
        d.rst.value = 0
        for _ in range(I.N_SET + 3000):
            await RisingEdge(d.clk)
            if int(d.ready.value):
                break
        else:
            raise AssertionError("ready never asserted")
        for _ in range(WALK):                             # threshold and collar table
            await RisingEdge(d.clk)

    def prices(self):
        d, c = self.d, self.cfg
        d.cfg_base_px.value = I.bus(c.base_px)
        d.cfg_buy_px.value = I.bus(c.buy_px)
        d.cfg_col_lo.value = I.bus(c.col_lo)
        d.cfg_col_hi.value = I.bus([min(x, I.OUCH_MAX_PX) for x in I.each(c.col_hi)])     # as mdp_itch_top does it

    async def change(self, **kw):
        """Other thresholds and collars without a reset; returns when they have to be in force."""
        assert set(kw) <= {"buy_px", "col_lo", "col_hi"}
        for k, v in kw.items():
            setattr(self.cfg, k, v)
        self.prices()
        for _ in range(WALK):
            await RisingEdge(self.d.clk)

    def offer(self, msg, ts=0):
        b = msg[:36]
        self.d.in_data.value = int.from_bytes(b + bytes(36 - len(b)), "big")
        self.d.in_len.value = len(msg)
        self.d.in_ts.value = ts
        self.d.in_valid.value = 1

    async def run(self, msgs, idle=0.0, rng=None):
        """Drive the messages, compare every result pulse with the model in value and cycle.  Returns the slots used."""
        d, m, cfg = self.d, self.model, self.cfg
        want = {}                                         # cycle -> list of expected events
        trades, says = trading_bits(m), {}                # the trading state now, and cycle -> the state from then on
        cyc, k, first, last = 0, 0, None, None
        gaps, blocked = 0, 0
        presented = False
        tail = 0
        while tail < 12:
            await RisingEdge(d.clk)                       # values read here are those of the cycle that just ended
            # ---- results of this cycle
            got = []
            if int(d.tob_valid.value):
                got.append(("tob", int(d.tob_sym.value), int(d.tob_bid_vld.value), int(d.tob_bid_px.value),
                            int(d.tob_ask_vld.value), int(d.tob_ask_px.value)))
            if int(d.drop_valid.value):
                got.append(("drop", int(d.drop_reason.value)))
            if int(d.ign_valid.value):
                got.append(("ign",))
            if int(d.rej_valid.value):
                got.append(("rej", int(d.rej_sym.value), int(d.rej_reason.value)))
            if int(d.ord_valid.value):
                got.append(("ord", int(d.ord_sym.value), int(d.ord_base.value) + int(d.ord_lvl.value) * cfg.tick, int(d.ord_qty.value), int(d.ord_ts.value)))
            exp = want.pop(cyc, [])
            assert sorted(got) == sorted(exp), f"cycle {cyc}, around message {k}: rtl={got} model={exp}"
            trades = says.pop(cyc, trades)
            assert int(d.trading.value) == trades, f"cycle {cyc}, around message {k}: trading, rtl={int(d.trading.value):02x} model={trades:02x}"
            for name, hit in cover(d).items():
                COVER[name] = COVER.get(name, 0) + bool(hit)
            # ---- was the message accepted?
            if presented:
                if int(d.in_ready.value):
                    self._expect(want, msgs[k], k, cyc)
                    says[cyc + 3] = trading_bits(m)
                    first = cyc if first is None else first
                    last = cyc
                    k += 1
                    presented = False
                else:
                    blocked += 1
                    assert k and two_slots(msgs[k - 1]), f"stall in front of message {k} without a replace before it"
            # ---- next one
            if not presented:
                if k < len(msgs) and not (idle and rng.random() < idle):
                    self.offer(msgs[k], k)
                    presented = True
                else:
                    d.in_valid.value = 0
                    gaps += k < len(msgs)
            tail = tail + 1 if k == len(msgs) else 0
            cyc += 1
        assert not want, f"results missing: {want}"
        if not idle:
            reps = sum(map(two_slots, msgs[:-1]))
            assert last - first + 1 == len(msgs) + reps, "a slot was lost"
            assert blocked == reps
        return last - first + 1

    def _expect(self, want, msg, k, cyc):
        """Run the model on the message accepted in cycle `cyc` and note which pulses have to appear, and when."""
        m, cfg = self.model, self.cfg
        n = (len(m.tobs), len(m.drops), len(m.rejects), len(m.orders_tx), m.st["ignored"])
        m.emitted.append(msg)
        m._message(msg)
        done = cyc + 4 + two_steps(msg, len(m.drops) > n[1])
        ev = lambda c, e: want.setdefault(c, []).append(e)
        for t in m.tobs[n[0]:]:
            ev(done, ("tob", t.sym, t.bid_vld, t.bid_px, t.ask_vld, t.ask_px))
        for r in m.drops[n[1]:]:
            ev(cyc + 3, ("drop", r))
        for s, why in m.rejects[n[2]:]:
            ev(done, ("rej", s, why))
        for f in m.orders_tx[n[3]:]:
            o = f[42:]
            ev(done, ("ord", cfg.watch.index(o[20:28]), I.be(o[28:32]), I.be(o[16:20]), k))
        if m.st["ignored"] != n[4]:
            ev(cyc + 3, ("ign",))


def own_cfg(rng, turn=(20, 30), **kw):
    """A window of its own for every stock: next to that of another stock or overlapping with it, on its price grid or not; anywhere; or so close to 2^32 that
    the upper levels do not exist.  The threshold is at one of the levels `turn`, sometimes between two.  A name may be in the list twice, with two windows."""
    base, buy = [], []
    for i in range(I.N_SYM):
        k = rng.random()
        if i and k < 0.6:
            b = rng.choice(base) + rng.randint(-65, 65) * 100 + rng.choice((0, 0, 1, 50, rng.randrange(100)))
        elif k < 0.9:
            b = rng.randrange(10**8)
        else:
            b = 2**32 - rng.randint(20, 70) * 100 + rng.randrange(100)
        base.append(min(max(b, 0), 2**32 - 1))
        buy.append(min(base[-1] + rng.randint(*turn) * 100 + rng.choice((0, 0, 99)), 2**32 - 1))
    watch = list(I.STOCKS)
    if rng.random() < 0.3:
        watch[I.N_SYM - 1] = watch[0]
    return I.Cfg(base_px=base, buy_px=buy, watch=watch, **kw)


def hot_traffic(rng, cfg, n, sets=2, levels=8, syms=2, base=20, crossed=True, deep=False, halts=0.0):
    """Messages that depend on each other: few sets of the order table (eight references for four places, two pairs with the same key), few
    levels and sizes, few symbols, and a bias towards the order that was used last and towards the best level.  crossed=False keeps bids below asks, so
    that the spread and the microprice signal mean something.  deep=True weakens both biases, so that many levels fill up.  halts: the share of Trading Actions."""
    gm = I.Model(cfg)
    out, prev = [], 1
    refs = [s + k * I.N_SET + t * I.N_KEY for s in range(1, sets + 1) for k, t in ((0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0), (0, 5), (3, 1))]
    own = not isinstance(cfg.base_px, int)

    def px(l, s):                                                # of stock s; with a window per stock sometimes a price of another stock
        if own and rng.random() < 0.06:
            s = rng.randrange(I.N_SYM)
        return cfg.px(s, l) % 2**32
    while len(out) < n:
        if halts and rng.random() < halts:
            out.append(I.gen_halt(rng, cfg, gm.trading, syms=syms))
            gm._message(out[-1])
            continue
        live = list(gm.tbl.values())
        r = rng.random()
        ref = prev if r < (0.15 if deep else 0.45) else (rng.choice(live)[0] if live and r < (0.3 if deep else 0.8) else rng.choice(refs))
        if live and rng.random() < (0.1 if deep else 0.25):                         # the best order of some side
            e = rng.choice(live)
            same = [x for x in live if x[1] == e[1] and x[2] == e[2]]
            ref = (min if e[2] else max)(same, key=lambda x: x[3])[0]
        e = gm._lookup(ref)
        side = e[2] if e else rng.choice((S, B))
        lvl = base + (rng.randrange(levels) if crossed else rng.randrange((levels + 1) // 2) + (side == S) * ((levels + 1) // 2))
        shs = rng.choice((1, 1, 2, 3, 100))
        k = rng.random()
        if (e is None and k < 0.85) or k < 0.08:
            s = rng.randrange(syms)
            m = I.pack_add(ref, side, shs, cfg.watch[s], px(lvl, s), mpid=rng.random() < 0.1)
        elif k < 0.35:
            q = rng.choice((1, e[4], max(e[4] - 1, 1), e[4] + 1)) if e else 1
            m = rng.choice((I.pack_exec(ref, q), I.pack_exec(ref, q, with_price=True, px=px(3, 0)), I.pack_cancel(ref, q)))
        elif k < 0.55:
            m = I.pack_delete(ref)
        elif k < 0.92:
            new = rng.choice(refs)
            m = I.pack_replace(ref, new, shs, px(lvl, e[1] if e else 0))
        elif k < 0.94:
            m = I.pack_other(ord("S"))
        else:                                                    # refused, about an order in the table: must leave no trace, except that a replace removes it
            s = e[1] if e else 0
            m = rng.choice((I.pack_exec(ref, 0), I.pack_replace(ref, ref, 5, px(64, s)), I.pack_add(ref, 0x58, 1, cfg.watch[0], px(1, 0)),
                            I.pack_add(ref, side, 1, cfg.watch[0], px(64, 0)), I.pack_add(ref, side, 0, cfg.watch[0], px(1, 0)),
                            I.pack_add(ref, side, 1, b"NOTHERE ", px(1, 0)), I.pack_add(ref, side, 1, cfg.watch[0], px(1, 0)) + b"\0",
                            I.pack_delete(ref) + b"\0", I.pack_exec(ref, 1)[:-1], I.pack_replace(ref, ref, 5, px(1, s)) + b"\0"))
        prev = I.be(m[19:27]) if two_slots(m) else ref
        gm._message(m)
        out.append(m)
    return out


@cocotb.test()
async def test_hazards_random(dut):
    """Dependent messages in every slot, then the same kind of traffic with random gaps (moves every pair of
    messages to other distances)."""
    b = Bench(dut)
    COVER.clear()
    for seed in SEEDS:
        for idle in (0.0, 0.3):
            rng = random.Random(seed * 10 + bool(idle))
            for part in range(4):
                cfg = I.Cfg(sig_en=part % 2, sig_edge=rng.randint(4, 15), buy_px=1_500_000 + rng.randint(20, 30) * 100,
                            max_exp=rng.choice((100 * 7, 100 * 40 + 99, 0xFFFFFFFF)), qty=100)
                await b.start(cfg)
                n = N_MSG // 4 if not idle else N_MSG // 8
                msgs = hot_traffic(rng, cfg, n, sets=(1, 6, 2, 10)[part], levels=(3, 20, 8, 30)[part], syms=(1, 1, 2, I.N_SYM)[(part + seed) % 4],
                                   crossed=part % 2 == 0, deep=part % 2 == 1)
                used = await b.run(msgs, idle, rng)
                m = b.model
                if not idle:
                    dut._log.info(f"seed {seed}.{part}: {n} messages in {used} slots, {len(m.tobs)} updates, {len(m.drops)} drops, "
                                  f"{len(m.orders_tx)} orders, {len(m.rejects)} risk rejects")
    dut._log.info(f"hazard coverage: {dict(sorted(COVER.items()))}")
    need = 10 * len(SEEDS) * N_MSG // 6000
    low = {k: v for k, v in COVER.items() if v < need}
    assert len(COVER) == 24 and not low, f"paths hardly exercised: {low} of {sorted(COVER)}"


@cocotb.test()
async def test_own_random(dut):
    """Dependent messages in every slot, a window, a threshold and a collar per stock, the guard on in half of the parts."""
    b = Bench(dut)
    seen = dict(orders=0, refused=0, held=0, bad_price=0)
    for seed in SEEDS:
        for part in range(6):
            rng = random.Random(seed * 1000 + part)
            cfg = own_cfg(rng, sig_en=int(part == 5), sig_edge=12, x_guard=int(part % 2 == 0), max_exp=rng.choice((4000, 0xFFFFFFFF)))
            if part > 2:
                cfg.col_lo = [cfg.px(s, rng.randint(0, 24)) % 2**32 for s in range(I.N_SYM)]
                cfg.col_hi = [min(x + rng.randint(0, 20) * 100, 2**32 - 1) for x in cfg.col_lo]
            await b.start(cfg)
            idle = 0.3 if part == 1 else 0.0
            msgs = hot_traffic(rng, cfg, N_MSG // 6, sets=(1, 6, 2, 10, 4, 6)[part], levels=(8, 20, 8, 30, 12, 8)[part], syms=(1, I.N_SYM, 2, I.N_SYM, 3, 2)[part], crossed=part != 5, deep=part % 2 == 1, halts=0.01)
            await b.run(msgs, idle, rng)
            m = b.model
            seen["orders"] += len(m.orders_tx)
            seen["refused"] += len(m.rejects)
            seen["held"] += sum(bool(cfg.x_guard and t.bid_vld and t.ask_vld and t.bid_px >= t.ask_px and t.ask_px <= cfg.buy_px[t.sym]) for t in m.tobs)
            seen["bad_price"] += m.drops.count(4)
    dut._log.info(f"windows per stock: {seen}")
    assert all(v > 20 * len(SEEDS) * N_MSG // 6000 for v in seen.values()), seen


@cocotb.test()
async def test_own_windows(dut):
    """The same price is a level of one stock and none of another; written down by hand.  Stocks 0 and 1 overlap by half a window, stock 2 is half a tick off
    the grid of stock 0, stock 3 ends above 2^32.  Then the name of stock 0 stands in the list again, with another window: the first one counts."""
    b = Bench(dut)
    A, top = 1_500_000, 2**32 - 3000
    base = [A, A + 3200, A + 50, top] + [A] * (I.N_SYM - 4)
    cfg = I.Cfg(base_px=base, buy_px=[A + 1000, A + 3200, A, top - 1] + [0] * (I.N_SYM - 4))
    w, U = cfg.watch, I.pack_replace
    add = lambda ref, s, p: I.pack_add(ref, S, 5, w[s], p)
    # message, its reason if it is dropped, price of the order that it makes
    steps = [(add(1, 0, A + 4000), 0, None), (add(2, 1, A + 4000), 0, None),            # level 40 of stock 0, 8 of stock 1
             (add(3, 1, A), 4, None), (add(4, 0, A + 6400), 4, None),                   # only the other one has it
             (U(2, 5, 5, A + 3200), 0, A + 3200),                                       # level 0 of stock 1
             (U(1, 6, 5, A + 6400), 4, None),                                           # a level of stock 1, but order 1 was of stock 0
             (U(77, 78, 5, A), 8, None), (U(77, 78, 5, 3), 8, None), (U(77, 78, 0, A), 8, None), (U(77, 77, 0, 3), 8, None),       # an unknown order has no window: always reason 8
             (U(5, 7, 0, 3), 4, None),                                                  # the price is looked at before the size
             (add(8, 0, A + 1000), 0, A + 1000), (add(9, 1, A + 3300), 0, None),
             (add(10, 2, A + 100), 4, None), (add(10, 2, A + 50), 0, None), (add(11, 2, A + 6350), 0, None), (add(12, 2, A + 6450), 4, None),
             (add(13, 3, 2**32 - 100), 0, None), (add(14, 3, 0), 4, None), (add(14, 3, 100), 4, None), (add(14, 3, top), 0, None), (add(15, 3, A), 4, None)]
    for idle in (0.0, 0.6):
        await b.start(cfg)
        await b.run([m for m, _, _ in steps], idle, random.Random(5))
        assert b.model.drops == [r for _, r, _ in steps if r]
        assert [I.be(f[70:74]) for f in b.model.orders_tx] == [p for _, _, p in steps if p]
    twice = I.Cfg(base_px=[A, A + 3200, A + 6400, A] + [A] * (I.N_SYM - 4), buy_px=[A + 500, 0, A + 9000, 0] + [0] * (I.N_SYM - 4), watch=[w[0], w[1], w[0], *w[3:]])
    await b.start(twice)
    await b.run([add(1, 0, A + 6400), add(1, 0, A + 6000), add(2, 0, A + 600), add(3, 0, A + 500), U(3, 4, 5, A + 6400)])
    assert b.model.drops == [4, 4] and [I.be(f[70:74]) for f in b.model.orders_tx] == [A + 500] and {t.sym for t in b.model.tobs} == {0}


@cocotb.test()
async def test_own_limits(dut):
    """Threshold and collar of every stock at every level: an offer alone in the book fires if it is at the threshold of its stock or below, and is refused
    outside its collar.  The settings change without a reset, and have to be in force after the time that docs/ITCH50.md gives."""
    b = Bench(dut)
    rng = random.Random(17)
    cfg = own_cfg(rng)
    cfg.base_px = [min(x, 2**32 - 6400) for x in cfg.base_px]                         # every level exists
    cfg.watch = list(I.STOCKS)
    await b.start(cfg)
    fired = refused = 0
    for _ in range(5):
        pick = lambda: [max(0, min(2**32 - 1, x + rng.randint(-1, 64) * 100 + rng.choice((-1, 0, 0, 1)))) for x in cfg.base_px]
        await b.change(buy_px=pick(), col_lo=pick(), col_hi=pick())
        n = len(b.model.orders_tx), len(b.model.rejects)
        want, no, msgs = [], [], []
        for l in range(64):
            for s in range(I.N_SYM):
                p = cfg.base_px[s] + l * 100
                msgs += [I.pack_add(1 + s, S, 5, cfg.watch[s], p), I.pack_delete(1 + s)]
                if p <= cfg.buy_px[s]:
                    (want if cfg.col_lo[s] <= p <= min(cfg.col_hi[s], 1_999_999_900) else no).append((s, p))
        await b.run(msgs)
        assert [(cfg.watch.index(f[62:70]), I.be(f[70:74])) for f in b.model.orders_tx[n[0]:]] == want
        assert b.model.rejects[n[1]:] == [(s, I.RJ_COLLAR) for s, _ in no]
        fired, refused = fired + len(want), refused + len(no)
    assert fired > 50 and refused > 50, (fired, refused)


@cocotb.test()
async def test_guard(dut):
    """cfg_x_guard: no order while the stock's own best bid is at its best ask or above it.  Written down by hand, with the guard and without it."""
    b = Bench(dut)
    A = 1_500_000
    w = I.STOCKS
    add = lambda ref, side, l, s=0: I.pack_add(ref, side, 5, w[s], A + l * 100)
    # message, level of its order with the guard, and without it.  Threshold: level 25
    steps = [(add(1, B, 20), None, None),
             (add(2, S, 15), None, 15),                                  # crossed by 5 levels
             (I.pack_delete(1), 15, None),                               # nothing crosses any more: the trigger was not used up
             (I.pack_delete(2), None, None),
             (add(3, B, 10), None, None),
             (add(4, S, 10), None, 10),                                  # locked
             (add(5, S, 10), None, None),
             (I.pack_replace(3, 6, 5, A + 900), 10, None),               # one level apart
             (add(7, B, 63), None, None),                                # crossed by the whole window
             (I.pack_cancel(7, 4), None, None),
             (add(8, S, 5, 1), 5, 5),                                    # another stock, which has no bid at all
             (I.pack_exec(7, 1), 10, None),                              # uncrossed again: a new order, as after a halt
             (add(9, B, 0), None, None),
             (add(10, S, 0), None, None),                                # locked at the lowest level; without the guard the trigger is still used up
             (add(11, B, 0, 1), None, None)]
    for guard in (1, 0):
        for idle in (0.0, 0.6):
            await b.start(I.Cfg(x_guard=guard))
            await b.run([s[0] for s in steps], idle, random.Random(3))
            got = [(I.be(f[70:74]) - A) // 100 for f in b.model.orders_tx]
            assert got == [s[2 - guard] for s in steps if s[2 - guard] is not None] and not b.model.rejects, (guard, got)
    # the guard goes before the limits: a book that is held back is not reported as refused, and uses up no exposure
    await b.start(I.Cfg(x_guard=1, max_exp=100))
    await b.run([m for _ in range(4) for m in (add(1, B, 20), add(2, S, 15), I.pack_delete(2), I.pack_delete(1))] + [add(3, S, 15), I.pack_delete(3), add(4, S, 15)])
    assert len(b.model.orders_tx) == 1 and b.model.rejects == [(0, I.RJ_EXPOSURE)]


@cocotb.test()
async def test_replace_not_stored(dut):
    """The exchange has cancelled the old order of a replace, whatever this design can do with the new one.  So the old order goes even if the new one
    cannot be stored (docs/AUDIT.md, finding 7): every reason, with nothing, a sell order above or one below the threshold behind
    the order that goes, and every kind of message about the freed place 1 to 4 messages later.  What has to come out is written down here
    by hand, because the model once had the same bug as the RTL; run() compares the RTL with the model, cycle by cycle."""
    b = Bench(dut)
    cfg = I.Cfg(buy_px=1_500_000 + 32 * 100)                                # buy when the best ask is at level 32 or below
    await b.start(cfg)
    w, px = cfg.watch[0], lambda l: cfg.base_px + l * cfg.tick
    new = [(9, 5, px(64), I.R_BAD_PRICE), (9, 5, px(-1), I.R_BAD_PRICE), (9, 5, px(20) + 1, I.R_BAD_PRICE), (9, 0, px(20), I.R_BAD_QTY),
           (500 + I.N_KEY, 5, px(21), I.R_COLLISION), (500, 5, px(21), I.R_DUP_REF)]                     # reference, shares, price
    later = [(I.pack_delete(1), None, None), (I.pack_exec(1, 5), None, None), (I.pack_cancel(1, 5), None, None), (I.pack_replace(1, 2, 5, px(9)), None, None),
             (I.pack_add(1, S, 7, w, px(25)), 1, 25), (I.pack_add(1 + I.N_KEY, S, 7, w, px(25)), 1 + I.N_KEY, 25), (I.pack_add(7, S, 7, w, px(20)), 7, 20),
             (I.pack_replace(500, 1, 5, px(5)), None, None)]                # message, reference and level of the sell order it adds
    msgs, asks, bids, drops, orders = [], [], [], [], []
    low = lambda *l: min((x for x in l if x is not None), default=None)
    for ref, shs, p, why in new:
        for behind in (None, 40, 28):
            for m, added, lvl in later:
                for gap in range(4):
                    msgs += [I.pack_add(500, B, 5, w, px(3))] + ([I.pack_add(501, S, 5, w, px(behind))] if behind else [])
                    msgs += [I.pack_add(1, S, 100, w, px(20)), I.pack_replace(1, ref, shs, p)] + [I.pack_other(ord("S"))] * gap + [m]
                    a = [None] + [behind] * bool(behind) + [20, behind]     # best ask after each of them: 20 is gone after the replace
                    drops.append(why)
                    moved = two_slots(m) and I.be(m[11:19]) == 500          # the buy order moves into the freed place
                    if added or moved:
                        a.append(low(behind, lvl))
                    else:
                        drops.append(I.R_UNK_REF)                           # nothing left to delete, execute, cancel or replace
                    bids += [3] * (len(a) - moved) + [5] * moved
                    # empty the book again
                    msgs += ([I.pack_delete(added)] if added else []) + ([I.pack_delete(501)] if behind else []) + [I.pack_delete(1 if moved else 500)]
                    a += [behind] * bool(added) + [None] * bool(behind)
                    bids += [5 if moved else 3] * (bool(added) + bool(behind)) + [None]
                    a.append(None)
                    orders += [y for x, y in zip([None] + a, a) if y is not None and y <= 32 and not (x is not None and x <= 32)]
                    asks += a
    await b.run(msgs)
    lvl = lambda vld, p: (p - cfg.base_px) // cfg.tick if vld else None
    m = b.model
    assert [lvl(t.ask_vld, t.ask_px) for t in m.tobs] == asks and [lvl(t.bid_vld, t.bid_px) for t in m.tobs] == bids
    assert m.drops == drops and [lvl(1, I.be(f[70:74])) for f in m.orders_tx] == orders and not m.tbl
    dut._log.info(f"{len(new) * 3 * len(later) * 4} replaces that could not be stored: every old order went, {len(orders)} orders sent as by hand")


@cocotb.test()
async def test_set_of_four(dut):
    """Orders whose references share the low 12 bits.  The table had one place for them: the second order was refused, on real messages every third
    one (docs/AUDIT.md, finding 7).  Now it has four, and any four such orders are stored.  Still refused: the fifth, and one with the
    same low 24 bits as a stored one.  Both fit as soon as an order has left, whichever of the four it is, however it leaves and
    if the new one is right behind it.  Expected results by hand: `live` is all there is to know."""
    b = Bench(dut)
    cfg = I.Cfg(buy_px=1_500_000 + 32 * 100)                                # buy when the best ask is at level 32 or below
    await b.start(cfg)
    rng = random.Random(4)
    w, px = cfg.watch[0], lambda l: cfg.base_px + l * cfg.tick
    msgs, asks, drops, orders, live = [], [], [], [], {}

    def step(m, change=None, why=None):                                     # change: {reference: level of its sell order, None = gone}
        msgs.append(m)
        if why:
            drops.append(why)
        if change:
            old = min(live.values(), default=99)
            for r, l in change.items():
                live.pop(r, None) if l is None else live.update({r: l})
            now = min(live.values(), default=99)
            asks.append(None if now == 99 else now)
            if now <= 32 < old:
                orders.append(now)

    leave = {"delete": lambda r, k: (I.pack_delete(r), {r: None}, None),
             "execute": lambda r, k: (I.pack_exec(r, 10), {r: None}, None),
             "cancel more than there is": lambda r, k: (I.pack_cancel(r, 11), {r: None}, None),
             "replace, to another set": lambda r, k: (I.pack_replace(r, r + 1, 10, px(50)), {r: None, r + 1: 50}, None),
             "replace, new price too high": lambda r, k: (I.pack_replace(r, r + 1, 10, px(64)), {r: None}, I.R_BAD_PRICE),
             "replace, inside the set": lambda r, k: (I.pack_replace(r, k, 10, px(30)), {r: None, k: 30}, None)}
    n = 0
    for i in range(4):
        for how, f in leave.items():
            for gap in range(4):
                for same_key in (False, True):                              # the new order has the key of the one that leaves, or a fifth one
                    low = rng.getrandbits(I.ORD_AW - 1) << 1                # (r + 1 is another set)
                    keys = rng.sample(range(1 << I.KEY_W), 5)
                    ref = [rng.getrandbits(40) << (I.ORD_AW + I.KEY_W) | k << I.ORD_AW | low for k in keys]
                    if same_key:
                        ref[4] = ref[i] ^ I.N_KEY << rng.randrange(40)
                    for k in rng.sample(range(4), 4):
                        step(I.pack_add(ref[k], S, 10, w, px(41 + k)), {ref[k]: 41 + k})
                    step(I.pack_add(ref[4], S, 10, w, px(30)), why=I.R_COLLISION)               # no place, or its key is in use
                    if how != "replace, inside the set":                                       # there the new order comes with the message that frees the place
                        step(*f(ref[i], ref[4]))
                        msgs.extend([I.pack_other(ord("S"))] * gap)
                        step(I.pack_add(ref[4], S, 10, w, px(30)), {ref[4]: 30})
                    else:
                        step(*f(ref[i], ref[4]))
                        msgs.extend([I.pack_other(ord("S"))] * gap)
                    step(I.pack_add(ref[4], S, 10, w, px(29)), why=I.R_DUP_REF)
                    for r in rng.sample(list(live), len(live)):                                # every one of them is found again
                        step(I.pack_delete(r), {r: None})
                    n += 1
    await b.run(msgs)
    m = b.model
    assert [(t.ask_px - cfg.base_px) // cfg.tick if t.ask_vld else None for t in m.tobs] == asks
    assert m.drops == drops and [(I.be(f[70:74]) - cfg.base_px) // cfg.tick for f in m.orders_tx] == orders and not m.tbl
    dut._log.info(f"{n} sets filled up, one order each let in when another one left; {len(orders)} orders sent as by hand")


@cocotb.test()
async def test_trading_halt(dut):
    """No order while a stock is halted, paused or only quoted (docs/AUDIT.md, finding 9: the design did not look at these messages, so it sent orders that
    the exchange refuses, and each of them had used up the trigger when trading went on).  One Trading Action at every distance from 1 to 4 messages in
    front of and behind every message that can make an order, for every state before and after.  Expected results by hand."""
    b = Bench(dut)
    cfg = I.Cfg(buy_px=1_500_000 + 32 * 100)                                # buy when the best ask is at level 32 or below
    await b.start(cfg)
    px = lambda l: cfg.base_px + l * cfg.tick
    skip, one, two = I.pack_other(ord("S")), cfg.watch[1], cfg.watch[I.N_SYM - 1]
    # messages before it, and the one that takes the best ask to level 30
    first = {"add": ([], I.pack_add(1, S, 10, one, px(30))),
             "replace, dear to cheap": ([I.pack_add(2, S, 10, one, px(50))], I.pack_replace(2, 1, 10, px(30))),
             "replace, cheap to cheap": ([I.pack_add(2, S, 10, one, px(29))], I.pack_replace(2, 1, 10, px(30)))}
    n = orders = 0
    for t0 in (False, True):
        for t1 in b"THPQ":
            for what, (before, m) in first.items():
                for stock in (one, two):
                    for at in (-4, -3, -2, -1, 1, 2, 3, 4):                 # where the Trading Action is, seen from the message
                        row = [skip] * 9
                        row[4], row[4 + at] = m, I.pack_trading_action(stock, bytes([t1]))
                        done = len(b.model.orders_tx)
                        await b.run([I.pack_trading_action(one, b"T" if t0 else b"H"), I.pack_trading_action(two, b"T")] + before + [skip] * 4 + row)
                        now = t1 == ord("T") if stock == one and at < 0 else t0             # does the stock trade when the message has its turn?
                        if t0 and before and "cheap to cheap" in what:
                            due = [29]                                      # the order has left with the message before, and the condition stays true
                        else:
                            due = [30] if now else []
                        if not now:
                            due.append(30)                                  # held back, and due with the first message after the halt, though it changes no price
                        await b.run([I.pack_trading_action(one, b"T"), I.pack_add(9, B, 5, one, px(3))])
                        sent = [(I.be(f[70:74]) - cfg.base_px) // cfg.tick for f in b.model.orders_tx[done:]]
                        assert sent == due, f"{what}, {'trading' if t0 else 'halted'}, then {chr(t1)} for {stock} at {at}: sent {sent}, due {due}"
                        await b.run([I.pack_delete(1), I.pack_delete(9)])
                        assert not b.model.tbl
                        n, orders = n + 1, orders + len(due)
    dut._log.info(f"{n} cases, {orders} orders sent as by hand")


@cocotb.test()
async def test_trading_action_fields(dut):
    """Only a message of type H, 25 bytes long, with the exact name of a watched stock says anything, and only "T" means trading: all 256 states, every
    single wrong bit in the name of every stock, all types, all lengths from 11 to 36, and the state that the reset takes over.  By hand: `trades`."""
    b = Bench(dut)
    rng = random.Random(8)
    full = I.N_SYM_ALL
    for start in [0, full, full // 3, full - full // 3] + [rng.getrandbits(I.N_SYM) for _ in range(2)]:                                  # (a third: every second one)
        cfg = I.Cfg(trading=start)
        await b.start(cfg)
        assert int(dut.trading.value) == start
        # an order for exactly the stocks that trade
        await b.run([I.pack_add(100 + i, S, 5, w, cfg.base_px) for i, w in enumerate(cfg.watch)])
        assert [cfg.watch.index(f[62:70]) for f in b.model.orders_tx] == [i for i in range(I.N_SYM) if start >> i & 1]
    cfg = I.Cfg(trading=0)
    await b.start(cfg)
    trades = [False] * I.N_SYM

    async def tell(msgs, want):
        await b.run(msgs)
        assert int(dut.trading.value) == sum(t << i for i, t in enumerate(want)) and b.model.trading == want, f"{msgs[0].hex()}: rtl {int(dut.trading.value):02x}, by hand {want}"

    for state in rng.sample(range(256), 256):                               # from trading and from halted
        i, go = rng.randrange(I.N_SYM), I.pack_trading_action
        for before in b"TH":
            await b.run([go(cfg.watch[i], bytes([before]))])
            trades[i] = state == ord("T")
            await tell([go(cfg.watch[i], bytes([state]), rng.randbytes(4), rng.getrandbits(48), rng.getrandbits(16))], trades)
    for before in (True, False):
        trades = [before] * I.N_SYM
        await tell([I.pack_trading_action(w, b"T" if before else b"P") for w in cfg.watch], trades)
        other = b"H" if before else b"T"                                    # everything below would change the state if it counted
        near = []
        for w in cfg.watch:
            near += [I.pack_trading_action((I.be(w) ^ 1 << bit).to_bytes(8, "big"), other) for bit in range(64)]
        m = I.pack_trading_action(cfg.watch[2], other)
        types = [bytes([t]) + m[1:] for t in range(256) if t != ord("H")]
        lengths = [(m + bytes(20))[:n] for n in range(11, 37) if n != 25]
        for part in (near, types, lengths):
            for k in range(0, len(part), 64):
                await tell(part[k:k + 64], trades)
        b.model.drops.clear()
    # a reset right behind the message: what the input register still holds must not count again
    for start, state in ((full, b"H"), (0, b"T")):
        await b.start(I.Cfg(trading=full - start))
        await tell([I.pack_trading_action(w, state) for w in cfg.watch[:-1]] + [I.pack_trading_action(cfg.watch[-1], state)], [state == b"T"] * I.N_SYM)
        await b.start(I.Cfg(trading=start))
        await tell([I.pack_other(ord("S"))], [start == full] * I.N_SYM)
    # one message per cycle, for one stock after the other and for one stock many times
    msgs, trades = [], [True] * I.N_SYM
    await b.run([I.pack_trading_action(w, b"T") for w in cfg.watch])
    for _ in range(400):
        i, t = rng.randrange(I.N_SYM), rng.random() < 0.5
        msgs.append(I.pack_trading_action(cfg.watch[i], b"T" if t else b"H"))
        trades[i] = t
    await tell(msgs, trades)
    # one name on two places of the watchlist: orders go to the first one, the state is that of both
    cfg = I.Cfg(watch=[b"SAME    "] * I.N_SYM)
    await b.start(cfg)
    await tell([I.pack_trading_action(b"SAME    ", b"H")], [False] * I.N_SYM)


@cocotb.test()
async def test_short_reset(dut):
    """A reset of one, two or three cycles that begins 0 to 5 cycles behind the edge that takes a message: nothing of it may be left, whatever it was.  Everything
    after the reset is compared with a model that starts afresh: trading state, order table, trigger, exposure.  (Until 2026-12-25 a Trading Action survived
    a reset of one cycle right behind it, and its state replaced cfg_trading.)  Every case clears the whole order table, so the full size only gets the
    resets of one cycle, the hardest ones."""
    b = Bench(dut)
    full, one = I.N_SYM_ALL, I.Cfg().qty
    cfg = I.Cfg()
    low, high, w = cfg.base_px, cfg.base_px + 63 * cfg.tick, cfg.watch
    book = [I.pack_add(i + 1, S, 5, x, high) for i, x in enumerate(w)]
    again = [I.pack_delete(i) for i in (1, 50, 60)] + [I.pack_add(i + 1, S, 5, x, low) for i, x in enumerate(w)]
    kinds = [(full, I.pack_trading_action(w[0], b"H")), (0, I.pack_trading_action(w[1], b"T")), (full, I.pack_add(50, S, 5, w[0], low)), (full, I.pack_replace(1, 60, 5, low)),
             (full, I.pack_delete(1)), (full, I.pack_exec(1, 2))]
    await b.start(I.Cfg(trading=full, max_exp=one))
    for reset in (1, 2, 3) if I.ORD_AW < 12 else (1,):
        for behind in range(6):
            for start, m in kinds:
                await b.run([I.pack_trading_action(x, b"T" if start else b"H") for x in w] + [I.pack_delete(i + 1) for i in range(I.N_SYM)] + book)
                b.offer(m)
                await RisingEdge(dut.clk)
                dut.in_valid.value = 0
                for _ in range(behind):
                    await RisingEdge(dut.clk)
                await b.start(I.Cfg(trading=start, max_exp=one), reset)
                assert int(dut.trading.value) == start, f"{reset} cycles of reset, {behind} cycles behind {chr(m[0])}: trading {int(dut.trading.value):02x} instead of {start:02x}"
                await b.run(again)
                assert len(b.model.orders_tx) == (I.N_SYM if start else 0)


@cocotb.test()
async def test_halts_random(dut):
    """Dependent messages in every slot with Trading Actions among them, few and many, with and without gaps.  Every distance between a Trading Action and an
    order, or a condition that would have been an order without the halt, has to occur."""
    b = Bench(dut)
    near = {}
    for seed in SEEDS:
        for part in range(4):
            rng = random.Random(seed * 100 + part)
            cfg = I.Cfg(sig_en=part % 2, sig_edge=rng.randint(8, 15), buy_px=1_500_000 + rng.randint(20, 30) * 100, max_exp=rng.choice((4000, 0xFFFFFFFF)),
                        trading=rng.getrandbits(I.N_SYM))
            await b.start(cfg)
            msgs = hot_traffic(rng, cfg, N_MSG // 4, sets=(1, 6, 2, 10)[part], levels=(3, 20, 8, 30)[part], syms=(1, 2)[seed % 2], crossed=part % 2 == 0,
                               halts=(0.02, 0.1, 0.3, 0.5)[(part + seed) % 4])
            idle = (0.0, 0.0, 0.2, 0.0)[(part + 2 * seed) % 4]
            await b.run(msgs, idle, rng)
            # by stock: the messages that made an order, and those after which only the halt prevented one
            m, sent, held = I.Model(cfg), {}, {}
            for k, x in enumerate(msgs):
                n = len(m.tobs), len(m.orders_tx)
                m._message(x)
                if len(m.tobs) > n[0]:
                    t = m.tobs[-1]
                    if len(m.orders_tx) > n[1]:
                        sent[k] = cfg.watch[t.sym]
                    elif t.ask_vld and t.ask_px <= cfg.buy_px and not m.trading[t.sym]:
                        held[k] = cfg.watch[t.sym]
            for k, x in enumerate(msgs):
                if not idle and x[0] == ord("H") and len(x) == 25:
                    for name, at in (("order", sent), ("held back", held)):
                        for d in (-3, -2, -1, 1, 2, 3):
                            near[name, d] = near.get((name, d), 0) + (at.get(k + d) == x[11:19])
    dut._log.info(f"messages at a distance from a Trading Action for the same stock: {near}")
    assert all(v >= 5 * len(SEEDS) for v in near.values()) and len(near) == 12, near


@cocotb.test()
async def test_empty_the_book(dut):
    """The worst case for the cached levels: 64 occupied levels on one side, then the best one is removed in every cycle,
    with the microprice signal on so that the size of each new best level matters.  Both sides, all symbols, also from
    the far end, and with adds that re-create the level that was just removed."""
    b = Bench(dut)
    rng = random.Random(9)
    for side in (S, B):
        for mode in ("best first", "worst first", "random", "refill"):
            cfg = I.Cfg(sig_en=1, sig_edge=8, buy_px=1_500_000 + 6300)
            await b.start(cfg)
            sym = rng.randrange(I.N_SYM)
            lv = list(range(1, 64) if side == S else range(63))
            other = I.pack_add(900, B + S - side, 50, cfg.watch[sym], cfg.base_px + (0 if side == S else 63) * cfg.tick)
            px = lambda l: cfg.base_px + l * cfg.tick
            adds = [I.pack_add(100 + l, side, rng.randint(1, 99), cfg.watch[sym], px(l)) for l in lv]
            rng.shuffle(adds)
            order = sorted(lv, reverse=(side == B) != (mode == "worst first"))
            if mode == "random":
                rng.shuffle(order)
            dels = []
            for i, l in enumerate(order):
                dels.append(I.pack_delete(100 + l))
                if mode == "refill" and i % 3 == 2:       # put it back and take it away again
                    dels += [I.pack_add(100 + l, side, 7, cfg.watch[sym], px(l)), I.pack_delete(100 + l)]
            msgs = [other] + adds + dels
            assert await b.run(msgs) == len(msgs)
            assert len(b.model.tobs) == len(msgs) and len(b.model.tbl) == 1


@cocotb.test()
async def test_full_table(dut):
    """Every place of the order table and every {symbol, side, level} in use at the same time, one message per cycle.  Then every
    order is found again by its full reference (an alias that differs in one bit is refused in every place) and removed, so
    a missing address, symbol or level bit anywhere shows up."""
    b = Bench(dut)
    rng = random.Random(77)
    cfg = I.Cfg(sig_en=1, sig_edge=8, buy_px=1_500_000 + 6300)
    await b.start(cfg)
    n = I.N_ORD
    cells = [(s, d, l) for s in range(I.N_SYM) for d in (S, B) for l in range(I.N_LVL)]
    use = [cells[i % len(cells)] for i in range(n)]
    rng.shuffle(use)
    keys = [rng.sample(range(1 << I.KEY_W), 3 * I.N_WAY) for _ in range(I.N_SET)]              # of every set: for the first orders, for those after the replaces, for refused ones

    def refs(part):                                                          # order r is in set r % N_SET
        return [rng.getrandbits(64 - I.ORD_AW - I.KEY_W) << (I.ORD_AW + I.KEY_W) | keys[r % I.N_SET][part * I.N_WAY + r // I.N_SET] << I.ORD_AW | r % I.N_SET for r in range(n)]
    ref = refs(0)
    adds = [I.pack_add(ref[r], d, rng.randint(1, 10**6), cfg.watch[s], cfg.base_px + l * cfg.tick) for r, (s, d, l) in enumerate(use)]
    rng.shuffle(adds)
    await b.run(adds)
    assert len(b.model.tbl) == n and len(b.model.tobs) == n, "the table did not fill up"
    assert len({k for k, q in b.model.lvl.items() if q}) == len(cells)
    places = list(range(n))
    rng.shuffle(places)
    more = refs(2)
    await b.run([I.pack_add(more[r], S, 1, cfg.watch[0], cfg.base_px) for r in places[:I.N_SET]])      # no set has room
    assert b.model.drops == [I.R_COLLISION] * I.N_SET
    # reset with everything in use: the clear has to reach every place and every level total
    await b.start(cfg)
    await b.run([I.pack_delete(ref[r]) for r in places])
    assert b.model.drops == [I.R_UNK_REF] * n
    b.model.drops.clear()
    await b.run(adds)
    alias = [I.pack_exec(ref[r] ^ 1 << rng.randrange(64), 1) for r in places]
    await b.run(alias + [I.pack_add(ref[r], S, 1, cfg.watch[0], cfg.base_px) for r in places[:64]])
    assert b.model.drops.count(I.R_UNK_REF) == n and b.model.drops.count(I.R_DUP_REF) == 64
    # every order gets a new reference in its own place: all bits of the second reference of a replace
    old, ref = ref, refs(1)
    lvls = {e[0]: e[3] for e in b.model.tbl.values()}
    await b.run([I.pack_replace(old[r], ref[r], rng.randint(1, 10**6), cfg.base_px + lvls[old[r]] * cfg.tick) for r in places])
    rng.shuffle(places)
    await b.run([I.pack_delete(ref[r]) for r in places])
    assert not b.model.tbl and not any(b.model.lvl.values()) and len(b.model.tobs) == 3 * n
    dut._log.info(f"{n} orders on {len(cells)} levels of {I.N_SYM} symbols: added, looked up, replaced and removed without a bubble")


@cocotb.test()
async def test_level_total_width(dut):
    """More than half of the table at the largest size on ONE level.  The orders that stay add up to exactly half the range of a level
    total: with one bit less the total would read 0, the ask would look tiny next to the bid, and the microprice would fire.
    With one bit less in the order count, the level would look empty while thousands of orders rest on it."""
    b = Bench(dut)
    cfg = I.Cfg(sig_en=1, sig_edge=15, buy_px=1_500_000 + 6300)
    await b.start(cfg)
    half, w = I.N_ORD // 2, cfg.watch[I.N_SYM - 1]
    p = cfg.base_px + 40 * cfg.tick
    big = [I.pack_add(r, S, 0xFFFFFFFF, w, p) for r in range(half)]
    rest = [I.pack_add(half, S, half, w, p), I.pack_add(half + 1, S, 12345, w, p), I.pack_add(half + 9, B, 7, w, p - cfg.tick)]
    await b.run(big + rest)
    await b.run([I.pack_delete(half + 1), I.pack_exec(0, 1), I.pack_add(half + 2, S, 1, w, p)])
    assert b.model.lvl[(I.N_SYM - 1, 1, 40)] == 1 << (31 + I.ORD_AW + I.WAY_W) and not b.model.orders_tx
    await b.run([I.pack_delete(r) for r in range(half + 1)] + [I.pack_delete(half + 2)])
    assert len(b.model.tbl) == 1 and b.model.tobs[-1].ask_vld == 0 and all(t.ask_vld for t in b.model.tobs[:-1])


@cocotb.test()
async def test_price_single_bit(dut):
    """The price compare is split into pieces: the price of a level with any ONE of its 32 bits flipped must be refused, unless that is
    the price of another level.  Adds and replaces, all levels, base prices on both sides of a carry out of the low bits."""
    b = Bench(dut)
    rng = random.Random(11)
    refused = taken = 0
    for base in (1_500_000, 8192 * 183 + 8191, rng.randrange(10**8)):
        cfg = I.Cfg(base_px=base)
        await b.start(cfg)
        w = cfg.watch[1]
        ref, msgs = 10, [I.pack_add(1, B, 5, w, base)]                           # order 1 is the one the replaces aim at
        for lvl in range(64):
            for bit in range(32):
                p = (base + lvl * cfg.tick) ^ (1 << bit)
                ok = p >= base and p < base + 64 * cfg.tick and (p - base) % cfg.tick == 0
                refused, taken = refused + (not ok), taken + ok
                if ok or rng.random() < 0.7:
                    msgs += [I.pack_add(ref, rng.choice((S, B)), 5, w, p)] + ([I.pack_delete(ref)] if ok else [])
                else:                                                            # it takes order 1 away: put it back
                    msgs += [I.pack_replace(1, ref, 5, p), I.pack_add(1, B, 5, w, base)]
                ref = ref + 1 if ref < I.N_ORD - 1 else 10
        await b.run(msgs)
        assert len(b.model.tbl) == 1
    assert refused > 5000 and taken < refused // 10


@cocotb.test()
async def test_exposure_back_to_back(dut):
    """A symbol that fires in every second cycle hits its exposure limit at exactly the right order."""
    b = Bench(dut)
    for limit, orders in ((0, 0), (99, 0), (100, 1), (199, 1), (200, 2), (300, 3), (399, 3), (700, 7)):
        cfg = I.Cfg(max_exp=limit, qty=100)
        await b.start(cfg)
        msgs = [m for i in range(10) for m in (I.pack_add(1, S, 5, cfg.watch[2], cfg.base_px), I.pack_delete(1))]
        assert await b.run(msgs) == 20
        assert (len(b.model.orders_tx), len(b.model.rejects)) == (orders, 10 - orders)
    # two symbols interleaved: a limit per symbol
    cfg = I.Cfg(max_exp=300, qty=100)
    await b.start(cfg)
    msgs = [m for i in range(6) for m in (I.pack_add(1, S, 5, cfg.watch[0], cfg.base_px), I.pack_add(2, S, 5, cfg.watch[I.N_SYM - 1], cfg.base_px),
                                          I.pack_delete(1), I.pack_delete(2))]
    assert await b.run(msgs) == 24
    assert len(b.model.orders_tx) == 6 and len(b.model.rejects) == 6


@cocotb.test()
async def test_throughput(dut):
    """Slots per message for each message type, with nothing but that type (measured, one message offered per cycle)."""
    b = Bench(dut)
    cfg = I.Cfg()
    n = 500
    px = lambda l: cfg.base_px + (l % 64) * cfg.tick
    add = lambda r: I.pack_add(r, B, 1000, cfg.watch[r % I.N_SYM], px(r))
    kinds = {"add": ([], [add(r) for r in range(1, n + 1)]),
             "execute, same order": ([I.pack_add(1, B, 1000, cfg.watch[0], px(1))], [I.pack_exec(1, 1) for _ in range(n)]),
             "delete": ([add(r) for r in range(1, n + 1)], [I.pack_delete(r) for r in range(1, n + 1)]),
             "replace, same order": ([I.pack_add(1, B, 1000, cfg.watch[0], px(1))], [I.pack_replace(1, 1, 5 + i, px(i)) for i in range(n)]),
             "ignored": ([], [I.pack_other(ord("S")) for _ in range(n)]),
             "replace, wrong length": ([], [I.pack_other(ord("U"), 12) for _ in range(n)])}
    res = {}
    for name, (pre, msgs) in kinds.items():
        await b.start(cfg)
        if pre:
            await b.run(pre)
        used = await b.run(msgs + [I.pack_other(ord("S"))]) - 1          # the extra message closes the last slot
        res[name] = used / n
    dut._log.info(f"slots per message: {res}")
    assert all(v == (2 if k == "replace, same order" else 1) for k, v in res.items()), res
