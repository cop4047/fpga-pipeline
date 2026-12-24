#!/usr/bin/env python3
"""Real trading halts through the RTL, the C++ port and the Python model: how many buy orders leave for a stock that is not trading?

  halts.py FILE ...        all messages of one stock each, written by census

For every halt or pause that begins after 9:30: the stock's orders of that moment as Adds, then its real messages until trading resumes, one per packet.
The best ask of that moment lies in the middle of the price window, and the trigger one cent below it: "buy if somebody sells for less than the last price".
"""
import sys

from trio import I, R, run

OPEN = 34_200 * 10**9


def halts(path):
    """[[stock, state, reason, start, end or None, best ask, opening book as Adds, messages until the end]]"""
    out, full, state, cur = [], None, None, None
    for m in R.read_itch(path):
        ns, t = R.msg_ns(m), chr(m[0])
        if t == "R":
            full = R.FullBook([m[11:19]])
        elif t == "H":
            now = chr(m[19])
            if now == "T" and cur:
                cur[4], cur = ns, None
            elif now != "T" and state == "T" and ns >= OPEN:
                cur = [m[11:19], now, m[21:25].decode(), ns, None, full.best(0)[3], full.as_adds(ns), []]
                out.append(cur)
            state = now
        else:
            full.apply(m)
        if cur:
            cur[7].append(m)
    return out


def case(h, sig):
    ask = h[5]
    cfg = I.Cfg(base_px=ask - I.N_LVL // 2 * 100, buy_px=ask - 100, sig_en=sig, watch=[h[0]] + I.STOCKS[1:])
    return cfg, [I.build_frame([m], cfg, 1 + i) for i, m in enumerate(h[6] + h[7])]


def executed(h):
    """Executions during the halt that are not part of an auction: further than 1 ms from its Cross Trade message."""
    cross = [R.msg_ns(m) for m in h[7] if m[0] == ord("Q")]
    return sum(m[0] in b"ECP" and all(abs(R.msg_ns(m) - ns) > 10**6 for ns in cross) for m in h[7])


def book_at_order(cfg, frames):
    m = I.Model(cfg)
    for f in frames:
        m.process_frame(f)
        if m.orders_tx:
            t = m.tobs[-1]
            return "no bid" if not t.bid_vld else "crossed" if t.bid_px > t.ask_px else "locked" if t.bid_px == t.ask_px else f"spread {(t.ask_px - t.bid_px) // 100} c"
    return "-"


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
    print("stock     state  reason   from (s)   length   best ask   messages   executed   orders sent   own book then   with the microprice condition")
    total, traded = [0, 0], 0
    for i, h in enumerate(hs):
        n = [res[i + k * len(hs)]["rtl"].n["orders"] for k in (0, 1)]
        total = [a + b for a, b in zip(total, n)]
        traded += executed(h)
        length = f"{(h[4] - h[3]) / 1e9:4.0f} s" if h[4] else "  open"
        print(f"{h[0].decode()}    {h[1]}    {h[2]}  {h[3] / 1e9:10.3f}   {length}  {h[5] / 1e4:8.2f} $   {len(h[7]):8,}  {executed(h):9,}  {n[0]:12,}   {book_at_order(*cases[i]):>13}   {n[1]:12,}")
    print(f"{len(hs)} halts and pauses: {total[0]:,} orders for a stock that is not trading, {total[1]:,} with the microprice condition; RTL, C++ and model agree")
    print(f"executed during all of them, auctions left out: {traded:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
