"""Old against new hold FIFO (promises: head of miter.sv).  Started by the Makefile.

    prove.py check       promises 1 to 3                       prove.py faults      promise 4
    prove.py both        packets that are good and damaged at once: where do the two differ?  Not promised, the exit code only says that there was an answer
OLD and NEW: the two files mdp_pkt_fifo.sv.  Needs yosys and yosys-smtbmc 0.72 with yices in PATH.
"""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, "build")
OLD, NEW = os.environ["OLD"], os.environ["NEW"]
SIZES = {"344x128": (344, 7), "408x256": (408, 8), "69x64": (69, 6), "8x8": (8, 3), "8x4": (8, 2)}

SAME = "SAME"
F = [
    ("if (is_1st) head <= wr_data;", "", "first word not into its register"),
    ("if (is_2nd) nxt  <= wr_data;", "", "second word not into its register"),
    ("if (is_2nd) nxt  <= wr_data;", "if (put) nxt <= wr_data;", "newest word into the register of the second one"),
    ("if (is_2nd) nxt  <= wr_data;", "if (is_2nd && !wr_commit) nxt <= wr_data;", "second word not kept if its packet ends with it"),
    ("if (is_2nd) nxt  <= wr_data;", "if (is_2nd && !vis_q) nxt <= wr_data;", "second word not kept behind a good one"),
    ("head <= is_2nd ? wr_data : nxt;", "head <= nxt;", "second word not forwarded"),
    ("head <= is_2nd ? wr_data : nxt;", "head <= third;", "second word skipped"),
    ("nxt  <= is_3rd ? wr_data : third;", "nxt  <= third;", "third word not forwarded"),
    ("nxt  <= is_3rd ? wr_data : third;", "nxt  <= put ? wr_data : third;", "every word taken for the third one"),
    ("nxt  <= is_3rd ? wr_data : third;", "if (!wr_abort) nxt <= is_3rd ? wr_data : third;", "register stands still in the cycle of an abort"),
    ("nxt  <= is_3rd ? wr_data : third;", "if (!full) nxt <= is_3rd ? wr_data : third;", "register stands still while the FIFO is full"),
    ("is_2nd = put && (wp == rp_p1);", "is_2nd = wr_en && (wp[AW-1:0] == rp_p1[AW-1:0]);", "SAME: second word compared without the top bit, lost words included"),
    ("is_3rd = put && (wp[AW-1:0] == rp_p2);", "is_3rd = wr_en && (wp[AW-1:0] == rp_p2);", "SAME: a word that finds no place taken for the third one"),
    ("is_3rd = put && (wp[AW-1:0] == rp_p2);", "is_3rd = put && (wp[AW-2:0] == rp_p2[AW-2:0]);", "third word compared without its top bit"),
    ("third  = mem[rp_p2];", "third  = mem[rp_p1[AW-1:0]];", "second word read again"),
    ("rp_p2 <= AW'(2);", "rp_p2 <= AW'(1);", "address of the third word wrong after a reset"),
    ("rp_p2 <= AW'(2);", "", "address of the third word survives a reset"),
    ("rp_p2 <= rp_p2 + 1'b1;", "if (!wr_abort) rp_p2 <= rp_p2 + 1'b1;", "address of the third word stands still in the cycle of an abort"),
    ("rp_p2 <= rp_p2 + 1'b1;", "rp_p2 <= (&rp_p2) ? AW'(1) : rp_p2 + 1'b1;", "address of the third word wrong behind the end of the memory"),
    ("any_q <= wr_abort ? vis_n : any_n;", "any_q <= any_n;", "damaged words still count"),
    ("if (wr_commit) cp <= wp_n;", "if (wr_commit) cp <= wp;", "word of the last cycle left out"),
]


def sh(cmd, limit, log):
    """Exit code, or None if there was no answer in time."""
    with open(log, "w") as f:
        q = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=HERE, start_new_session=True)
        try:
            return q.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            return None
        finally:
            try:
                os.killpg(q.pid, 9)
            except ProcessLookupError:
                pass


def build(name, size, new=NEW, opt=""):
    out = os.path.join(BUILD, name)
    os.makedirs(out, exist_ok=True)
    text = open(OLD, encoding="utf-8").read()
    if text.count("module mdp_pkt_fifo ") != 1 or "rp_p2" in text or "rp_p2" not in open(new, encoding="utf-8").read():
        raise SystemExit("OLD and NEW are not the FIFO before and after the commit")
    old = os.path.join(out, "old.sv")
    open(old, "w", encoding="utf-8").write(text.replace("module mdp_pkt_fifo ", "module mdp_pkt_fifo_old "))
    w, aw = SIZES[size]
    script = (f"read_slang -DSYNTHESIS {opt} -G W={w} -G AW={aw} --top hold_miter {old} {new} miter.sv; "
              f"prep -top hold_miter; flatten; opt -full; async2sync; dffunmap; opt_clean; write_smt2 -wires {out}/m.smt2")
    if sh(["yosys", "-q", "-p", script], 300, f"{out}/yosys.txt") != 0:
        raise SystemExit(f"{name}: yosys failed, see {out}/yosys.txt")
    return out


def part(out, kind, steps, limit=900):
    """(verdict, text): True proved or all reached, False refuted or not reached, None no answer."""
    log = f"{out}/{kind}.txt"
    rc = sh(["yosys-smtbmc", "--noprogress", "-s", "yices", "-t", str(steps), *{"base": [], "step": ["-i"], "cover": ["-c"]}[kind], "--dump-vcd", f"{out}/{kind}.vcd", f"{out}/m.smt2"], limit, log)
    text = open(log).read()
    if rc is None or "Status: " not in text:
        return None, "no answer"
    n = len(set(re.findall(r"Reached cover statement in step \d+ at \S+ (\S+)", text)))
    bad = sorted(set(re.findall(r"(?:Assert failed in|Unreached cover statement at) \S+ (\S+)", text)))
    return "Status: PASSED" in text, " ".join([f"{n} situations reached"] * (kind == "cover") + bad)


def check(jobs):
    runs = [(s, "base", 24 if s in ("8x8", "8x4") else 4) for s in SIZES] + [(s, "step", 2) for s in SIZES] + [(s, "cover", 24) for s in ("8x8", "8x4")]
    with ThreadPoolExecutor(jobs) as pool:
        outs = dict(zip(SIZES, pool.map(lambda s: build(s, s), SIZES)))

        def one(job):
            size, kind, steps = job
            t = time.time()
            v, text = part(outs[size], kind, steps)
            print(f"{ {True: 'ok       ', False: 'FAILED   ', None: 'NO ANSWER'}[v]} {size:8} {kind:5} {time.time() - t:5.0f} s  {text}", flush=True)
            return v is True
        ok = all(list(pool.map(one, runs)))
    print("all proved" if ok else "NOT ALL PROVED")
    return ok


def fault(k):
    old, new, what = F[k]
    text = open(NEW, encoding="utf-8").read()
    if text.count(old) != 1:
        return False, what, f"cannot be planted: {text.count(old)} places"
    d = os.path.join(BUILD, f"fault_{k}")
    os.makedirs(d, exist_ok=True)
    copy = os.path.join(d, "mdp_pkt_fifo.sv")
    open(copy, "w", encoding="utf-8").write(text.replace(old, new))
    if what.startswith(SAME):
        got = [part(build(f"fault_{k}_{s}", s, copy), *p) for s in ("8x8", "8x4") for p in (("base", 24), ("step", 2))]
        return all(v is True for v, _ in got), what, "proved the same" if all(v is True for v, _ in got) else "NOT THE SAME " + " ".join(t for _, t in got)
    v, text = part(build(f"fault_{k}", "8x8", copy, "-DPORTS"), "base", 24)
    return v is False and all(p.startswith("a_") for p in text.split()), what, text or "NOT NOTICED"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("what", choices=("check", "faults", "both"))
    a.add_argument("-j", type=int, default=4)
    a = a.parse_args()
    if a.what == "check":
        return 0 if check(a.j) else 1
    if a.what == "both":
        v, text = part(build("both", "8x8", opt="-DBOTH_ENDS -DPORTS"), "base", 16)
        print({True: "no difference in 16 cycles", False: f"they differ: {text}", None: text}[v])
        return 0 if v is not None else 1
    with ThreadPoolExecutor(a.j) as pool:
        res = list(pool.map(fault, range(len(F))))
    for good, what, text in res:
        print(f"{'ok  ' if good else 'FAIL'} {what}: {text}")
    print(f"{sum(g for g, *_ in res)} of {len(res)} as promised")
    return 0 if all(g for g, *_ in res) else 1


if __name__ == "__main__":
    sys.exit(main())
