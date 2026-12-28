#!/usr/bin/env python3
"""What does each forwarding path of the order book cost in LUTs?  An estimate with Yosys.   (docs/research/GAPS.md, gap 1)

  area.py run [-j N] [BOOK ...]     synthesise the books of ../stall/books.py, book alone, 7 series, in four flows, and print the table
  area.py table                     print it again from out/

Yosys gives the same count for the same design every time, with other names for all wires and cells too.  So there is no noise to measure, and a second run
proves nothing.  Instead every book goes through four ways of mapping, and two books are compared within each of them: a difference counts if all four agree.
Not Vivado, no placement, no clock speed.
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "stall"))
import books  # noqa: E402

BOOKS = ("today", "today-order", "today-top", "today-both", "run31")            # run31: a control, see RUN31
SAY = {"today": "forwards", "today-order": "waits for the order table", "today-top": "waits for the top of book", "today-both": "waits for both",
       "run31": "control: the book of run 31"}
RUN31 = "6e9c536"                               # its book had 11,260 LUTs in Vivado, today's (run 33) has 12,094: does Yosys see the difference?
VIVADO = {"today": 12094, "run31": 11260}      # syn/runs/33-trading-halts and 31-replace-takes-old, utilization.rpt, u_book, post-route
FLOWS = {"default": "", "no wide muxes": "-nowidelut", "hard muxes from 5 inputs": "-widemux 5", "flops in the mapping": "-dff"}
SIZE = {"SYM_W": 3, "ORD_AW": 12}              # as built, see mdp_itch_top
LUTRAM = {"RAM32X1S": 1, "RAM32X1D": 2, "RAM32M": 4, "RAM64X1S": 1, "RAM64X1D": 2, "RAM64M": 4, "RAM128X1S": 2, "RAM128X1D": 4, "RAM256X1S": 4, "SRL16E": 1, "SRLC32E": 1}


def count(cells):
    n = {"logic": 0, "lutram": 0, "ff": 0, "carry": 0, "ramb36": 0, "ramb18": 0, "dsp": 0}
    for t, k in cells.items():
        if re.fullmatch(r"LUT[1-6]|INV", t):
            n["logic"] += k
        elif t in LUTRAM:
            n["lutram"] += k * LUTRAM[t]
        elif re.fullmatch(r"FD[RSCP]E(_1)?", t):
            n["ff"] += k
        elif t == "CARRY4":
            n["carry"] += k
        elif t.startswith("RAMB"):
            n["ramb36" if "36" in t else "ramb18"] += k
        elif t.startswith("DSP"):
            n["dsp"] += k
        elif t not in ("MUXF7", "MUXF8", "BUFG", "IBUF", "OBUF"):
            raise SystemExit(f"area.py: unknown cell {t}, not counted")
    return n


def path(book, flow):
    return os.path.join(HERE, "out", f"{book}.{list(FLOWS).index(flow)}")


def synth(job):
    book, flow = job
    src, out = os.path.join(HERE, "build", book), path(book, flow)
    par = " ".join(f"-G {k}={v}" for k, v in SIZE.items())
    script = (f"read_slang --unroll-limit 20000 -DSYNTHESIS {par} --top mdp_itch_book {src}/mdp_itch_book.sv; "
              f"synth_xilinx -family xc7 -flatten -noiopad -noclkbuf -nodsp {FLOWS[flow]} -top mdp_itch_book; check; tee -q -o {out}.json stat -json")
    t = time.time()
    p = subprocess.run(["yosys", "-Q", "-T", "-l", out + ".log", "-p", script], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"{book}, {flow}: yosys failed\n" + (p.stderr or p.stdout)[-1500:])
    return time.time() - t


def load(book, flow):
    with open(path(book, flow) + ".json", encoding="utf-8") as fh:
        c = json.load(fh)["design"]["num_cells_by_type"]
    return count({k: v if isinstance(v, int) else v["count"] for k, v in c.items()})


def table():
    res = {(b, f): load(b, f) for b in BOOKS for f in FLOWS if os.path.exists(path(b, f) + ".json")}
    lut = {k: r["logic"] + r["lutram"] for k, r in res.items()}
    print(f"{'LUTs, memories included':30}" + "".join(f"{f:>26}" for f in FLOWS))
    for b in BOOKS:
        print(f"{SAY[b]:30}" + "".join(f"{lut[b, f]:26,}" if (b, f) in lut else f"{'-':>26}" for f in FLOWS))
    print("\ndefault flow:" + "".join(f"\n  {SAY[b]:30} " + ", ".join(f"{k} {v:,}" for k, v in res[b, 'default'].items()) for b in BOOKS if (b, "default") in res))
    print("\naway from Vivado:" + "".join(f"\n  {SAY[b]:30}" + "".join(f"{100 * (lut[b, f] - v) / v:+25.1f}%" for f in FLOWS if (b, f) in lut) for b, v in VIVADO.items()))
    print(f"\nLUTs that the forwarding book has more than (Vivado, against the control: {VIVADO['today'] - VIVADO['run31']:+,})")
    for b in BOOKS[1:]:
        d = [(lut["today", f] - lut[b, f], lut["today", f]) for f in FLOWS if (b, f) in lut and ("today", f) in lut]
        if d:
            print(f"  {SAY[b]:30}" + "".join(f"{x:+16,} ({100 * x / t:+5.1f} %)" for x, t in d) + ("   all flows agree" if len({x > 0 for x, _ in d}) == 1 and len(d) == len(FLOWS) else "   NO RESULT"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("run", "table"))
    ap.add_argument("book", nargs="*", default=list(BOOKS))
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("--flow", choices=list(FLOWS), help="only this one")
    a = ap.parse_args()
    if a.what == "run":
        os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
        for b in a.book:
            out = os.path.join(HERE, "build", b)
            if b == "run31":
                os.makedirs(out, exist_ok=True)
                with open(os.path.join(out, "mdp_itch_book.sv"), "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(books.source(RUN31, "mdp_itch_book"))
            else:
                books.write(b, out)
        with cf.ThreadPoolExecutor(a.j) as ex:
            jobs = {ex.submit(synth, (b, f)): (b, f) for b in a.book for f in FLOWS if a.flow in (None, f)}
            for j in cf.as_completed(jobs):
                print(f"{', '.join(jobs[j])}: {j.result():.0f} s", flush=True)
    table()
