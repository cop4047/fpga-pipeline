"""Proofs of trig_props.sv:  make check | cover | faults
base: the promises hold in the first cycles after any start.  step: if they hold, they hold one cycle later, asked fact by fact with formal/step.py.
cover: the situations they are about can come up.  Part 3 is one state, and the inequality in it is asked in 512 cases (cases.py)."""
import argparse
import os
import re
import subprocess
import sys
import time

import cases
from concurrent.futures import ThreadPoolExecutor

STEP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../formal/step.py")
HERE = os.path.dirname(os.path.abspath(__file__))
BOOK = os.path.join(os.environ["SRC"], "rtl/mdp_itch_book.sv")
BUILT, SMALL = dict(SYM_W=3, LVL_W=6, ORD_AW=12), dict(SYM_W=1, LVL_W=5, ORD_AW=7)
TOP = "n_bid_vld n_ask_vld n_bid_lvl n_ask_lvl n_bid_sz n_ask_sz n_tot n_spr"
CUT = {p: f"m_ent m_diff m_way q_vld q_key q_tag q_ne lvl_rd lvl_ct exp_ok {TOP}".split() for p in range(4)}      # what the order table and the level RAM say, the exposure, the best prices
CUT[2] += ["w_thr", "w_col", "z_neg"]                                            # parts 1 and 3 say what they are
CUT[3] += ["w_thr", "w_col"]
STEPS = {0: 7, 1: 4, 2: 7, 3: 3}                                                       # a message is on its way for four cycles, a replace for five
REACH = {0: 9, 1: 10, 2: 12, 3: 8}                                                     # cover and faults: so many cycles behind the start

F = [(p, "", "", "CONTROL the design as it is") for p in range(3)] + [      # part 3: the proof itself, no solver multiplies in one question
    (0, "DW'(k * TICK)", "DW'(k * TICK + (k == N_LVL - 1))", "the last level lies one price unit too high"),
    (0, "&& !base_top;", ";", "levels beyond 2^32 come round"),
    (0, "(off[DW] ? px_hi1 : px_hi0)", "px_hi0", "a window across a multiple of 2^DW ends there"),
    (0, "wire  [31:0]  in_px = in_data[284] ?", "wire  [31:0]  in_px = in_data[285] ?", "the price of a replace is read from the wrong bytes"),
    (0, "for (int i = N_SYM-1; i >= 0; i--) if (hit_c[i]) idx_c", "for (int i = 0; i < N_SYM; i++) if (hit_c[i]) idx_c", "a name that is in the list twice: the last one counts"),
    (0, "if (hit_c[i] && !hit_seen) begin", "if (hit_c[i]) begin", "the levels of both windows of such a name are mixed"),
    (0, "else if (!u_ok[a_sym]) begin", "else if (u_ok == '0) begin", "a replace may use the window of any stock"),
    (0, "a_lvl   <= px_lvl_s[a_sym];", "a_lvl   <= px_lvl_s[0];", "the level of a replace is that of stock 0"),
    (0, "(is_c && raw_len == 16'd36)", "(is_c && raw_len == 16'd31)", "a C is as long as an E"),
    (0, "side_ok   <= (r_side == 8'h42) || (r_side == 8'h53);", "side_ok   <= (r_side[7:1] == 7'h21) || (r_side == 8'h53);", "side C counts as B"),
    (0, "wire [31:0] r_shs_u = raw[71:40];", "wire [31:0] r_shs_u = raw[127:96];", "a replace takes the shares from the place of an Add"),
    (0, "in_ready = !init_busy && !dx_first;", "in_ready = !init_busy && !dx_v;", "a message only in every second cycle"),
    (0, "k_ref <= dx_first ? r_ref2 : in_data[199:136];", "k_ref <= in_data[199:136];", "a replace enters the new order under another reference"),
    (0, "for (genvar k = 0; k < 22; k++) begin : g_eq\n            always_ff @(posedge clk) if (accept) eq[k]", "for (genvar k = 0; k < 22; k++) begin : g_eq\n            always_ff @(posedge clk) if (accept) eq[k == 21 ? 20 : k]", "the first bit of a name is not compared"),
    (1, "cfg_base_px[32*(SYM_W'(wk_s + 1'b1)) +: 32]} : wk_px", "cfg_base_px[32*wk_s +: 32]} : wk_px", "the walk goes on with the base price of the stock before"),
    (1, "wk_buy <= cfg_buy_px[32*wk_s +: 32];", "wk_buy <= cfg_buy_px[31:0];", "one threshold for all"),
    (1, "wk_thr <= (wk_px1 <= {1'b0, wk_buy});", "wk_thr <= (wk_px1 < {1'b0, wk_buy});", "the threshold itself is too dear"),
    (1, "wk_thr <= (wk_px1 <= {1'b0, wk_buy});", "wk_thr <= (wk_px1[31:0] <= wk_buy);", "a level beyond 2^32 is below the threshold (seen in the row; no order can rest there)"),
    (1, "wk_ge  <= (wk_px1 >= {1'b0, wk_lo});", "wk_ge  <= (wk_px1 > {1'b0, wk_lo});", "the lower end of the collar is outside"),
    (1, "wk_le  <= (wk_px1 <= {1'b0, wk_hi});", "wk_le  <= (wk_px1 <= {1'b0, wk_buy});", "the threshold is the upper end of the collar"),
    (1, "row_done <= &wk2[LVL_W-1:0];", "row_done <= &wk1[LVL_W-1:0];", "a row is stored one level too early"),
    (1, "row_s    <= wk2[LVL_W +: SYM_W];", "row_s    <= wk[LVL_W +: SYM_W];", "a row is stored for the next stock"),
    (1, "if (row_done) lim_mem[row_s]", "if (row_done && init_busy) lim_mem[row_s]", "limits only count as they were at the reset"),
    (1, "{w_col, w_thr} <= lim_mem[a_sym];", "{w_col, w_thr} <= lim_mem[w_sym];", "the limits of the stock in the message in front"),
    (2, "w_on      <= en_q && trading[a_sym];", "w_on      <= en_q;", "halts are ignored"),
    (2, "w_on      <= en_q && trading[a_sym];", "w_on      <= en_q && trading[w_sym];", "the halt of the stock in the message in front"),
    (2, "ta_t <= r_side == 8'h54;", "ta_t <= r_side != 8'h48;", "only H halts, P and Q do not"),
    (2, "r_type == 8'h48 && raw_len == 16'd25;", "r_type == 8'h48;", "a Trading Action of any length"),
    (2, "ta_v <= !rst && dx_v &&", "ta_v <= dx_v &&", "a halt in DX outlives a reset"),
    (2, "ta_v <= !rst && dx_v &&", "ta_v <= !rst &&", "a Trading Action counts without a message, also one from before a reset"),
    (2, "&& (n_spr[LVL_W] || n_spr == '0);", "&& n_spr[LVL_W];", "a locked book is not held back"),
    (2, "wire crossed    = n_bid_vld && n_ask_vld &&", "wire crossed    = n_ask_vld &&", "the guard looks at a side that is empty"),
    (2, "wire c_px       = px_ok && !sig_en_q;", "wire c_px       = px_ok;", "the price alone fires, whatever the microprice says"),
    (2, "wire px_ok      = w_on && n_ask_vld && w_thr[n_ask_lvl]", "wire px_ok      = w_on && w_thr[n_ask_lvl]", "an empty side can fire"),
    (2, "fired[i] <= cond_px || (cond_sig && z_neg);", "fired[i] <= (cond_px || (cond_sig && z_neg)) && pass;", "a refused trigger fires later"),
    (2, "fired[i] <= cond_px || (cond_sig && z_neg);", "fired[i] <= fired[i] || cond_px || (cond_sig && z_neg);", "a stock fires once"),
    (2, "wire fin   = w_v && !w_half;", "wire fin   = w_v;", "a replace decides after its first step as well"),
    (2, "rej_valid <= rej_px || (rej_sig && z_neg);", "rej_valid <= rej_px || rej_sig;", "a refusal without a trigger"),
    (2, "!w_col[n_ask_lvl], qty_bad_q};", "!w_col[n_bid_lvl], qty_bad_q};", "the collar looks at the bid"),
    (2, "ord_ts       <= w_ts;", "ord_ts       <= a_ts;", "the time of the message behind"),
    (2, "ord_base     <= w_base;", "ord_base     <= base_q[a_sym];", "the window of the stock in the message behind"),
    (2, "assign fire_px  = go_px;", "assign fire_px  = armed && c_px;", "the transmitter starts for a refused order"),
    (3, "z1[3:0] = edge_m1_q;", "z1[3:0] = edge_q;", "exactly at the limit there is no signal"),
    (3, "(n_spr[LVL_W:5] == '0) && (n_spr[4:0] != 5'd0) &&", "(n_spr[4:0] != 5'd0) &&", "a spread of 33 ticks counts as one, or a crossed book"),
    (3, "(n_spr[LVL_W:5] == '0) && (n_spr[4:0] != 5'd0) &&", "(n_spr[LVL_W:5] == '0) &&", "a locked book has a signal"),
    (3, "(n_bid_sz[LQ_W-1:SIG_QW] == '0) &&", "", "a bid of 2^24 shares or more"),
    (3, "({ZW{n_spr[4]}} & (z_a << 8)) ^", "({ZW{n_spr[4]}} & (z_a << 7)) ^", "16 ticks count as 8"),
    (3, "z_sum = z_s + (z_c << 1) + (z_d << 2);", "z_sum = z_s + (z_c << 1) + (z_d << 1);", "one carry has half its weight"),
    (3, "z_nt = ~z_t'(n_tot[SIG_QW-1:0]);", "z_nt = ~z_t'(n_tot[SIG_QW-2:0]);", "the top bit of the sum is missing"),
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


def build(name, par, file=BOOK, opt=""):
    out = os.path.join(HERE, "build", name)
    os.makedirs(out, exist_ok=True)
    cut = "".join(f"select -assert-min 1 w:dut.{c}; cutpoint w:dut.{c}; " for c in CUT[par["PART"]])
    free = "setattr -unset init w:dut.*; " if "AFTER" in opt else ""             # a state behind the sweep: the limits in the RAM are not the zeros of the configuration any more
    script = (f"read_slang --unroll-limit=100000 -DSYNTHESIS {opt} {' '.join(f'-G {k}={v}' for k, v in par.items())} --top trig_props {file} trig_props.sv; "
              f"prep -top trig_props; flatten; {cut}opt_clean -purge; opt -full; memory_map; {free}opt -full; async2sync; dffunmap; opt_clean; write_smt2 -wires {out}/m.smt2")
    if sh(["yosys", "-q", "-p", script], 1800, f"{out}/yosys.txt") != 0:
        raise SystemExit(f"{name}: yosys failed, see {out}/yosys.txt\n" + open(f"{out}/yosys.txt").read()[-1500:])
    return out


def bmc(out, kind, steps, limit=3600, solver="boolector"):
    """(verdict, text): True holds or all reached, False refuted or not reached, None no answer."""
    log = f"{out}/{kind}.txt"
    rc = sh(["yosys-smtbmc", "--noprogress", "-s", solver, "-t", str(steps), *{"base": [], "cover": ["-c"]}[kind], "--dump-vcd", f"{out}/{kind}.vcd", f"{out}/m.smt2"], limit, log)
    text = open(log).read()
    if rc is None or "Status: " not in text:
        return None, "no answer"
    n = len(set(re.findall(r"Reached cover statement in step \d+ at \S+ (\S+)", text)))
    bad = sorted(set(re.findall(r"(?:Assert failed in|Unreached cover statement at) \S+ (\S+)", text)))
    return "Status: PASSED" in text, " ".join([f"{n} situations reached"] * (kind == "cover") + bad[:8])


def induct(out, p, jobs, limit=3600):
    """The same for the step.  In part 3 everything but the inequality, and then its cases."""
    log = f"{out}/step.txt"
    rc = sh([sys.executable, "-B", STEP, f"{out}/m.smt2", str(STEPS[p]), "-s", "yices,bitwuzla" if p else "bitwuzla,yices", "-j", str(jobs), "--limit", str(limit), *(["--only", r"(^|\.)i_"] if p == 3 else [])], 4 * limit, log)
    text = open(log).read().strip()
    m = re.search(r"step \d+: (\d+) of (\d+) facts hold", text)
    if not m:
        return None, text[-300:] or "no answer"
    if m[1] != m[2] or (rc != 0 and p != 3):
        return False if "CAN FAIL" in text else None, text
    if p != 3:
        return True, text
    got, slow = cases.solve(f"{out}/m.smt2", ["bitwuzla"], jobs, limit)
    return True if set(got) == {"unsat"} else False if "sat" in got else None, f"{m[1]} of {m[2]} facts about registers, a_micro in cases: {got}, slowest {slow:.0f} s"


def reach(p):
    """Small size, from a state behind the sweep (AFTER in trig_props.sv)."""
    out = build(f"cover_{p}", dict(SMALL, PART=p, STOCK=1), opt="-DAFTER")
    v, text = bmc(out, "cover", REACH[p])
    print(f"{'ok       ' if v else 'FAILED   ' if v is False else 'NO ANSWER'} part {p}: {text}", flush=True)
    return v is True


def fault(n):
    """Noticed only if a promise (a_...) fails in the first cycles behind the sweep, from a state that is right in everything else."""
    p, old, new, what = F[n]
    text = open(BOOK, encoding="utf-8").read()
    if old and text.count(old) != 1:
        print(f"FAIL {what}: cannot be planted, {text.count(old)} places", flush=True)
        return False
    d = os.path.join(HERE, "build", f"fault_{n}")
    os.makedirs(d, exist_ok=True)
    copy = os.path.join(d, "mdp_itch_book.sv")
    open(copy, "w", encoding="utf-8").write(text.replace(old, new) if old else text)
    if "outlives a reset" in what or "stock before" in what:                     # shows only behind the next sweep, or a whole row later: too far for a search.  Here the step has to break
        v, text = induct(build(f"fault_{n}", dict(SMALL, PART=p, STOCK=1), copy), p, 2)
        good = v is False
        print(f"{'ok  ' if good else 'FAIL'} part {p}, {what}: {' '.join(text.split()) or 'NOT NOTICED'}", flush=True)
        return good
    out = build(f"fault_{n}", dict(SMALL, PART=p, STOCK=1), copy, "-DPORTS -DAFTER")
    v, text = bmc(out, "base", REACH[p])
    good = v is True if not old else v is False and bool(text) and all(x.split(".")[-1].startswith("a_") for x in text.split())
    print(f"{'ok  ' if good else 'FAIL'} part {p}, {what}: {text or ('passes' if not old else 'NOT NOTICED')}", flush=True)
    return good


def main():
    a = argparse.ArgumentParser()
    a.add_argument("what", choices=("check", "cover", "faults"))
    a.add_argument("--size", choices=("small", "built", "both"), default="both")
    a.add_argument("--parts", default="0,1,2,3")
    a.add_argument("--stocks", default="")
    a.add_argument("-j", type=int, default=2, help="proofs at the same time")
    a.add_argument("-i", type=int, default=4, help="solvers for each of them")
    a = a.parse_args()
    if a.what != "check":
        with ThreadPoolExecutor(a.j) as pool:
            res = list(pool.map(reach if a.what == "cover" else fault, range(4) if a.what == "cover" else range(len(F))))
        print(f"{sum(res)} of {len(res)}")
        return 0 if all(res) else 1
    runs = {}
    for size, par, n in [("small", SMALL, 2), ("built", BUILT, 8)]:
        for p in map(int, a.parts.split(",")):
            for i in map(int, a.stocks.split(",")) if a.stocks else range(n if p in (1, 2) else 1):          # part 0 is about all stocks at once, part 3 about none
                if a.size in (size, "both"):
                    runs[f"{size}_{p}_{i}"] = dict(par, PART=p, STOCK=i)

    def one(name):
        p, ok = runs[name]["PART"], True
        out = build(name, runs[name])
        for kind in ("base", "step"):
            t = time.time()
            v, text = bmc(out, "base", STEPS[p], solver="boolector") if kind == "base" else induct(out, p, a.i)
            print(f"{ {True: 'ok       ', False: 'FAILED   ', None: 'NO ANSWER'}[v]} {name:10} {kind:5} {time.time() - t:5.0f} s  {text}", flush=True)
            ok &= v is True
        return ok
    with ThreadPoolExecutor(a.j) as pool:
        ok = all(list(pool.map(one, runs)))
    print("all proved" if ok else "NOT ALL PROVED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
