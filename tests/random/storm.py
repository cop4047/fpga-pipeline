#!/usr/bin/env python3
"""Runs many seeds of storm.cpp at once, lets the Python model work out some of the episodes again, and adds up which situations the traffic has produced.

  storm.py [--messages N] [--seed S] [-j N] [BUILD ...]     builds as in the Makefile, default all.  Messages are per process.
  storm.py --model FOLDER                                   one folder written by storm against model/itch50.py, or against MODEL_DIR/itch50.py

Exit code 0: RTL, C++ port, Python model and reference agree, and every situation that can happen has come up with one clock, for each size of the design,
and none that possible() rules out.
"""
import argparse
import collections
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.environ.get("MODEL_DIR") or os.path.join(HERE, "..", "..", "model")
OUT = os.path.join(HERE, "out")
# build: (processes, share of the messages, messages of each of two more processes whose episodes go through the model as well, SYM_W, ORD_AW).
# Two clocks and compiled-in assertions simulate slower.
BUILDS = {"fast": (5, 1.0, 150000, 3, 12), "checked": (2, 0.4, 0, 3, 12), "two": (3, 0.4, 0, 3, 12), "small": (3, 0.8, 150000, 1, 8), "middle": (3, 1.0, 150000, 2, 10)}
NEW = {"A": "Add", "N": "Replace", "O": "Replace, old order in the same set"}
WRITERS = {"A": "Add", "P": "partly executed", "W": "wholly executed", "D": "Delete", "O": "Replace, old", "N": "Replace, new", "H": "old without new", "Z": "refused"}
REASONS = ["accepted", "length", "side", "stock", "price", "0 shares", "collision", "same ref", "unknown"]
CAN = {"A": {0, 1, 2, 3, 4, 5, 6, 7}, "E": {0, 1, 5, 8}, "D": {0, 1, 8}, "U": {0, 1, 4, 5, 6, 7, 8}}             # reasons a type can be refused for
CAN.update(F=CAN["A"], C=CAN["E"], X=CAN["E"])


def possible(key):
    """Can this happen at all?  key: a line printed by storm without its count."""
    w = key.split()
    if w[0] == "slot":                                      # the cycle behind the first step of a replace belongs to its second step, taken or not
        return not (w[1] in "OH" and w[4] == "1")
    if w[0] == "set":                                       # who, others in the set, taken / same reference / same key / set full
        n, what = int(w[2]), int(w[3])
        return n == what == 0 or 1 <= n <= 3 and what < 3 or n == 4 and what in (1, 3) and w[1] != "O"
    if w[0] == "last":                                      # the old order of a replace leaves its set one cycle before the new one comes, so that set is never full; and a place given
                                                            # back by the message right before the replace leaves at most three orders there, the old one among them
        return w[2] == "A" or (w[2] == "N" and w[3] != "1") or (w[2] == "O" and w[1] == "0" and w[3] != "2")
    if w[0] == "reason":
        return int(w[2]) in CAN[w[1]]
    if w[0] == "full":                                      # a full table takes no new order
        return int(w[2]) in CAN[w[1]] - ({0} if w[1] in "AF" else set())
    if w[0] == "both":                                      # the reason given, and a second one that holds as well
        order = {"A": "2 3 4 5 67", "F": "2 3 4 5 67", "U": "8 4 5 67"}.get(w[1], "5 8" if w[1] in "ECX" else "")
        return w[2] in order and w[3] in order and order.index(w[2]) < order.index(w[3]) and {w[2], w[3]} != {"6", "7"}
    return w[0] in ("level", "half", "fire", "risk", "window", "guard") or key in ("run 2", "run 4", "run 8", "run 16", "run 32")


def model_check(folder):
    sys.path.insert(0, MODEL_DIR)
    import itch50 as I
    num, want, frames = {}, collections.defaultdict(list), []
    with open(os.path.join(folder, "expected.txt")) as fh:
        for line in fh:
            tag, _, rest = line.rstrip("\n").partition(" ")
            if tag == "CFG":
                k, _, v = rest.partition(" ")
                num[k] = v
            else:
                want[tag].append(rest)
    ouch = bytes.fromhex(num.pop("ouch"))
    watch = [bytes.fromhex(num.pop(f"watch{i}")) for i in range(I.N_SYM)]
    session = bytes.fromhex(num.pop("session"))
    c = I.Cfg(**{k: [int(x) for x in v.split(",")] if "," in v else int(v) for k, v in num.items()}, session=session, watch=watch)
    c.tok_prefix, c.firm, c.display, c.capacity, c.iso, c.cross, c.customer = ouch[:6], ouch[6:10], ouch[10:11], ouch[11:12], ouch[12:13], ouch[13:14], ouch[14:]
    data = open(os.path.join(folder, "frames.bin"), "rb").read()
    at = 0
    while at < len(data):
        n = int.from_bytes(data[at:at + 4], "little")
        frames.append(data[at + 4:at + 4 + n])
        at += 4 + n
    m = I.Model(c)
    for f in frames:
        m.process_frame(f)
    got = {"TOB": [f"{t.sym} {int(t.bid_vld)} {t.bid_px} {int(t.ask_vld)} {t.ask_px}" for t in m.tobs], "DROP": [str(d) for d in m.drops],
           "REJ": [f"{s} {w}" for s, w in m.rejects], "ORD": [o.hex() for o in m.orders_tx],
           "COUNTS": [" ".join(str(x) for x in [m.st[k] for k in ("frm_good", "frm_bad", "msgs", "ignored", "gaps", "dups", "heartbeats", "eos", "trunc")] + [len(m.drops), len(m.orders_tx), m.st["far"]])]}
    for tag, g in got.items():
        w = want[tag]
        if g != w:
            i = next((i for i, (a, b) in enumerate(zip(g, w)) if a != b), min(len(g), len(w)))
            print(f"FAIL model, {folder}: {tag} number {i}: {g[i:i + 1]}, expected {w[i:i + 1]} ({len(g)} against {len(w)})")
            return 1
    print(f"model {m.st['msgs']}")
    return 0


def job(build, seed, messages, dump):
    """(build, output, error text or None, messages the Python model has checked)"""
    folder = os.path.join(OUT, f"{build}-{seed}") if dump else None
    if folder:
        shutil.rmtree(folder, ignore_errors=True)
    p = subprocess.run([os.path.join(HERE, "build", build, "storm"), "run", str(seed), str(messages)] + ([folder] if folder else []), capture_output=True, text=True)
    text, done = p.stdout, 0
    if p.returncode:
        return build, text, (text[text.find("FAIL"):] if "FAIL" in text else text[-300:] + p.stderr[-800:]) + f"\n(build/{build}/storm run {seed} {messages}: exit code {p.returncode})", 0
    if folder:
        env = dict(os.environ, SYM_W=str(BUILDS[build][3]), ORD_AW=str(BUILDS[build][4]))
        for ep in sorted(os.listdir(folder), key=int):
            q = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--model", os.path.join(folder, ep)], env=env, capture_output=True, text=True)
            if q.returncode:
                return build, text, q.stdout[-800:] + q.stderr[-800:], done
            done += int(q.stdout.split()[-1])
        shutil.rmtree(folder)
    return build, text, None, done


def table(c, kind, rows, cols):
    print(f"  {kind:<37}" + "".join(f"{x:>12}" for x in cols[1]))
    for key, name in rows:
        print(f"  {name:<37}" + "".join(f"{sum(c[k] for k in c if match(k, key, col)):>12,}" for col in cols[0]))


def match(k, key, col):
    w = k.split()
    return w[:len(key)] == list(key) and col(w)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", metavar="FOLDER")
    ap.add_argument("--messages", type=int, default=600_000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("builds", nargs="*", default=list(BUILDS))
    a = ap.parse_args()
    if a.model:
        return model_check(a.model)
    todo, seed = [], a.seed
    for b in a.builds:
        n, share, dump, *_ = BUILDS[b]
        for i in range(n):
            todo.append((b, seed, int(a.messages * share), False))
            seed += 1
        if dump:
            todo += [(b, seed + i, dump, True) for i in range(2)]
            seed += 2
    os.makedirs(OUT, exist_ok=True)
    t0, bad = time.time(), 0
    cover = {b: collections.Counter() for b in a.builds}
    most = {b: collections.Counter() for b in a.builds}
    with ThreadPoolExecutor(a.j) as pool:
        for build, text, err, done in pool.map(lambda j: job(*j), sorted(todo, key=lambda j: j[3])):
            if err:
                bad += 1
                print(f"{build}: {err}\n", flush=True)
                continue
            for line in text.splitlines():
                key, _, n = line.rpartition(" ")
                if key.startswith("max "):
                    most[build][key[4:]] = max(most[build][key[4:]], int(n))
                else:
                    cover[build][key] += int(n)
            cover[build]["count model"] += done
    if bad:
        print(f"{bad} of {len(todo)} runs FAILED")
        return 1
    n = lambda b, k: cover[b][f"count {k}"]
    print(f"{'build':<9}{'messages':>12}{'cycles':>13}{'episodes':>10}{'orders':>9}{'lost':>7}{'rejects':>9}{'table full':>12}{'Python':>9}{'resets':>8}   most waiting: orders, messages; most on one level: orders, shares")
    for b in a.builds:
        print(f"{b:<9}{n(b, 'messages'):>12,}{n(b, 'cycles'):>13,}{n(b, 'episodes'):>10}{n(b, 'orders'):>9,}{n(b, 'lost'):>7,}{n(b, 'rejects'):>9,}{n(b, 'full_table'):>12,}{n(b, 'model'):>9,}{n(b, 'busy_resets'):>8,}"
              f"   {most[b]['waiting_orders']}, {most[b]['held_messages']}; {most[b]['level_orders']:,}, {most[b]['level_shares']:,}")
    one = [b for b in a.builds if b != "two"]
    if not one:
        return 0
    c = sum((cover[b] for b in one), collections.Counter())
    dist = [lambda w, d=d: w[4] == str(d) for d in range(1, 5)]
    print("\nmessages that met on the same set of the order table, by the cycles between them")
    table(c, "written by", [(("slot", k), v) for k, v in WRITERS.items()], (dist, ["1", "2", "3", "4"]))
    print("the same for price levels: the next hit on")
    table(c, "", [(("level", x, y), f"{p}, {q}") for x, p in zip("apw", ("add", "part", "whole order")) for y, q in zip("apw", ("add", "part", "whole order"))],
          ([lambda w, r=r: w[3] == r and w[4] == "1" for r in ("level", "better", "worse", "opposite", "stock")], ["same level", "better", "worse", "other side", "other stock"]))
    print("refused, and why (in brackets: with a full table)")
    for t in "AFECXDU":
        print(f"  {t} " + "  ".join(f"{REASONS[r]} {c[f'reason {t} {r}']:,} ({c[f'full {t} {r}']:,})" for r in sorted(CAN[t])))
    print("refused for one reason although a second one held as well: " + ", ".join(f"{REASONS[v]} before {REASONS[w]} {sum(c[f'both {t} {v} {w}'] for t in 'AFECXDU'):,}"
          for v in range(2, 9) for w in range(3, 9) if any(possible(f"both {t} {v} {w}") for t in "AFECXDU")))
    print("replaces that only took the old order out: " + ", ".join(f"{REASONS[r]} {c[f'half {r}']:,}" for r in (4, 5, 6, 7)))
    print("orders and risk rejects, by the message that caused them: " + ", ".join(f"{'U without a new order' if t == 'H' else t} {c[f'fire {t}']:,}" for t in "AFECXDUH"))
    print("risk rejects, by reason: " + ", ".join(f"{name} {c[f'risk {i}']:,}" for i, name in enumerate(("size", "price collar", "exposure", "kill switch"))))
    print(f"refused for its price, although the price is a level of another stock: A and F {c['window A']:,}, U {c['window U']:,};  updates after which only the guard against a crossed book held an order back: {c['guard held']:,}")
    print("runs of hits on one level in consecutive cycles: " + ", ".join(f"{(1 << i - 1) + 1} or more {sum(c[f'run {1 << k}'] for k in range(i, 9)):,}" for i in range(1, 7)))
    print("new orders, by the number of others in their set")
    table(c, "", [(("set", k, str(i)), f"{v}, {i}") for k, v in NEW.items() for i in range(5) if possible(f"set {k} {i} 1") or i == 0],
          ([lambda w, r=r: w[3] == str(r) for r in range(4)], ["taken", "same ref", "same key", "set full"]))
    for x, text in enumerate(("the last place of a set goes to a new order, 1 to 4 cycles after it was given back", "a new order is refused, 1 to 4 cycles after the last place of its set was taken")):
        print(f"{text}: " + "; ".join(f"{v} " + ", ".join(f"{c[f'last {x} {k} {d}']:,}" for d in range(1, 5)) for k, v in NEW.items() if possible(f"last {x} {k} 3")))
    missing, sizes = 0, {}
    for b in one:
        sizes.setdefault(BUILDS[b][3:], []).append(b)               # fast and checked are the same design
    for names in sizes.values():
        c = collections.Counter()
        for b in names:
            c.update(cover[b])                                      # not +, which forgets what has never come up
        keys = [k for k in c if possible(k)]
        never = [k for k in keys if not c[k]]
        odd = [k for k in c if c[k] and not possible(k) and k.split()[0] not in ("count", "run")]      # more than 32 hits in a row are just not asked for
        least = min(keys, key=lambda k: c[k])
        missing += len(never) + len(odd)
        print(f"{' and '.join(names)}: {len(keys) - len(never)} of {len(keys)} possible situations produced, the rarest ({least}) {c[least]} times" + (f"; missing: {never[:20]}" if never else "")
              + (f"; possible() is wrong about {odd[:20]}" if odd else ""))
    print(f"{sum(n(b, 'messages') for b in a.builds):,} messages, no difference, {time.time() - t0:.0f} s")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
