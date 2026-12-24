#!/usr/bin/env python3
"""Real trading halts through the RTL, the C++ port and the Python model: does a buy order leave for a stock that is not trading, and does the one that is due when
trading resumes?

  halts.py FILE ...        all messages of one stock each, written by census

For every halt or pause that begins after 9:30: the stock's orders of that moment as Adds, then its real messages, one per packet, until 2,000 messages after trading has
resumed or until the next halt.  The best ask of that moment lies in the middle of the price window, and the trigger one cent below it: "buy if somebody sells
for less than the last price".

What is due is worked out here and shares nothing with the three: from the state in the last Trading Action message and a book of the orders whose price lies in the
window (Seen).  The first order that is due by a book of all prices is counted, too: what is missing there is the price window, finding 7 of docs/AUDIT.md.

Exit code 0 only if the three agree, no order leaves during a halt, and after each one the first order that is due leaves on the same message at the same price.
"""
import sys

from trio import I, R, run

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


def case(h, sig):
    cfg = I.Cfg(base_px=h.ask - WINDOW // 2, buy_px=h.ask - 100, sig_en=sig, watch=[h.stock] + I.STOCKS[1:])
    return cfg, [I.build_frame([m], cfg, 1 + i) for i, m in enumerate(h.opening + h.msgs)]


class Seen:
    """The sell orders that can be known to a design that sees `width` prices from `base` on; one that starts outside stays unknown."""

    def __init__(self, base, width):
        self.base, self.width, self.asks = base, width, {}           # reference -> [price, shares, number of the message that brought it]

    def apply(self, m, i=-1):
        t, ref = chr(m[0]), I.be(m[11:19])
        inside = lambda p: 0 <= p - self.base < self.width and (self.width > WINDOW or (p - self.base) % 100 == 0)
        if t in "AF":
            px = I.be(m[32:36])
            if m[19] == I.SIDE_S and inside(px):
                self.asks[ref] = [px, I.be(m[20:24]), i]
        elif t in "DUECX" and ref in self.asks:
            o = self.asks[ref]
            o[1] -= I.be(m[19:23]) if t in "ECX" else o[1]
            if o[1] <= 0:
                del self.asks[ref]
            if t == "U" and inside(I.be(m[31:35])):
                self.asks[I.be(m[19:27])] = [I.be(m[31:35]), I.be(m[27:31]), i]


def due(h, cfg, changed=None):
    """[(message number, price, sold)] of the orders that are due: one whenever "trading and the best ask is at or below the trigger" becomes true.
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
        now = trading and best is not None and best <= cfg.buy_px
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


def main():
    hs = [h for p in sys.argv[1:] for h in halts(p)]
    if not hs:
        print("no halts: census writes the files, see the Makefile")
        return 2
    cases = [case(h, sig) for sig in (0, 1) for h in hs]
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
    print(f"of those {n_right} orders {sold} ask for shares that the reopening auction has already sold, which the feed only says some 100 us later")
    print(f"executed during all of them, auctions left out: {traded:,}")
    return 1 if during or during_sig or n_right < n_due else 0


if __name__ == "__main__":
    sys.exit(main())
