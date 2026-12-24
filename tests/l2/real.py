#!/usr/bin/env python3
"""The design's L2 book next to the exchange's on real Nasdaq messages: `l2 real` on every window, in parallel, and the pooled counts.

  python3 real.py [--recount | --tables] [FOLDER ...]        default: the windows of tests/moonshot/real_windows.sh

--recount  every count a second time from model/itch50.py and model/itch_replay.py, without the RTL and without l2.cpp; both have to agree
--tables   no RTL: the same messages through the design's rules with order tables of other shapes (`l2 tables`)
"""
import argparse
import glob
import json
import os
import re
import struct
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "model"))
import itch50 as I  # noqa: E402
import itch_replay as R  # noqa: E402

KEYS = ("watched", "best_px", "best", "four_px", "four", "phantom", "ghosts", "ghosts_left", "sent", "right", "elsewhere", "late", "better", "nothing", "wanted", "missed")


def simulate(folder):
    p = subprocess.run([os.path.join(HERE, "build", "l2"), "real", folder.rstrip("/")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if p.returncode:
        return p.stdout
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", p.stdout)}


class Recount(R.Checked):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.c = dict.fromkeys(KEYS, 0)
        self.full_was = [False] * I.N_SYM
        self.owed = [False] * I.N_SYM

    def _message(self, m):
        orders, drops = len(self.orders_tx), len(self.drops)
        super()._message(m)                                          # also applies m to self.full
        c, t = self.c, m[0]
        c["ghosts"] += self.on and t == ord("U") and len(self.drops) > drops and self._lookup(I.be(m[11:19])) is not None
        if t in (65, 70):
            sym = self.full.sym.get(m[24:32])
        else:
            sym = self.touched
        if sym is None:
            return
        full, base, tick = self.full.lvl[sym], self.cfg.base_px, self.cfg.tick
        ask = min(full[1], default=None)
        now = ask is not None and ask <= self.cfg.buy_px
        want, self.full_was[sym] = now and not self.full_was[sym], now
        if not self.on:
            return
        c["watched"] += 1
        c["wanted"] += want
        mine = [{}, {}]
        for (s, side, lv), q in self.lvl.items():
            if s == sym and q:
                mine[side][base + lv * tick] = q
        sent = len(self.orders_tx) > orders
        self.owed[sym] = now and (self.owed[sym] or (want and not sent))
        if sent:
            px = I.be(self.orders_tx[-1][70:74])
            kind = "nothing" if ask is None or ask > px else "better" if ask < px else "right" if want else "elsewhere"
            c["sent"] += 1
            c[kind] += 1
            if kind == "elsewhere" and self.owed[sym]:
                c["late"] += 1
                self.owed[sym] = False
        else:
            c["missed"] += want
        top = [[(p, b[p]) for p in sorted(b, reverse=side == 0)[:4]] for b, side in ((mine[0], 0), (mine[1], 1), (full[0], 0), (full[1], 1))]
        for n, key in ((1, "best"), (4, "four")):
            x, y = [t[:n] for t in top[:2]], [t[:n] for t in top[2:]]
            c[key] += x == y
            c[key + "_px"] += [[p for p, _ in t] for t in x] == [[p for p, _ in t] for t in y]
        c["phantom"] += any(mine[s] and top[s][0][0] not in full[s] for s in (0, 1))


def recount(folder):
    d = json.load(open(os.path.join(folder, "replay.json")))
    k = d["cfg"]
    m = Recount(I.Cfg(base_px=k["base_px"], buy_px=k["buy_px"], sig_en=k["sig_en"], sig_edge=k["sig_edge"], watch=[bytes.fromhex(w) for w in k["watch"]]))
    apply = m.full.apply

    def touched(x):                                                  # FullBook.apply returns the stock whose book changed
        m.touched = apply(x)
        return m.touched
    m.full.apply = touched
    raw = open(os.path.join(folder, "frames.bin"), "rb").read()
    pos = n = 0
    while pos < len(raw):
        ln = struct.unpack_from("<I", raw, pos)[0]
        m.on = n >= d["opening_frames"]
        m.process_frame(raw[pos + 4:pos + 4 + ln])
        pos, n = pos + 4 + ln, n + 1
    m.c["ghosts_left"] = sum(e[0] not in m.full.orders for e in m.tbl.values())
    return m.c


def tables(folders):
    # one simulator run per window; threads are enough
    with ThreadPoolExecutor(max_workers=8) as pool:
        runs = list(pool.map(lambda f: subprocess.run([os.path.join(HERE, "build", "l2"), "tables", f.rstrip("/")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True), folders))
    if any(p.returncode for p in runs):
        print(next(p.stdout for p in runs if p.returncode))
        return 1
    shapes = {}
    for shape, rest in re.findall(r"shape=(\S+) (.*)", "\n".join(p.stdout for p in runs)):
        t = shapes.setdefault(shape, {})
        for k, v in re.findall(r"(\w+)=(\d+)", rest):
            t[k] = t.get(k, 0) + int(v)
    print(f"{'sets, places':<14}{'new orders':>12}{'lost':>9}{'':>10}{'best prices right':>19}{'sent':>7}{'on time':>9}")
    for shape, t in shapes.items():
        print(f"{shape:<14}{t['fresh']:>12,}{t['lost']:>9,}{100 * t['lost'] / t['fresh']:>8.3f} %{100 * t['right'] / t['watched']:>17.2f} %{t['sent']:>7}{t['on_time']:>9}")
    t = next(iter(shapes.values()))
    print(f"{len(folders)} windows, {t['watched']:,} changes of a watched book, {t['wanted']} orders wanted.  New orders: also those of replaces; only the ones whose price the design can hold.")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="*")
    ap.add_argument("--recount", action="store_true")
    ap.add_argument("--tables", action="store_true")
    a = ap.parse_args()
    folders = a.folders or sorted(glob.glob(os.path.join(HERE, "..", "moonshot", "out", "real", "*", "")))
    folders = [f for f in folders if os.path.exists(os.path.join(f, "replay.json"))]
    if not folders:
        print("no windows; tests/moonshot/real_windows.sh build <Nasdaq daily file> makes them")
        return 2
    if a.tables:
        return tables(folders)
    with ProcessPoolExecutor(max_workers=8) as pool:
        sim = list(pool.map(simulate, folders))
        again = list(pool.map(recount, folders)) if a.recount else None
    bad = [s for s in sim if isinstance(s, str)]
    if bad:
        print(bad[0])
        return 1
    names = [os.path.basename(f.rstrip("/")) for f in folders]
    print("window    " + "".join(f"{k:>12}" for k in KEYS))
    for n, s in zip(names, sim):
        print(f"{n:<10}" + "".join(f"{s[k]:>12,}" for k in KEYS))
    t = {k: sum(s[k] for s in sim) for k in sim[0]}
    print(f"{'all':<10}" + "".join(f"{t[k]:>12,}" for k in KEYS))
    if again is not None:
        diff = [(n, k, s[k], x[k]) for n, s, x in zip(names, sim, again) for k in KEYS if s[k] != x[k]]
        print("recount with the Python model: " + (f"DIFFERS {diff}" if diff else f"all {len(KEYS) * len(names)} counts agree"))
        if diff:
            return 1
    pc = lambda k: f"{100 * t[k] / t['watched']:.1f} %"
    print(f"""
{t['messages']:,} messages, {t['watched']:,} of them change the exchange's book of a watched stock.  After those, design against exchange:
  best bid and ask, prices              {pc('best_px')}
  best bid and ask, prices and sizes    {pc('best')}
  four best levels a side, prices       {pc('four_px')}
  the same with sizes                   {pc('four')}
  a best price the exchange has no order at   {pc('phantom')}
Ghost orders made: {t['ghosts']}, still in the book at the end of the windows: {t['ghosts_left']}.
Orders: the exchange's book asks for {t['wanted']}: {t['right']} leave on time, {t['late']} later at the right price, {t['missed'] - t['late']} do not.  The design sends {t['sent']}: besides those,
  {t['elsewhere'] - t['late']} more at the right price that were not asked for, {t['better']} above the exchange's best ask, {t['nothing']} with nothing for sale.""")
    return 0


if __name__ == "__main__":
    sys.exit(main())
