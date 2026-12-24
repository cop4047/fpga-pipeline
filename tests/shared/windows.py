#!/usr/bin/env python3
"""How often is the design's own book impossible (bid at or above the ask), and does it send orders then?  On the eight real Nasdaq windows.

  windows.py [FOLDER ...]        default: the windows of tests/moonshot/real_windows.sh

A window's folder holds every top of book that the design reports, with its place in the packets; tests/moonshot has checked them against the RTL.  From those the
trigger is worked out again here, without the model.  It has to come to the orders in the folder, and then the same is done with one more condition: no order while
the design's best bid is at or above its best ask.  Next to it runs the exchange's book, which judges the orders by the rules of tests/l2/real.py.
"""
import glob
import json
import os
import struct
import sys
from concurrent.futures import ProcessPoolExecutor

from trio import HERE, I, R

KINDS = ("right", "late", "surplus", "better", "nothing")            # surplus: right price, not asked for.  better: the exchange has a lower ask


class Trigger:
    """The price trigger on the reported tops of book, and what the exchange's book says about its orders."""

    def __init__(self, check):
        self.check, self.fired, self.owed = check, [False] * I.N_SYM, [False] * I.N_SYM
        self.orders = []                                             # (symbol, price)
        self.kinds = dict.fromkeys(KINDS, 0)
        self.crossed_kinds = dict.fromkeys(KINDS, 0)
        self.small = 0

    def top(self, sym, t, buy_px):
        """True if this top of book sends an order."""
        cond = bool(t[2] and t[3] <= buy_px and not (self.check and t[0] and t[1] >= t[3]))
        fire, self.fired[sym] = cond and not self.fired[sym], cond
        return fire

    def judge(self, sym, sent, t, asks, now, want):
        self.owed[sym] = now and (self.owed[sym] or (want and not sent))
        if not sent:
            return
        px, best = t[3], min(asks, default=None)
        self.orders.append((sym, px))
        kind = "nothing" if best is None or best > px else "better" if best < px else "right" if want else "late" if self.owed[sym] else "surplus"
        if kind == "late":
            self.owed[sym] = False
        self.kinds[kind] += 1
        self.crossed_kinds[kind] += bool(t[0] and t[1] >= t[3])
        self.small += sum(q for p, q in asks.items() if p <= px) < 100


def window(folder):
    d = json.load(open(os.path.join(folder, "replay.json")))
    k = d["cfg"]
    if k["sig_en"] or k["kill"] or k["qty"] != 100:
        raise RuntimeError(f"{folder}: only the price trigger is worked out here")
    tops, sent = [], []
    for line in open(os.path.join(folder, "expected.txt")):
        if line.startswith("TOB"):
            tops.append(tuple(map(int, line.split()[1:])))
        elif line.startswith("ORD"):
            f = bytes.fromhex(line.split()[1])
            sent.append((k["watch"].index(f[62:70].hex()), I.be(f[70:74])))
    at = list(struct.iter_unpack("<II", open(os.path.join(folder, "tobpos.bin"), "rb").read()))
    at.append(None)
    full = R.FullBook([bytes.fromhex(w) for w in k["watch"]])
    now_top, was = [(0, 0, 0, 0)] * I.N_SYM, [False] * I.N_SYM
    today, checked = Trigger(False), Trigger(True)
    early, n = 0, dict(watched=0, crossed=0, crossed_exchange=0)
    raw = open(os.path.join(folder, "frames.bin"), "rb").read()
    pos = fno = i = 0
    while pos < len(raw):
        end = pos + 4 + struct.unpack_from("<I", raw, pos)[0]
        start, on = pos + 4, fno >= d["opening_frames"]
        p = start + I.BLOCKS_OFF
        for _ in range(raw[start + 60] << 8 | raw[start + 61]):
            ln = raw[p] << 8 | raw[p + 1]
            m, p = raw[p + 2:p + 2 + ln], p + 2 + ln
            sym = full.apply(m)
            fire = again = False
            if at[i] == (fno, p - 1 - start):
                own, t = tops[i][0], tops[i][1:]
                now_top[own] = t
                fire, again = today.top(own, t, k["buy_px"]), checked.top(own, t, k["buy_px"])
                i += 1
                if sym != own:
                    raise RuntimeError(f"{folder}: the design changed stock {own}, the exchange {sym}")
            if sym is None:
                continue
            asks = full.lvl[sym][1]
            now = min(asks, default=1 << 32) <= k["buy_px"]
            want, was[sym] = now and not was[sym], now
            if not on:
                early += fire
                continue
            n["watched"] += 1
            t = now_top[sym]
            n["crossed"] += bool(t[0] and t[2] and t[1] >= t[3])
            b = full.lvl[sym][0]
            n["crossed_exchange"] += bool(b and asks and max(b) >= min(asks))
            today.judge(sym, fire, t, asks, now, want)
            checked.judge(sym, again, t, asks, now, want)
        pos, fno = end, fno + 1
    if i != len(tops) or today.orders != sent[early:]:
        raise RuntimeError(f"{folder}: {len(today.orders)} orders worked out, {len(sent) - early} in the folder, {i} of {len(tops)} tops of book used")
    return n, today, checked


def main():
    folders = sys.argv[1:] or sorted(glob.glob(os.path.join(HERE, "..", "moonshot", "out", "real", "*", "")))
    folders = [f for f in folders if os.path.exists(os.path.join(f, "replay.json"))]
    if not folders:
        print("no windows; tests/moonshot/real_windows.sh build <Nasdaq daily file> makes them")
        return 2
    with ProcessPoolExecutor(8) as pool:
        res = list(pool.map(window, folders))
    print("window       messages for watched stocks   design's book locked or crossed   exchange's   orders   on a locked or crossed book")
    for f, (n, today, _) in zip(folders, res):
        print(f"{os.path.basename(f.rstrip('/')):10}{n['watched']:30,}{n['crossed']:34,}{n['crossed_exchange']:13,}{len(today.orders):9,}{sum(today.crossed_kinds.values()):31,}")
    n = {k: sum(r[0][k] for r in res) for k in res[0][0]}
    print(f"all       {n['watched']:30,}{n['crossed']:34,} = {100 * n['crossed'] / n['watched']:.1f} %{n['crossed_exchange']:3,}")
    print(f"\norders                               sent" + "".join(f"{k:>10}" for k in KINDS))
    total = lambda j, name: {k: sum(getattr(r[j], name)[k] for r in res) for k in KINDS}
    for text, t in (("today", total(1, "kinds")), ("  of these on a locked or crossed book", total(1, "crossed_kinds")), ("none while locked or crossed", total(2, "kinds"))):
        print(f"{text:37}{sum(t.values()):4}" + "".join(f"{t[k]:10}" for k in KINDS))
    print(f"\nfewer than the 100 shares ordered were for sale at that price or below: {sum(r[1].small for r in res)} orders of today")
    return 0


if __name__ == "__main__":
    sys.exit(main())
