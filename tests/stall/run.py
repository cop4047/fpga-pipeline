#!/usr/bin/env python3
"""Builds the books, runs them side by side and prints the tables of docs/research/BEFORE_AFTER.md.

  run.py build [BOOK ...]              Verilator builds in build/ (default: all)
  run.py real FOLDER [FOLDER ...]      the Nasdaq windows (tests/moonshot/real_windows.sh)
  run.py synthetic                     made-up traffic
  run.py model FOLDER [FOLDER ...]     today's four books (after `real`) against the timing model ../question/conflicts.py, every book update
  run.py faults                        wrong distances: must give wrong results
  -j N    processes at a time (default: half of the threads)
"""
import array
import concurrent.futures as cf
import os
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
import books  # noqa: E402

WAIT = ("", "-order", "-top", "-both")
OLD, TODAY = ("before",) + tuple("after" + w for w in WAIT), tuple("today" + w for w in WAIT)
AS_COMMITTED = ("before.q6", "after.q6")            # with the message FIFO of the commits: 64 places instead of 128
FAULTS = tuple(f"{b}-{k}" for b in ("after", "today") for k in ("order:3-2", "both:3-2", "top:4-1", "both:4-1"))
SAY = {"before": "one message at a time (bd9f519)", "after": "forwards (deea6a5)", "today": "forwards (today)", "-order": "waits for the order table",
       "-top": "waits for the top of book", "-both": "waits for both"}
PCTS = (50, 99, 99.9, 99.99)


def build(name):
    book, _, q = name.partition(".q")
    out = os.path.join(HERE, "build", name.replace(":", "_"))
    books.write(book, out)
    today = book.startswith("today")
    size = [] if today else ["-GSYM_W=3", "-GORD_AW=12", f"-GMSGQ_AW={q or 7}", "-GORDQ_AW=7"]
    stamp = "mdp_itch_top__DOT__u_book__DOT__" + ("raw_ts" if book == "before" else "w_ts")
    flags = f"-O3 -march=native -std=c++20 -DSTAMP={stamp}" + (" -DTODAY" if today else "")
    rtl = [os.path.join(out, f + ".sv") for f in (books.TODAY if today else books.FILES)]
    cmd = ["verilator", "--cc", "--exe", "--build", "-j", "2", "-O3", "--x-assign", "fast", "--x-initial", "fast", "--assert", "-Wno-fatal", "-CFLAGS", flags, "-GASYNC_CORE=0", *size,
           "--top-module", "mdp_itch_top", "--Mdir", out + "/obj", "-o", "bench", os.path.join(out, "public.vlt"), *rtl, os.path.join(HERE, "bench.cpp")]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise SystemExit(f"{name}: build failed\n" + "\n".join((p.stderr + p.stdout).splitlines()[:30]))
    return name


def sim(job):
    name, folder = job
    key = os.path.basename(os.path.normpath(folder))
    out = os.path.join(HERE, "out", name.replace(":", "_"))
    os.makedirs(out, exist_ok=True)
    want = os.path.join(folder, "expected.txt") if name.startswith("today") else os.path.join(HERE, "out", "old", key + ".txt")
    lat = os.path.join(out, key + ".u32")
    p = subprocess.run([os.path.join(HERE, "build", name.replace(":", "_"), "obj", "bench"), folder, want, lat], capture_output=True, text=True)
    if p.returncode or "msgs=" not in p.stdout:
        return dict(fail=(p.stdout + p.stderr).strip()[-300:] or f"exit code {p.returncode}")
    res = {k: int(v) for k, v in (x.split("=") for x in p.stdout.split())}
    v = array.array("I")
    with open(lat, "rb") as fh:
        v.frombytes(fh.read())
    res["hist"] = {}
    for x in v:
        res["hist"][x] = res["hist"].get(x, 0) + 1
    return res


def expect(folder):
    out = os.path.join(HERE, "out", "old", os.path.basename(os.path.normpath(folder)) + ".txt")
    if not os.path.exists(out):
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "traffic.py"), "old", os.path.join(HERE, "build", "model"), folder, out], check=True)


def prepare(folders):
    os.makedirs(os.path.join(HERE, "out", "old"), exist_ok=True)
    os.makedirs(os.path.join(HERE, "build", "model"), exist_ok=True)
    for f in ("itch50.py", "mdp_model.py"):
        src = subprocess.run(["git", "-C", books.ROOT, "show", f"{books.BEFORE}:model/{f}"], check=True, capture_output=True).stdout
        if src != subprocess.run(["git", "-C", books.ROOT, "show", f"{books.AFTER}:model/{f}"], check=True, capture_output=True).stdout:
            raise SystemExit("the two commits have different models")
        with open(os.path.join(HERE, "build", "model", f), "wb") as fh:
            fh.write(src)
    with cf.ThreadPoolExecutor(6) as few:              # the model of 600,000 messages takes half a gigabyte
        list(few.map(expect, folders))


def pct(h, p):
    left = max(1, -(-sum(h.values()) * round(p * 100) // 10000))
    for x in sorted(h):
        left -= h[x]
        if left <= 0:
            return x


def say(name):
    base, dash, wait = name.partition(".")[0].partition("-")
    return SAY[dash + wait] if wait else SAY[base]


def pooled(rs):
    h = {}
    for r in rs:
        for x, n in r["hist"].items():
            h[x] = h.get(x, 0) + n
    return h


HEAD = "| Book | Book updates | p50 | p99 | p99.9 | p99.99 | max | Messages lost | Longest queue | Wrong results |\n|" + "---|" * 10


def line(name, rs):
    lost, h = sum(r["lost"] for r in rs), pooled(rs)
    figures = " | ".join(["-"] * 5) if lost else " | ".join(str(pct(h, p)) for p in PCTS) + f" | {max(h)}"
    return (f"| {say(name)} | {sum(h.values()):,} | {figures} | " + (f"**{lost:,}** of {sum(r['msgs'] for r in rs):,}, from message {rs[0]['first_lost']}" if lost else "0") +
            f" | {max(r['peak'] for r in rs)} | " + ("not compared" if lost else str(sum(r["wrong"] for r in rs))) + " |")


def run(names, folders, pool):
    jobs = [(n, f) for f in folders for n in names]
    res = dict(zip(jobs, pool.map(sim, jobs)))
    broken = [f"{n} on {f}: {r['fail']}" for (n, f), r in res.items() if "fail" in r]
    if broken:
        raise SystemExit("\n".join(broken))
    return res


def main():
    a, j = sys.argv[1:], max(1, (os.cpu_count() + 1) // 2)
    if "-j" in a:
        k = a.index("-j")
        j = int(a[k + 1])
        del a[k:k + 2]
    if not a or a[0] not in ("build", "real", "synthetic", "model", "faults") or (a[0] in ("real", "model") and len(a) < 2):
        raise SystemExit(__doc__)
    what, rest = a[0], [os.path.abspath(x) if os.path.isdir(x) else x for x in a[1:]]
    pool, bad = cf.ThreadPoolExecutor(j), 0
    made = os.path.join(HERE, "out", "synthetic")
    if what in ("synthetic", "faults") and not os.path.exists(os.path.join(made, "line-replace", "replay.json")):
        subprocess.run([sys.executable, "-B", os.path.join(HERE, "traffic.py"), "synthetic", made], check=True)
    if what == "build":
        for n in cf.ThreadPoolExecutor(max(1, j // 2)).map(build, rest or OLD + TODAY + AS_COMMITTED + FAULTS):
            print("built", n)
        return 0
    if what == "real":
        prepare(rest)
        res = run(OLD + TODAY, rest, pool)
        for names in (OLD, TODAY):
            print(f"\n{len(rest)} folders, cycles of 6.4 ns\n\n{HEAD}")
            for n in names:
                rs = [res[n, f] for f in rest]
                bad += sum(r["wrong"] + r["lost"] for r in rs)
                print(line(n, rs))
        print("\n| Window | Book updates | " + " | ".join(f"{n}: p99" for n in OLD) + " |\n|" + "---|" * (2 + len(OLD)))
        for f in rest:
            print(f"| {os.path.basename(os.path.normpath(f))} | {sum(res['after', f]['hist'].values()):,} | " + " | ".join(str(pct(res[n, f]['hist'], 99)) for n in OLD) + " |")
        for x, y in (("before", "after"), ("after-both", "after"), ("today-both", "today")):
            later = [0, 0]
            for f in rest:
                v = []
                for n in (x, y):
                    v.append(array.array("I"))
                    with open(os.path.join(HERE, "out", n, os.path.basename(os.path.normpath(f)) + ".u32"), "rb") as fh:
                        v[-1].frombytes(fh.read())
                later[0] += sum(p > q for p, q in zip(*v))
                later[1] += sum(p < q for p, q in zip(*v))
            print(f"{x} against {y}: {later[0]:,} updates later, {later[1]:,} earlier")
    elif what == "synthetic":
        quotes = [os.path.join(made, f"quotes{s}") for s in (1, 2, 3, 4)]
        lines = [os.path.join(made, "line-" + k) for k in ("one-order", "trade", "one-stock", "eight-stocks", "replace")]
        prepare(quotes + lines)
        res = run(OLD + TODAY + AS_COMMITTED, quotes + lines, pool)
        for title, fs in [("quotes in bursts, four seeds", quotes)] + [(os.path.basename(f), [f]) for f in lines]:
            print(f"\n**{title}**, cycles of 6.4 ns\n\n{HEAD}")
            for n in OLD + TODAY + AS_COMMITTED:
                rs = [res[n, f] for f in fs]
                bad += sum(r["wrong"] for r in rs)
                key, lost = os.path.basename(fs[0]), any(r["lost"] for r in rs)
                if key != "line-replace" and lost != loses(n, key) or key == "line-replace" and lost and not loses(n, "line-one-order"):
                    print(f"{n}: " + ("messages lost where none may be" if lost else "no message lost where some have to be"))
                    bad += 1
                print(line(n, rs).replace(" |", (", FIFO of 64" if n in AS_COMMITTED else "") + " |", 1))
    elif what == "model":
        sys.path.insert(0, os.path.join(HERE, "..", "question"))
        with cf.ProcessPoolExecutor(min(j, 8)) as procs:
            total = {}
            for rows in procs.map(against_model, rest):
                for n, (k, d) in rows.items():
                    t = total.setdefault(n, [0, 0])
                    t[0], t[1] = t[0] + k, t[1] + d
        for n, (k, d) in total.items():
            print(f"{n}: {k:,} book updates, {d} in another cycle than in the model")
            bad += d
    else:
        fs = [os.path.join(made, x) for x in ("quotes1", "line-one-order", "line-one-stock", "line-replace")]
        prepare(fs)
        res = {}
        jobs = [(n, f) for n in FAULTS for f in fs]
        for (n, f), r in zip(jobs, pool.map(sim, jobs)):
            res.setdefault(n, []).append(r["wrong"] > 0 if "wrong" in r else "cached" in r["fail"])        # the assertions on the cached levels count too
        for n, r in res.items():
            print(f"{n}: " + ("noticed" if any(r) else "NOT NOTICED"))
            bad += not any(r)
    return 1 if bad else 0


def loses(name, traffic):
    """Does this book fall behind full packets of Cancels, one every 3.1 cycles?  One message at a time always does, one that waits for the order table (4 cycles) if all are for
    one order, the others never.  With replaces for one order the first three may."""
    return traffic in ("line-one-order", "line-one-stock", "line-eight-stocks") if name.startswith("before") else name.endswith(("-order", "-both")) and traffic == "line-one-order"


def against_model(folder):
    import conflicts as C
    msgs, seen, free = C.load(folder)
    out = {}
    for n, book in (("today", "forward"), ("today-order", "waits for the order table only"), ("today-top", "waits for the top of book only"), ("today-both", "stall, cautious")):
        mine = C.latencies(msgs, seen, C.run(msgs, seen, free, book))
        v = array.array("I")
        with open(os.path.join(HERE, "out", n, os.path.basename(os.path.normpath(folder)) + ".u32"), "rb") as fh:
            v.frombytes(fh.read())
        out[n] = len(v), sum(x != y for x, y in zip(mine, v)) + abs(len(mine) - len(v))
    return out


if __name__ == "__main__":
    sys.exit(main())
