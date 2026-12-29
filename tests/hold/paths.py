"""What the read enable of the hold FIFO reaches within a cycle, and where the read address of its memory comes from, in Yosys' netlist before any mapping.  No timing: that takes Vivado.

Commit 34f03d9 gives as its reason that with two receive lines `rd_en` waits for a 64-bit compare and then went on into the address of the memory.  It says that now
    1  rd_en does not reach the address of the memory                    2  the address is a register
    3  "every compare of pointers is done without rd_en"                 4  the price is "about one word of flops per FIFO"
Promises, fixed before the first run: 1 to 3 hold for the new FIFO alone at the three sizes that are built, and 1 and 2 for every hold FIFO inside mdp_itch_top with one line, two lines
and two clocks; the same rules find rd_en in the address of the old one, everywhere (otherwise the rules are blind); 4 is counted: W + AW flops more, to the bit.

    paths.py      OLD and NEW: directories with rtl/.  Exit code 0: all as promised
"""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, "build")
DIR = {"old": os.environ["OLD"], "new": os.environ["NEW"]}
NAMES = os.environ["NAMES"].split()
FF = ("$dff", "$dffe", "$sdff", "$sdffe", "$sdffce", "$adff", "$adffe", "$aldff", "$aldffe", "$dffsr", "$dffsre")
SYNC = ("$dff", "$dffe", "$sdff", "$sdffe", "$sdffce")                          # nothing but the clock moves their output
COMPARE = ("$eq", "$ne", "$eqx", "$nex", "$lt", "$le", "$gt", "$ge")


def netlist(which, top, par):
    out = os.path.join(BUILD, "paths_" + "_".join([which, top, *(f"{k}{v}" for k, v in par.items())]))
    os.makedirs(out, exist_ok=True)
    files = " ".join(f"{DIR[which]}/rtl/{n}.sv" for n in (["mdp_pkt_fifo"] if top == "mdp_pkt_fifo" else NAMES) if os.path.exists(f"{DIR[which]}/rtl/{n}.sv"))
    script = (f"read_slang --unroll-limit=100000 -DSYNTHESIS {' '.join(f'-G {k}={v}' for k, v in par.items())} --top {top} {files}; "
              f"hierarchy -check -top {top}; proc; flatten; opt_clean; memory -nordff -nomap; opt_clean; write_json {out}/n.json")
    with open(f"{out}/yosys.txt", "w") as f:
        subprocess.run(["yosys", "-q", "-p", script], cwd=HERE, stdout=f, stderr=subprocess.STDOUT, check=True, timeout=900)
    return json.load(open(f"{out}/n.json"))["modules"][top]


def is_mem(c):
    return c["type"].startswith("$mem")


def look(m, prefix):
    """(places that rd_en of the FIFO reaches, bits of the read address that are no flops, flops in the FIFO, bits of the read address)"""
    cells, nets = m["cells"], m["netnames"]
    users, driver = {}, {}
    for name, c in cells.items():
        for port, bits in c["connections"].items():
            for i, b in enumerate(bits):
                if isinstance(b, int):
                    if c["port_directions"][port] == "output":
                        driver[b] = (name, port)
                    else:
                        users.setdefault(b, []).append((name, port, i))
    start = nets[prefix + "rd_en"]["bits"]
    mine = {b for n, v in nets.items() if n.startswith(prefix) for b in v["bits"]}
    seen, todo, hit = set(start), list(start), {}
    while todo:
        for name, port, i in users.get(todo.pop(), []):
            c = cells[name]
            if is_mem(c):
                hit.setdefault(port, set()).add((name, i))
                if not port.startswith("RD_"):
                    continue                                                     # a write shows a cycle later
            elif c["type"] in SYNC:
                hit.setdefault("flop " + port, set()).add((name, i))
                continue
            elif c["type"] in COMPARE:
                hit.setdefault("compare", set()).add((name, 0))
            for p, bits in c["connections"].items():
                if c["port_directions"][p] == "output":
                    new = [b for b in bits if isinstance(b, int) and b not in seen]
                    seen.update(new)
                    todo += new
    mems = [c for n, c in cells.items() if is_mem(c) and any(b in mine for b in c["connections"]["WR_DATA"] + c["connections"]["RD_DATA"] if isinstance(b, int))
            and c["parameters"]["MEMID"].lstrip("\\").startswith(prefix)]
    if len(mems) != 1:
        raise SystemExit(f"{prefix or 'FIFO'}: {len(mems)} memories found, not one")
    addr = [b for b in mems[0]["connections"]["RD_ADDR"] if isinstance(b, int)]
    loose = [b for b in addr if b not in driver or cells[driver[b][0]]["type"] not in SYNC]
    flops = sum(len(c["connections"]["Q"]) for c in cells.values() if c["type"] in FF)
    return hit, loose, flops, len(addr)


def one(job):
    top, par, prefixes = job
    m = {w: netlist(w, top, par) for w in DIR}
    lines, ok = [], True
    for prefix in prefixes:
        r = {w: look(m[w], prefix) for w in m}
        for w, (hit, loose, flops, n) in r.items():
            at = "RD_ADDR" in hit
            good = (at and len(loose) == n) if w == "old" else (not at and not loose)
            text = f"rd_en {'REACHES' if at else 'does not reach'} the read address, {n - len(loose)} of {n} address bits are flops"
            if top == "mdp_pkt_fifo":
                good &= ("compare" in hit) == (w == "old")
                text += f", {len(hit.get('compare', ()))} compares behind rd_en, {flops} flops, rd_en reaches {len({k for p, s in hit.items() if p.startswith('flop') for k in s})} flop cell inputs"
            ok &= good
            lines.append(f"{'ok  ' if good else 'FAIL'} {top} {par} {prefix or '-'} {w}: {text}")
        if top == "mdp_pkt_fifo":
            more, want = r["new"][2] - r["old"][2], par["W"] + par["AW"]
            ok &= more == want
            lines.append(f"{'ok  ' if more == want else 'FAIL'} {top} {par}: {more} flops more, promised {want}")
    return ok, lines


def main():
    fifo = [("mdp_pkt_fifo", dict(W=w, AW=a), [""]) for w, a in ((344, 7), (408, 8), (69, 6))]
    tops = [("mdp_itch_top", p, h) for p, h in ((dict(AB=0), ["u_hold."]), (dict(AB=1), ["u_hold.", "g_ab.u_hold_b."]), (dict(ASYNC_CORE=1), ["u_hold."]))]
    ok = True
    with ThreadPoolExecutor(3) as pool:
        for good, lines in pool.map(one, fifo + tops):
            ok &= good
            print("\n".join(lines), flush=True)
    print("all as promised" if ok else "NOT AS PROMISED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
