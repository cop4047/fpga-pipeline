"""Checks behind docs/research/MOONSHOT.md that need no simulator:  python3 -m pytest tests/moonshot

The main one is exhaustive: the rule of fast_trigger.sv (price-only trigger, no book) against the golden model, for every message
in every reachable state of a small market: two table slots with two references each, two symbols, both sides, one price below, at
and above the threshold, sizes 1 and 2.  Bounded, so not a proof for the full size, but every combination of
{occupied slot, wrong tag, side, symbol, already fired, Replace onto itself, ...} is in it.
"""
import itertools
import multiprocessing
import os
import sys

sys.dont_write_bytecode = True
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path[:0] = [os.path.join(ROOT, "model"), os.path.join(ROOT, "scripts")]
import itch50 as I  # noqa: E402
import moonshot_budget as B  # noqa: E402

CFG = I.Cfg(buy_px=1_500_100)                                       # threshold = level 1
PX = [CFG.base_px + d for d in (0, 100, 200, 50)]                   # below, at, above, off the tick grid
REFS = (1, 2, 1 + I.N_ORD, 2 + I.N_ORD)
SLOT = I.N_ORD - 1
AAPL, MSFT = CFG.watch[:2]
FAULTS = ("rule", "fired ignored", "occupied slot ignored", "side ignored", "tag ignored", "new slot of a Replace ignored")


def messages():
    out = [I.pack_add(r, side, q, stock, px) for r, side, stock, px, q in
           itertools.product(REFS, (I.SIDE_B, I.SIDE_S, 0x58), (AAPL, MSFT, b"IBM     "), PX, (0, 1, 2))]
    out += [I.pack_add(r, I.SIDE_S, q, AAPL, px, mpid=True) for r, px, q in itertools.product(REFS, PX, (0, 1, 2))]
    out += [I.pack_replace(a, b, q, px) for a, b, px, q in itertools.product(REFS, REFS, PX, (0, 1, 2))]
    for r, q in itertools.product(REFS, (0, 1, 2, 3)):
        out += [I.pack_exec(r, q), I.pack_exec(r, q, with_price=True, px=PX[0]), I.pack_cancel(r, q)]
    return out + [I.pack_delete(r) for r in REFS] + [I.pack_other(ord("A"), 35), I.pack_other(ord("U"), 36), I.pack_other(ord("S"))]


def rule(m, tbl, fired, fault="rule"):
    """What fast_trigger.sv computes: (symbol, price) of the order, or None.  Uses the message, `fired` and one or two table entries."""
    t = chr(m[0])
    if t in "AF" and len(m) == I.MSG_LEN[m[0]]:
        ref, px, shs = I.be(m[11:19]), I.be(m[32:36]), I.be(m[20:24])
        if m[24:32] not in CFG.watch or not (m[19] == I.SIDE_S or (fault == "side ignored" and m[19] == I.SIDE_B)):
            return None
        if ref & SLOT in tbl and fault != "occupied slot ignored":
            return None
        sym = CFG.watch.index(m[24:32])
    elif t == "U" and len(m) == I.MSG_LEN[m[0]]:
        old, new, shs, px = I.be(m[11:19]), I.be(m[19:27]), I.be(m[27:31]), I.be(m[31:35])
        e = tbl.get(old & SLOT)
        if e is None or (e[0] != old and fault != "tag ignored") or (e[2] != 1 and fault != "side ignored"):
            return None
        if new & SLOT in tbl and new & SLOT != old & SLOT and fault != "new slot of a Replace ignored":
            return None
        sym = e[1]
    else:
        return None
    if shs == 0 or px not in PX[:3] or px > CFG.buy_px or (fired[sym] and fault != "fired ignored"):
        return None
    return sym, px


def low_ask(entries, sym):
    """Is the best ask of the symbol at or below the threshold?"""
    asks = [e[3] for e in entries if e[1] == sym and e[2] == 1]
    return bool(asks) and CFG.base_px + min(asks) * CFG.tick <= CFG.buy_px


def step(m, table, fired, msg):
    """One message to the golden model in the given state: (symbol, price) of the order, or None."""
    m.tbl, m.lvl = {e[0] & SLOT: list(e) for e in table}, {}
    for _, sym, side, lvl, rem in table:
        m.lvl[sym, side, lvl] = m.lvl.get((sym, side, lvl), 0) + rem
    m.fired = list(fired) + [False] * (I.N_SYM - 2)
    for q in (m.tobs, m.drops, m.orders_tx, m.order_msg):
        q.clear()
    m._message(msg)
    return (CFG.watch.index(m.orders_tx[0][62:70]), I.be(m.orders_tx[0][70:74])) if m.orders_tx else None


def expand(states):
    """Every message in each of the states: (successors, wrong decisions per rule, broken `fired` invariants, steps, orders)."""
    m, msgs = I.Model(CFG), messages()
    succ, wrong, broken, steps, orders = set(), dict.fromkeys(FAULTS, 0), 0, 0, 0
    for table, fired in states:
        before = {e[0] & SLOT: e for e in table}
        for msg in msgs:
            got = step(m, table, fired, msg)
            orders += got is not None
            for f in FAULTS:
                wrong[f] += rule(msg, before, fired, f) != got
            broken += sum(m.fired[s] != low_ask(m.tbl.values(), s) for s in (0, 1))
            succ.add((tuple(sorted(tuple(e) for e in m.tbl.values())), tuple(m.fired[:2])))
            steps += 1
    return succ, wrong, broken, steps, orders


def test_fast_trigger_rule_exhaustive():
    seen = {((), (False, False))}
    todo, wrong, broken, steps, orders = list(seen), dict.fromkeys(FAULTS, 0), 0, 0, 0
    with multiprocessing.Pool(min(8, os.cpu_count() or 1)) as pool:
        while todo:
            found = set()
            for succ, w, b, n, o in pool.imap_unordered(expand, [todo[i:i + 20] for i in range(0, len(todo), 20)]):
                found |= succ
                broken, steps, orders = broken + b, steps + n, orders + o
                for k in w:
                    wrong[k] += w[k]
            todo = sorted(found - seen)
            seen |= found
    print(f"\n{len(seen)} reachable states, {steps:,} messages, {orders:,} orders; wrong decisions: {wrong}")
    assert len(seen) == (1 + 2 * 2 * 2 * 3 * 2) ** 2                # each slot empty or any {tag, symbol, side, level, size}: nothing was unreachable
    assert broken == 0                                              # fired[s] == "the best ask of s is at or below the threshold"
    assert wrong.pop("rule") == 0
    assert all(wrong.values()), wrong                               # the comparison notices every planted fault


def out_of_date(tables):
    """Every message with every wrong value of the `fired` bits: [wrong decisions for a symbol whose bit was right, for one whose bit was not,
    bits still wrong after the book has updated the symbol]."""
    m, msgs, n = I.Model(CFG), messages(), [0, 0, 0]
    for table in tables:
        before, right = {e[0] & SLOT: e for e in table}, tuple(low_ask(table, s) for s in (0, 1))
        for fired in itertools.product((False, True), repeat=2):
            for msg in msgs if fired != right else ():
                got, r = step(m, table, fired, msg), rule(msg, before, fired)
                if got != r:
                    s = (got or r)[0]
                    n[fired[s] != right[s]] += 1
                n[2] += sum(m.fired[t.sym] != low_ask(m.tbl.values(), t.sym) for t in m.tobs)
    return n


def test_rule_after_a_change_of_the_settings():
    """cfg_en or the threshold changes while the book holds orders: `fired` is out of date until the next update of the symbol.  The rule is wrong
    then, but only for that symbol and only until that update."""
    slot = [[()] + [((ref, sym, side, lvl, size),) for ref, sym, side, lvl, size in itertools.product(refs, (0, 1), (0, 1), (0, 1, 2), (1, 2))]
            for refs in (REFS[::2], REFS[1::2])]
    tables = [a + b for a, b in itertools.product(*slot)]
    assert len(tables) == 2401
    with multiprocessing.Pool(min(8, os.cpu_count() or 1)) as pool:
        n = [sum(x) for x in zip(*pool.imap_unordered(out_of_date, [tables[i:i + 20] for i in range(0, len(tables), 20)]))]
    print(f"\nbit up to date: {n[0]} wrong decisions; out of date: {n[1]:,}; bits still out of date after an update: {n[2]}")
    assert n[0] == n[2] == 0 and n[1] > 0


def test_rule_fails_with_microprice():
    """With the microprice signal a buy order can fire the trigger, so the shortcut must not be used there."""
    cfg = I.Cfg(buy_px=1_500_100, sig_en=1, sig_edge=8)
    m = I.Model(cfg)
    for ref, side, shs, px in ((1, I.SIDE_S, 2, PX[1]), (2, I.SIDE_B, 1, PX[0])):
        m._message(I.pack_add(ref, side, shs, AAPL, px))
    assert not m.orders_tx
    buy = I.pack_add(3, I.SIDE_B, 1, AAPL, PX[0])
    assert rule(buy, m.tbl, m.fired) is None
    m._message(buy)
    assert len(m.orders_tx) == 1


def test_constant_part_of_the_order_frame():
    """Bytes that a frame started early can already send: 62 without knowing the stock, 70 with it."""
    def first_difference(a, b):
        return next(i for i in range(len(a)) if a[i] != b[i])
    one = I.build_order_frame(CFG, 0, 0x01000000, CFG.qty, 1)
    assert len(one) == 91
    assert first_difference(one, I.build_order_frame(CFG, 1, 0x02000000, CFG.qty, 1)) == 62
    assert first_difference(one, I.build_order_frame(CFG, 0, 0x02000000, CFG.qty, 1)) == 70


def test_budget():
    assert abs(B.CYC - 6.4) < 1e-9
    assert abs(B.wire_to_wire(lane=7) - 76.99) < 0.01 and abs(B.wire_to_wire(replace=True, lane=0) - 88.82) < 0.01
    assert 1 < B.GTY_PG056 / B.GTY32 < 1.15                         # AMD's delay table against AMD's oscilloscope, same transceiver
    assert not B.check(), "docs/research/MOONSHOT.md does not hold the tables of scripts/moonshot_budget.py"


def test_verdict():
    """The conclusion of the document in numbers.  Fails as soon as a new figure changes it."""
    assert min(B.GTX[0], B.GTH) > 2 * B.RECORD                      # these transceivers alone, without any logic, take twice the record
    assert min(B.GTY32, B.GTY20, B.GTY16) > B.RECORD                # every GTY width that AMD has measured takes longer than it, even the illegal one
    low = [B.total(parts)[0] for _, *parts, _ in B.PLATFORMS]
    assert all(x > B.RECORD for x in low[:-1]) and low[-1] < B.RECORD < B.total(B.PLATFORMS[-1][1:-1])[1]
