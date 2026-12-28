#!/usr/bin/env python3
"""Runs the parts of the MoldUDP64 tests side by side, adds up what they have covered, and lets the Python model work out some of it again.

  run.py packets [--share S]                every short sequence of packets through the framer and the C++ port (packets.cpp).  S below 1: only that part of them
  run.py line [--messages N] [--seed S]     random traffic over a bad line through the whole pipeline (line.cpp), N messages per process
  run.py loss FOLDER ...                    the windows of tests/moonshot/real_windows.sh, each time without one packet (loss.cpp); RTL and Python model on some of these
  run.py --model FILE                       the Python model (MODEL_DIR/itch50.py if set) on a file written by `packets noise`

-j N: so many processes at a time.  Exit code 0: no difference, and every kind of packet has come up.
"""
import argparse
import collections
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.environ.get("BUILD", os.path.join(HERE, "build"))
OUT = os.path.join(HERE, "out")
MODEL = os.path.join(HERE, "..", "..", "model")
PARTS = {"first": 1, "resets": 1, "triples": 12, "pairs": 16, "single": 10}      # so that each takes some seconds
NOISE, NOISE_MODEL = (6, 100_000), (4, 20_000)                       # seeds, packets
LINE = {"checked": (4, 1.0, "3", "12"), "two": (4, 1.0, "3", "12"), "small": (4, 1.0, "1", "8")}      # processes, share of the messages, SYM_W, ORD_AW
KINDS = {"0": "heartbeat", "1": "end of session", "2": "data"}
WHERE = {"0": "behind", "1": "as expected", "2": "ahead", "3": "partly behind", "4": "far ahead, not used", "5": "far ahead, confirmed"}
WHOLE = {"0": "whole", "1": "cut behind a message", "2": "cut before the first"}
# of loss.cpp, for each lost packet: its number, messages about watched stocks in it; then up to the end of the window: such messages, how many of them about the stocks of the lost packet,
# time in ns, after how many of them a best price is wrong, after how many it is one at which nobody has an order, time of the last wrong one; at the end: orders that are gone, orders
# that are missing, stocks with a wrong best price, with one at which nobody has an order, with a trigger used up by such an order; orders due, missing, too many, with nothing for sale
COLUMNS = "packet held steps own span wrong gone last ghosts holes off ghost_top stuck orders missing more empty".split()


def call(cmd, **kw):
    return subprocess.run(list(map(str, cmd)), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)


def together(jobs, work, n):
    """Results in the order of the jobs; None for one that failed, which is printed."""
    out = []
    with ThreadPoolExecutor(n) as pool:
        for job, (err, res) in zip(jobs, pool.map(work, jobs)):
            if err:
                print(f"{job if isinstance(job, str) else ' '.join(map(str, job))}: {err[-3000:]}", flush=True)
            out.append(None if err else res)
    if None in out:
        print(f"{out.count(None)} of {len(out)} runs FAILED")
        sys.exit(1)
    return out


def coverage(texts):
    """Sums of the counts by kind of packet; False if one that is possible has not come up."""
    c, complete = collections.Counter(), True
    for t in texts:
        for k, v in re.findall(r" (\d{3}|foreign|damaged)=(\d+)", t):
            c[k] += int(v)
    for k in KINDS:
        for w in WHERE:
            for h in WHOLE:
                n = c[k + w + h]
                possible = (k == "2" and (w not in "35" or h != "2")) or (k != "2" and w not in "35" and h == "0")      # one that is partly behind has two messages or more, one that confirms has one
                if possible or n:
                    print(f"  {KINDS[k]}, {WHERE[w]}, {WHOLE[h]}: {n:,}" + ("" if possible else "  IMPOSSIBLE") + ("" if n else "  MISSING"))
                complete &= possible == bool(n)
    print(f"  not for this design: {c['foreign']:,}; damaged: {c['damaged']:,}")
    return complete and c["foreign"] and c["damaged"]


# ------------------------------------------------------------------------------------------------ packets
def model_check(path):
    sys.path.insert(0, os.environ.get("MODEL_DIR") or MODEL)
    import itch50 as I
    data, at, n, m = open(path, "rb").read(), 0, 0, I.Model(I.Cfg())
    while at < len(data):
        ln, = struct.unpack_from("<I", data, at)
        at += 4
        if ln:
            try:
                m.process_frame(data[at:at + ln])
            except (IndexError, ValueError, struct.error) as e:
                print(f"FAIL model, packet {n}: {e!r}")
                return 1
            at, n = at + ln, n + 1
            continue
        want = struct.unpack_from("<10I", data, at)
        s = m.st
        got = tuple(s[k] for k in ("frm_good", "frm_bad", "msgs", "gaps", "dups", "heartbeats", "eos", "trunc", "far")) + (zlib.crc32(b"".join(struct.pack(">H", len(x)) + x for x in m.emitted)),)
        if got != want:
            print(f"FAIL model, packets up to {n}: {got}, expected {want}")
            return 1
        at, m = at + 40, I.Model(I.Cfg())
    print(f"model {n}")
    return 0


def packets(a):
    exe = os.path.join(BUILD, "packets", "packets")
    jobs = [(m, p, max(n, round(n / a.share))) for m, n in PARTS.items() for p in range(n)] + [("numbers",)]
    jobs += [("noise", s + 1, int(NOISE[1] * a.share)) for s in range(NOISE[0])]
    jobs += [("noise", s + 101, int(NOISE_MODEL[1] * a.share), os.path.join(OUT, f"noise{s}.bin")) for s in range(NOISE_MODEL[0])]

    def work(job):
        p = call([exe, *job])
        if p.returncode or "no difference" not in p.stdout:
            return p.stdout or f"exit code {p.returncode}", None
        if len(job) < 4:
            return None, p.stdout
        q = call([sys.executable, "-B", os.path.abspath(__file__), "--model", job[3]])
        os.remove(job[3])
        return (q.stdout, None) if q.returncode else (None, p.stdout + q.stdout)

    n = collections.Counter()
    t0, res = time.time(), together(jobs, work, a.j)
    for job, text in zip(jobs, res):
        n[job[0]] += int(re.match(r"\w+ (\d+)", text)[1])
        n["cycles"] += int(re.search(r"(\d+) cycles", text)[1])
        n["model"] += sum(map(int, re.findall(r"^model (\d+)", text, re.M)))
    print(f"every single packet {n['single']:,}, every pair {n['pairs']:,}, every three {n['triples']:,}, every pair behind a reset {n['first']:,}, resets in and behind a packet {n['resets']:,}, numbers {n['numbers']:,}, random packets {n['noise']:,} "
          f"(Python model: {n['model']:,}); {n['cycles']:,} cycles, {time.time() - t0:.0f} s: no difference\nrandom packets by kind:")
    return 0 if coverage(res) else 1


# ------------------------------------------------------------------------------------------------ line
def line(a):
    jobs, seed = [], a.seed
    for b, (n, share, *_) in LINE.items():
        jobs += [(b, seed + i, int(a.messages * share)) for i in range(n)]
        seed += n
        if b != "two":                                               # shorter ones, whose episodes go through the Python model as well
            jobs += [(b, seed + i, a.messages // 10, os.path.join(OUT, f"{b}{i}")) for i in range(2)]
            seed += 2

    def work(job):
        if len(job) > 3:
            shutil.rmtree(job[3], ignore_errors=True)
        p = call([os.path.join(BUILD, job[0], "line"), "run", *job[1:]])
        if p.returncode or "no difference" not in p.stdout:
            return p.stdout or f"exit code {p.returncode}", None
        if len(job) < 4:
            return None, p.stdout
        text = p.stdout
        for ep in sorted(os.listdir(job[3]), key=int):
            q = call([sys.executable, "-B", os.path.join(HERE, "..", "random", "storm.py"), "--model", os.path.join(job[3], ep)], env=dict(os.environ, SYM_W=LINE[job[0]][2], ORD_AW=LINE[job[0]][3]))
            if q.returncode:
                return q.stdout, None
            text += q.stdout
        shutil.rmtree(job[3])
        return None, text

    t0, res = time.time(), together(jobs, work, a.j)
    print(f"{'build':<9}{'messages':>12}{'packets':>11}{'episodes':>10}{'orders':>9}{'unknown':>10}{'resets':>8}{'cycles':>14}{'Python':>10}")
    for b in LINE:
        n = collections.Counter()
        for job, text in zip(jobs, res):
            if job[0] == b:
                n.update({k: int(v) for v, k in re.findall(r"(\d+) (messages|packets|episodes|orders|unknown|resets|cycles)", text)})
                n["model"] += sum(map(int, re.findall(r"^model (\d+)", text, re.M)))
        print(f"{b:<9}{n['messages']:>12,}{n['packets']:>11,}{n['episodes']:>10,}{n['orders']:>9,}{n['unknown']:>10,}{n['resets']:>8,}{n['cycles']:>14,}{n['model']:>10,}")
    print("unknown: messages about an order that the receiver does not have.  Packets by kind:")
    ok = coverage(res)
    print(f"no difference, {time.time() - t0:.0f} s")
    return 0 if ok else 1


# ------------------------------------------------------------------------------------------------ loss
def summary(rows, name, lost):
    n = len(rows)
    s = {k: sum(r[k] for r in rows) for k in COLUMNS}
    some = {k: sum(r[k] > 0 for r in rows) for k in COLUMNS}
    pc = lambda x, y=n: f"{100 * x / y:.1f} %"
    own = f", of those of the stocks in the lost packet {pc(s['wrong'], s['own'])}" if lost else ""
    print(f"""{name}; the window goes on for {statistics.median(r['span'] for r in rows) / 1e9:.1f} s more (median)
  a wrong best price at some time          {some['wrong']:,} ({pc(some['wrong'])}); behind {pc(s['wrong'], s['steps'])} of all later book changes{own}
  at the end of the window:
    orders in the book that are gone       {some['ghosts']:,} ({pc(some['ghosts'])}), {s['ghosts']:,} orders
    orders missing in the book             {some['holes']:,} ({pc(some['holes'])}), {s['holes']:,} orders
    a wrong best price                     {some['off']:,} ({pc(some['off'])})
    one at which nobody has an order       {some['ghost_top']:,} ({pc(some['ghost_top'])})
    trigger used up by such an order       {some['stuck']:,} ({pc(some['stuck'])})
  orders: {s['orders']:,} due after the loss, {s['missing']:,} missing after {some['missing']:,} ({pc(some['missing'])}), {s['more']:,} too many after {some['more']:,}, {s['empty']:,} with nothing for sale at their price""")


def loss(a):
    exe, folders = os.path.join(BUILD, "loss"), [f.rstrip("/") for f in a.folders]
    if not folders or not all(os.path.exists(os.path.join(f, "expected.txt")) for f in folders):
        print("no windows; tests/moonshot/real_windows.sh build <Nasdaq daily file> makes them")
        return 2
    parts = 3
    jobs = [(how, f, p, parts) for how in ("go", "reset") for f in folders for p in range(parts)]

    def work(job):
        p = call([exe, *job])
        m = re.search(r"^packets (\d+) steps \d+ asked (\d+) later (.+)$", p.stdout, re.M)
        if p.returncode or not m:
            return p.stdout or f"exit code {p.returncode}", None
        return None, (int(m[1]), {k: int(v) for k, v in re.findall(r"(\S+)=(\d+)", m[3])}, [dict(zip(COLUMNS, map(int, x.split()))) for x in p.stdout.splitlines()[:-1]])

    t0, res = time.time(), together(jobs, work, a.j)
    rows, packets_, later = collections.defaultdict(list), {}, {}
    for (how, f, *_), (n, x, r) in zip(jobs, res):
        rows[how, f] += r
        packets_[f], later[f] = n, x
    print(f"{'window':<10}{'packets':>10}{'move the book':>15}{'seconds':>9}{'gone order left':>17}{'wrong best price':>18}{'nobody there':>14}{'trigger used up':>17}{'orders missing':>16}{'too many':>10}")
    for f in folders:
        r = rows["go", f]
        some = lambda k: f"{100 * sum(x[k] > 0 for x in r) / len(r):.1f} %"
        print(f"{os.path.basename(f):<10}{packets_[f]:>10,}{len(r):>15,}{max(x['span'] for x in r) / 1e9:>9.1f}{some('ghosts'):>17}{some('off'):>18}{some('ghost_top'):>14}{some('stuck'):>17}"
              f"{sum(x['missing'] for x in r):>16,}{sum(x['more'] for x in r):>10,}")
    total = sum(packets_.values())
    go, reset = ([x for f in folders for x in rows[how, f]] for how in ("go", "reset"))
    summary(go, f"one packet lost that moves the design's book: {len(go):,} of {total:,} packets, {sum(x['held'] for x in go) / len(go):.2f} messages about watched stocks in each", True)
    summary(reset, f"a reset at the gap instead: every 400th packet, {len(reset):,}", False)
    late = sum(map(collections.Counter, later.values()), collections.Counter())
    print("the same packet on a second line, so many us later, would still fill the gap: " + ", ".join(f"{k}: {100 * v / len(go):.0f} %" for k, v in late.items()))

    # the packet that costs most: orders first, then a trigger that is used up, then the wrong best prices.  The RTL has to lose the same orders without it
    worst = {f: max(rows["go", f], key=lambda x: (x["missing"] + x["more"], x["stuck"], x["wrong"])) for f in folders}

    def rtl(f):
        p = call([os.path.join(BUILD, "fast", "line"), "window", f, worst[f]["packet"]])
        m = re.search(r"(\d+) gaps, (\d+) orders.*no difference$", p.stdout.strip())
        return (p.stdout or f"exit code {p.returncode}", None) if p.returncode or not m else (None, (int(m[1]), int(m[2])))

    bad = 0
    for f, (gaps, n) in zip(folders, together(folders, rtl, a.j)):
        w, all_of_them = worst[f], sum(x.startswith("ORD") for x in open(os.path.join(f, "expected.txt")))
        same = (gaps, n) == (1, all_of_them - w["missing"] + w["more"])
        bad += not same
        print(f"RTL, {os.path.basename(f)} without packet {w['packet']}: {n} orders instead of {all_of_them}" + ("" if same else "  DIFFERS"))

    # and the Python model has to come to the same counts: for this packet, three others that leave something behind, and one reset
    from recount import COLUMNS as counts                            # not above: this loads the model, and --model may want another one

    def again(f):
        left = [r for r in rows["go", f] if r["ghosts"] or r["holes"] or r["off"]]
        some = [("go", r) for r in [worst[f]] + [left[len(left) * k // 4] for k in (1, 2, 3)]] + [("reset", rows["reset", f][len(rows["reset", f]) // 2])]
        p = call([sys.executable, "-B", os.path.join(HERE, "recount.py"), f, *(f"{how}:{r['packet']}" for how, r in some)])
        got = [list(map(int, x.split())) for x in p.stdout.splitlines()] if p.returncode == 0 else []
        want = [[r[k] for k in counts] for _, r in some]
        return (None, len(some)) if got == want else (f"{p.stdout}\nloss.cpp: {want}", None)

    print(f"Python model: the same counts for {sum(together(folders, again, a.j))} of the losses\n{time.time() - t0:.0f} s")
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="?", choices=("packets", "line", "loss"))
    ap.add_argument("folders", nargs="*")
    ap.add_argument("--model", metavar="FILE")
    ap.add_argument("--share", type=float, default=1.0)
    ap.add_argument("--messages", type=int, default=400_000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    a = ap.parse_args()
    if a.model:
        return model_check(a.model)
    if not a.what:
        ap.error("packets, line or loss?")
    os.makedirs(OUT, exist_ok=True)
    return {"packets": packets, "line": line, "loss": loss}[a.what](a)


if __name__ == "__main__":
    sys.exit(main())
