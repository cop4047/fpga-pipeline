"""Proofs for the order tracker, the numbers and distances of its orders, and the order queue with its output register:  make check | early | faults
A proof has three parts: base (it holds in the first cycles after any start), step (if it holds, it holds one cycle later), cover (the situations it is about can come up)."""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ["SRC"]
TRK, TX, FIFO = "rtl/mdp_order_track.sv", "rtl/mdp_ouch_tx.sv", "rtl/mdp_async_fifo.sv"
SMALL, BUILT = dict(SYM_W=1, EP_W=2, AW=2), dict(SYM_W=3, EP_W=13, AW=10)
TINY = dict(SYM_W=1, EP_W=2, AW=1)                                                # a ring of two places: an order loses its place early enough for a search from the reset
P = {                                                                            # top, design, parameters, parts (kind, solver, steps, limit in s), options
    "track small":     ("track_props", TRK, SMALL, [("base", "yices", 14, 3600), ("step", "yices", 2, 3600), ("cover", "yices", 40, 3600)], ""),
    "track tiny":      ("track_props", TRK, TINY, [("base", "yices", 14, 3600), ("step", "yices", 2, 3600)], ""),
    "track built":     ("track_props", TRK, BUILT, [("base", "bitwuzla", 10, 3600), ("step", "bitwuzla", 2, 3600)], ""),
    "transmitter":     ("tx_props", TX, {}, [("base", "yices", 16, 300), ("step", "yices", 2, 300), ("cover", "yices", 40, 300)], ""),
    "queue 120x128":   ("async_fifo_props", FIFO, dict(W=120, AW=7, REG_OUT=1), [("base", "bitwuzla", 4, 3600), ("step", "bitwuzla", 2, 3600)], ""),
    "queue 4x4":       ("async_fifo_props", FIFO, dict(W=4, AW=2, REG_OUT=1), [("base", "yices", 18, 3600), ("step", "yices", 3, 3600), ("cover", "yices", 34, 3600)], ""),
}
EARLY = {"early answers": (*P["track small"][:3], [("base", "yices", 14, 3600)], "-DEARLY -DPORTS")}                 # judged by the ports, like a planted fault
F = [                                                                            # proof, file, old, new, name
    ("track small", TRK, "known <= ours_q && ", "known <= ", "a foreign token is taken for ours"),
    ("track small", TRK, "id_q != '0 && ", "", "order 0 is known"),
    ("track small", TRK, "id_q <= sent_q && ", "", "an order that has not left is known"),
    ("track small", TRK, " && ((sent_q - id_q) >> AW) == '0;", ";", "an order that has lost its place is known", TINY),
    ("track small", TRK, "(sh_q[31:20] != '0) || ", "", "20 bits of the shares are compared"),
    ("track small", TRK, "sh_q[19:0] > ram_q.live", "sh_q[19:0] >= ram_q.live", "all shares are too many"),
    ("track small", TRK, "sh_q[19:0] > ram_q.live", "sh_q[19:0] > e.live", "the shares are compared with the entry of the record before"),
    ("track small", TRK, "t_v && st != 2'd2 && !fin_q;", "t_v && st != 2'd2;", "an order and a record write at the same time"),
    ("track small", TRK, "t_v && st != 2'd2 && !fin_q;", "t_v && !fin_q;", "the place is given away between look and write"),
    ("track small", TRK, "t_v && st != 2'd2 && !fin_q;", "t_v && st == 2'd0 && !fin_q;", "an order also waits while the RAM reads"),
    ("track small", TRK, "else if (t_go) t_v <= 1'b0;", "else t_v <= 1'b0;", "an order that has to wait is lost"),
    ("track small", TRK, "if (rst)       t_v <= 1'b0;\n        else if (tx_v)", "if (tx_v)", "an order that waits outlives the reset"),
    ("track small", TRK, "fin_q <= (st == 2'd2) && !rst;", "fin_q <= (st == 2'd2);", "a record that writes outlives the reset"),
    ("track small", TRK, "else if (t_go) sent_q <= t_id;", "else if (tx_v) sent_q <= tx_id;", "the number of orders goes up before the order is in the ring"),
    ("track small", TRK, "if (st == 2'd0) begin\n            k_q", "if (st == 2'd0 || st == 2'd1) begin\n            k_q", "the record changes while the RAM reads"),
    ("track small", TRK, "if (st == 2'd1) ram_q", "if (st != 2'd2) ram_q", "SAME: the RAM also reads in state 0, where nobody looks"),
    ("track small", TRK, "rel_v   <= wr && !rst && rel != '0;", "rel_v   <= wr && !rst;", "a release of nothing"),
    ("track small", TRK, "rel_sym <= e.sym;", "rel_sym <= ram_q.sym;", "SAME: the stock from the RAM, whose output stays for that cycle"),
    ("track small", TRK, "rel_ep  <= e.ep;", "rel_ep  <= t_ep;", "the number of clears of the order that waits"),
    ("track small", TRK, "ev_rej  <= fin_q && known", "ev_rej  <= fin_q", "a refusal of an unknown order counts"),
    ("track small", TRK, "{e.sym, e.ep, e.live - off}", "{e.sym, e.ep, e.live}", "the shares of an order never go down"),
    ("track small", TRK, "if (out)       open_q <= open_q + 32'(t_qty);", "if (out)       open_q <= open_q + 32'(tx_qty);", "the shares at the input, not those of the order that waited"),
    ("track small", TRK, "fin_q && !known && (ours_q || old_q)", "fin_q && !known", "a foreign fill gives a warning"),
    ("track small", TRK, "default: st <= 2'd0;", "default: if (!t_v) st <= 2'd0;", "a record waits for an order"),
    ("track small", TRK, "(ours_q || old_q) && (k_q", "ours_q && (k_q", "a fill from before a reset gives no warning"),
    ("track small", TRK, "ours_q <= c_v || i_ours;", "ours_q <= c_v || i_ours || i_old;", "an order from before a reset is taken for one of now"),
    ("track small", TRK, "CUT:       off = e.live;", "CUT:       off = '0;", "an order that never left stays open"),
    ("track small", TRK, "CUT:       off = e.live;", "CUT:       begin off = e.live; rel = off; end", "an order that never left gives its shares back"),
    ("track small", TRK, "CUT:       off = e.live;", "CUT:       begin off = e.live; bad = 1'b1; end", "an order that never left gives a warning"),
    ("track small", TRK, "(st == 2'd0) && !c_v;", "(st == 2'd0);", "a record is lost behind an order that never left"),
    ("track small", TRK, "else if (st == 2'd0) c_v <= 1'b0;", "else c_v <= 1'b0;", "an order that never left is forgotten while a record is read"),
    ("track small", TRK, "else if (st == 2'd0) c_v <= 1'b0;", "else if (st == 2'd0 && !i_valid) c_v <= 1'b0;", "an order that never left counts twice"),
    ("track small", TRK, "if (i_valid || c_v) st", "if (i_valid) st", "an order that never left needs a record to take it along"),
    ("track small", TRK, "id_q <= c_v ? c_id : i_id;", "id_q <= i_id;", "the number of the record, not that of the order that never left"),
    ("track small", TRK, "if (rst)             c_v <= 1'b0;\n        else if (cut_v)", "if (cut_v)", "an order that never left outlives the reset"),
    ("transmitter", TX, "assign take = (cnt == 4'd1);", "assign take = (cnt == 4'd1) || (cnt == 4'd3);", "an order is taken twice"),
    ("transmitter", TX, "if (cnt == LAST) seq", "if (cnt == LAST && !start) seq", "a number is used twice"),
    ("transmitter", TX, "localparam logic [3:0] LAST = 4'd11;", "localparam logic [3:0] LAST = 4'd10;", "a frame of 11 beats"),
    ("queue 4x4", FIFO, "if (rgray_n != wgray_r) out_q <= mem[rbin_n[AW-1:0]];", "if (rgray_n != wgray_r) out_q <= mem[rbin[AW-1:0]];", "the register loads the word that is taken"),
    ("queue 4x4", FIFO, "if (rgray_n != wgray_r) out_q <=", "if (rempty) out_q <=", "the register loads only while the queue is empty"),
    ("queue 4x4", FIFO, "if (rgray_n != wgray_r) out_q <=", "if (do_rd) out_q <=", "the first word is not loaded"),
    ("queue 4x4", FIFO, "if (rgray_n != wgray_r) out_q <=", "out_q <=", "SAME at the ports: the register follows the memory while the queue is empty"),
]


def sh(cmd, limit, log):
    """Exit code, or None if there was no answer in time.  The whole process group goes with it, solvers included."""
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


def build(name, proof, file=None):
    """The design with its checker as an SMT-LIB model.  `file`: a copy with a planted fault, in place of the design."""
    top, design, par, _, opt = proof
    out = os.path.join(HERE, "build", re.sub(r"\W+", "_", name))
    os.makedirs(out, exist_ok=True)
    two = top == "async_fifo_props"
    checker = os.path.join(SRC, "formal/async_fifo.sv") if two else top + ".sv"
    if two and "-DPORTS" in opt:                                                  # that checker has no such switch: a copy without its statements about registers
        text, n = re.subn(r"(?m)^ *i_\w+: +assert .*\n", "", open(checker, encoding="utf-8").read())
        assert n == 11, f"{n} statements about registers in {checker}"
        checker = os.path.join(out, "ports.sv")
        open(checker, "w", encoding="utf-8").write(text)
    script = f"read_slang -DSYNTHESIS {opt} {' '.join(f'-G {k}={v}' for k, v in par.items())} --top {top} {file or os.path.join(SRC, design)} {checker}; "
    if two:                                                                      # two clocks: every flip-flop looks at its clock in each global step, as in formal/prove.py
        script += f"read_verilog -formal -sv {SRC}/formal/gstep.v; hierarchy -check -top {top}; proc; flatten; opt -full; memory -nordff -nomap; clk2fflogic; opt -full; dffunmap"
    else:
        script += f"prep -top {top}; flatten; opt -full; async2sync; dffunmap; opt_clean"
    if sh(["yosys", "-q", "-p", f"{script}; write_smt2 -wires {out}/m.smt2"], 600, f"{out}/yosys.txt") != 0:
        raise SystemExit(f"{name}: yosys failed, see {out}/yosys.txt")
    return out


def part(out, kind, solver, steps, limit):
    """(verdict, text): True proved or all reached, False refuted or not reached, None no answer."""
    log = f"{out}/{kind}.txt"
    rc = sh(["yosys-smtbmc", "--noprogress", "-s", solver, "-t", str(steps), *{"base": [], "step": ["-i"], "cover": ["-c"]}[kind], "--dump-vcd", f"{out}/{kind}.vcd", f"{out}/m.smt2"], limit, log)
    text = open(log).read()
    if rc is None or "Status: " not in text:
        return None, "no answer"
    n = len(set(re.findall(r"Reached cover statement in step \d+ at \S+ (\S+)", text)))
    bad = sorted(set(re.findall(r"(?:Assert failed in|Unreached cover statement at) \S+ (\S+)", text)))
    return "Status: PASSED" in text, " ".join([f"{n} situations reached"] * (kind == "cover") + bad[:6])


def prove(todo, jobs):
    def one(job):
        name, (kind, solver, steps, limit) = job
        t = time.time()
        v, text = part(outs[name], kind, solver, steps, limit)
        print(f"{ {True: 'ok       ', False: 'FAILED   ', None: 'NO ANSWER'}[v]} {name:14} {kind:5} {time.time() - t:5.0f} s  {text}", flush=True)
        return v
    with ThreadPoolExecutor(jobs) as pool:
        outs = dict(zip(todo, pool.map(lambda n: build(n, todo[n]), todo)))
        return list(pool.map(one, [(n, q) for n in todo for q in todo[n][3]]))


def fault(k):
    """A fault is noticed if a promise at the ports (a_...) fails in the first cycles after a reset: only that is a real difference.  Step proofs may fail for less.  SAME: it changes nothing, and the whole proof has to say so."""
    name, file, old, new, what, *size = F[k]
    text = open(os.path.join(SRC, file), encoding="utf-8").read()
    if text.count(old) != 1:
        return what, None, f"cannot be planted: {text.count(old)} places"
    d = os.path.join(HERE, "build", "faults", str(k))
    os.makedirs(d, exist_ok=True)
    copy = os.path.join(d, os.path.basename(file))
    open(copy, "w", encoding="utf-8").write(text.replace(old, new))
    top, design, par, parts, opt = P[name]
    par = size[0] if size else par
    if what.startswith("SAME"):                                                  # nothing changes: that takes the whole proof, not a search
        out = build(f"faults_{k}", (top, design, par, parts, opt), copy)
        got = [part(out, *q) for q in parts if q[0] != "cover"]
        return what, None if None in [v for v, _ in got] else all(v for v, _ in got), " ".join(t for _, t in got).strip()
    out = build(f"faults_{k}", (top, design, par, parts, opt + " -DPORTS"), copy)
    v, text = part(out, "base", "yices", {"queue 4x4": 30, "transmitter": 30}.get(name, 24), 3600)
    return what, v, text


def main():
    a = argparse.ArgumentParser()
    a.add_argument("what", choices=("check", "early", "faults"))
    a.add_argument("-j", type=int, default=4)
    a = a.parse_args()
    if a.what == "check":
        ok = all(v is True for v in prove(P, a.j))
        print("all proved" if ok else "NOT ALL PROVED")
    elif a.what == "early":
        ok = prove(EARLY, a.j) == [False]
    else:
        ok = True
        with ThreadPoolExecutor(a.j) as pool:
            for what, v, text in pool.map(fault, range(len(F))):
                good = v is True if what.startswith("SAME") else v is False and all(p.startswith("a_") for p in text.split())
                ok &= good
                print(f"{'ok  ' if good else 'FAIL'} {what}: { {True: 'proved the same', False: 'noticed,', None: 'no answer,'}[v]} {text}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
