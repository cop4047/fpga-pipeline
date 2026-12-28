#!/usr/bin/env python3
"""Real trading halts through the RTL, the C++ port and the Python model: does a buy order leave for a stock that is not trading, and does the one that is due when
trading resumes?

  halts.py FILE ...        all messages of one stock each, written by census
  halts.py --guard FILE .. the same with cfg_x_guard: no order either while the stock's own best bid is at its best ask or above it
  halts.py --day FILE ...  every message of those files from the first one of the day, in packets of 1 to 12 messages.  The design starts with cfg_trading = 0, and the
                           trigger is the price that the best ask crosses most often while the stock does not trade.  No order may leave then

For every halt or pause that begins after 9:30: the stock's orders of that moment as Adds, then its real messages, one per packet, until 2,000 messages after trading has
resumed or until the next halt.  The best ask of that moment lies in the middle of the price window, and the trigger one cent below it: "buy if somebody sells
for less than the last price".

What is due is worked out here and shares nothing with the three: from the state in the last Trading Action message and a book of the orders whose price lies in the
window (Seen).  The first order that is due by a book of all prices is counted, too: what is missing there is the price window, finding 7 of docs/AUDIT.md.

Exit code 0 only if the three agree, no order leaves during a halt, and after each one the first order that is due leaves on the same message at the same price.
"""
import os
import random
import sys
from concurrent.futures import ProcessPoolExecutor

from trio import I, JOBS, R, run, run_part

OPEN = 34_200 * 10**9
AFTER = 2000
WINDOW = I.N_LVL * 100


class Halt:
    def __init__(self, m, full):
        self.stock, self.state, self.reason, self.start = m[11:19], chr(m[19]), m[21:25].decode(), R.msg_ns(m)
        self.ask, self.opening, self.msgs = full.best(0)[3], full.as_adds(self.start), []
        self.end = self.n = self.auction = None                      # time and number of the message that ends it, price of the reopening auction


def halts(path):
    out, full, state, cur = [], None, None, None
    for m in R.read_itch(path):
        t = chr(m[0])
        if t == "R":
            full = R.FullBook([m[11:19]])
        elif t == "H":
            now = chr(m[19])
            if now != "T" and state == "T":
                cur = Halt(m, full) if R.msg_ns(m) >= OPEN else None
                out += [cur] if cur else []
            elif now == "T" and cur and cur.end is None:
                cur.end, cur.n = R.msg_ns(m), len(cur.msgs)
            state = now
        elif t == "Q" and cur and cur.end is None:
            cur.auction = I.be(m[27:31])
        else:
            full.apply(m)
        if cur:
            cur.msgs.append(m)
            if cur.n is not None and len(cur.msgs) > cur.n + AFTER:
                cur = None
    for h in out:
        h.n = len(h.msgs) if h.n is None else h.n
    return out


def case(h, sig, guard=0):
    cfg = I.Cfg(x_guard=guard, base_px=h.ask - WINDOW // 2, buy_px=h.ask - 100, sig_en=sig, watch=[h.stock] + I.STOCKS[1:])
    return cfg, [I.build_frame([m], cfg, 1 + i) for i, m in enumerate(h.opening + h.msgs)]


class Seen:
    """The orders that can be known to a design that sees `width` prices from `base` on; one that starts outside stays unknown."""

    def __init__(self, base, width):
        self.base, self.width, self.asks, self.bids = base, width, {}, {}      # reference -> [price, shares, number of the message that brought it]

    def apply(self, m, i=-1):
        t, ref = chr(m[0]), I.be(m[11:19])
        inside = lambda p: 0 <= p - self.base < self.width and (self.width > WINDOW or (p - self.base) % 100 == 0)
        if t in "AF":
            px = I.be(m[32:36])
            if inside(px):
                (self.asks if m[19] == I.SIDE_S else self.bids)[ref] = [px, I.be(m[20:24]), i]
        elif t in "DUECX" and (ref in self.asks or ref in self.bids):
            side = self.asks if ref in self.asks else self.bids
            o = side[ref]
            o[1] -= I.be(m[19:23]) if t in "ECX" else o[1]
            if o[1] <= 0:
                del side[ref]
            if t == "U" and inside(I.be(m[31:35])):
                side[I.be(m[19:27])] = [I.be(m[31:35]), I.be(m[27:31]), i]


def due(h, cfg, changed=None):
    """[(message number, price, sold)] of the orders that are due: one whenever "trading and the best ask is at or below the trigger" becomes true,
    with the guard: "and above the best bid, if there is one".
    changed: the messages that the design reports as a change of its book, for the 64 prices it sees.  It looks after each of them, buy orders included.
    None: all prices, and every message about an order.
    sold: the offer was there before trading resumed, below the price of the auction.  The auction has taken it, but the message that says so is still to come."""
    seen = Seen(0, 1 << 32) if changed is None else Seen(cfg.base_px, WINDOW)
    for m in h.opening:
        seen.apply(m)
    trading, was, out = True, False, []
    for i, m in enumerate(h.msgs):
        if m[0] == ord("H"):
            trading = m[19] == ord("T")
        seen.apply(m, i)
        if m[0] not in b"AFECXDU" if changed is None else i not in changed:
            continue
        best = min((o[0] for o in seen.asks.values()), default=None)
        now = trading and best is not None and best <= cfg.buy_px and not (cfg.x_guard and any(o[0] >= best for o in seen.bids.values()))
        if now and not was:
            out.append((i, best, h.auction is not None and best < h.auction and all(k <= h.n for p, _, k in seen.asks.values() if p == best)))
        was = now
    return out


def model_run(h, cfg, frames):
    """([(message number, price)] of every order, the messages that changed the book) in the model, which run() has compared with the RTL and the C++ port."""
    m, out, changed = I.Model(cfg), [], set()
    for i, f in enumerate(frames):
        n, k = len(m.orders_tx), len(m.tobs)
        m.process_frame(f)
        out += [(i - len(h.opening), I.be(o[70:74])) for o in m.orders_tx[n:]]
        if len(m.tobs) > k:
            changed.add(i - len(h.opening))
    return out, changed


def executed(h):
    """Executions during the halt that are not part of an auction: further than 1 ms from its Cross Trade message."""
    cross = [R.msg_ns(m) for m in h.msgs[:h.n + 1] if m[0] == ord("Q")]
    return sum(m[0] in b"ECP" and all(abs(R.msg_ns(m) - ns) > 10**6 for ns in cross) for m in h.msgs[:h.n])


def most_crossed(msgs, base):
    """The price at which most orders would leave while the stock does not trade."""
    seen, trading, last, n = Seen(base, WINDOW), False, I.N_LVL, [0] * I.N_LVL
    for m in msgs:
        if m[0] == ord("H"):
            trading = m[19] == ord("T")
        seen.apply(m)
        best = min(((o[0] - base) // 100 for o in seen.asks.values()), default=I.N_LVL) if m[0] in b"AFECXDU" else last
        for k in range(best, last) if not trading else ():
            n[k] += 1
        last = best
    return base + 100 * n.index(max(n))


def one_day(path):
    """A line of the table of --day: stock, messages, changes of its state, orders while it trades and while it does not, and those it would get without the rule: the
    same messages in a second model, which never sees a Trading Action and trades from the start.  None if RTL, C++ and model differ."""
    msgs, h = list(R.read_itch(path)), halts(path)[0]
    base = h.ask - WINDOW // 2
    cfg = I.Cfg(base_px=base, buy_px=most_crossed(msgs, base), trading=0, watch=[h.stock] + I.STOCKS[1:])
    rng, frames, i = random.Random(os.path.basename(path)), [], 0
    while i < len(msgs):
        n = rng.randint(1, 12)
        frames.append(I.build_frame(msgs[i:i + n], cfg, 1 + i))
        i += n
    r = run_part([(cfg, frames)])[0]
    if not r["rtl"] == r["cpp"] == r["model"]:
        return None
    trades, state, changes = [], False, 0
    for m in msgs:
        if m[0] == ord("H"):
            changes += (m[19] == ord("T")) != state
            state = m[19] == ord("T")
        trades.append(state)
    m, blind = I.Model(cfg), I.Model(I.Cfg(**{**vars(cfg), "trading": I.N_SYM_ALL}))
    for f in frames:
        m.process_frame(f)
    for x in msgs:
        blind.emitted.append(x)
        blind._message(x if x[0] != ord("H") else b"S" + x[1:])
    assert m.emitted == msgs and len(m.orders_tx) == len(r["rtl"].ord)
    wrong = sum(not trades[k] for k in m.order_msg)
    return h.stock.decode(), len(msgs), changes, len(m.order_msg) - wrong, wrong, sum(not trades[k] for k in blind.order_msg)


def whole_day(paths):
    """See --day."""
    print("stock      messages  changes of state | orders while trading   while not trading   without the rule")
    total = [0] * 5
    with ProcessPoolExecutor(min(JOBS, len(paths))) as pool:
        for path, row in zip(paths, pool.map(one_day, paths)):
            if row is None:
                print(f"{path}: RTL, C++ and model DIFFER")
                return 1
            print("{}{:11,}{:18} |{:21,}{:20,}{:19,}".format(*row))
            total = [a + b for a, b in zip(total, row[1:])]
    print(f"{total[0]:,} messages from the first one of the day: {total[3]} orders while a stock did not trade, {total[4]} without the rule; RTL, C++ and model agree")
    return 1 if total[3] else 0


def main():
    if sys.argv[1:2] == ["--day"]:
        return whole_day(sys.argv[2:])
    guard = int(sys.argv[1:2] == ["--guard"])
    hs = [h for p in sys.argv[1 + guard:] for h in halts(p)]
    if not hs:
        print("no halts: census writes the files, see the Makefile")
        return 2
    cases = [case(h, sig, guard) for sig in (0, 1) for h in hs]
    res = run(cases)
    bad = [i for i, r in enumerate(res) if not r["rtl"] == r["cpp"] == r["model"]]
    if bad:
        print(f"RTL, C++ and model DIFFER in cases {bad}")
        return 1
    first = lambda orders, h: next((x for x in orders if x[0] > h.n), None)
    after = lambda h, x: f"{(R.msg_ns(h.msgs[x[0]]) - h.end) / 1000:12,.0f} us {chr(h.msgs[x[0]][0])} {x[1] / 1e4:7.2f}" if x else f"{'none':>24}"
    print("                                         | during the halt            | first order after it, due with 64 prices        sent               | auction | due with all prices")
    print("stock     state reason  from (s)  length | messages executed   orders |")
    during, during_sig, n_due, n_right, n_all, n_all_right, sold, traded = 0, 0, 0, 0, 0, 0, 0, 0
    for i, h in enumerate(hs):
        sent, changed = model_run(h, *cases[i])
        n = sum(k <= h.n for k, _ in sent)
        during, during_sig, traded = during + n, during_sig + sum(k <= h.n for k, _ in model_run(h, *cases[i + len(hs)])[0]), traded + executed(h)
        want, got, whole = first(due(h, cases[i][0], changed), h), first(sent, h), first(due(h, cases[i][0]), h)
        ok = got == (want and want[:2])
        n_due += want is not None
        n_right += want is not None and ok
        n_all += whole is not None
        n_all_right += whole is not None and got == whole[:2]
        sold += want is not None and ok and want[2]
        length = f"{(h.end - h.start) / 1e9:4.0f} s" if h.end else "  open"
        auction = f"{h.auction / 1e4:7.2f}" if h.auction else "   none"
        print(f"{h.stock.decode()}    {h.state}   {h.reason} {h.start / 1e9:10.3f}  {length} | {h.n:8,} {executed(h):8,} {n:8,} | {after(h, want)}{'  sold' if want and want[2] else '':6}{'' if ok else '  WRONG:':9}{after(h, got):>24} | {auction} | {after(h, whole)}")
    print(f"{len(hs)} halts and pauses: {during:,} orders for a stock that is not trading, {during_sig:,} with the microprice condition; RTL, C++ and model agree")
    print(f"after them the first order that is due with the design's 64 prices: {n_right} of {n_due} leave on the same message at the same price; due with all prices: {n_all_right} of {n_all}")
    print(f"of those {n_right} orders {sold} ask for shares that the reopening auction has already sold: its executions reach the feed behind the message that triggers the order")
    print(f"executed during all of them, auctions left out: {traded:,}")
    return 1 if during or during_sig or n_right < n_due else 0


if __name__ == "__main__":
    sys.exit(main())
