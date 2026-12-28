"""The same small cases through the RTL, the C++ port (one program, see trio.cpp) and the Python model.

A case is (configuration, frames).  run() returns for each case {"rtl": Result, "cpp": Result, "model": Result}; every case starts from reset.
"""
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "model"))
import itch50 as I                                                   # noqa: E402
import itch_replay as R                                              # noqa: E402

BIN = os.environ.get("TRIO", os.path.join(HERE, "build", "trio"))
WHO = ("model", "cpp", "rtl")
COUNTS = ("frm_good", "frm_bad", "msgs", "ignored", "gaps", "dups", "heartbeats", "eos", "trunc", "drops", "orders", "far")
JOBS = int(os.environ.get("JOBS", 0)) or max(1, (os.cpu_count() or 2) // 2)
RESET = 100                                                          # a reset takes about as long as this many small frames


@dataclass
class Result:
    tob: list = field(default_factory=list)                          # (symbol, bid valid, bid, ask valid, ask) after every accepted message
    drop: list = field(default_factory=list)                         # reasons
    rej: list = field(default_factory=list)                          # (symbol, reason mask)
    ord: list = field(default_factory=list)                          # order frames
    n: dict = field(default_factory=dict)                            # the 12 counters

    def best(self, sym=0):
        """(bid, ask) of a stock as last reported, None for an empty side."""
        t = [t for t in self.tob if t[0] == sym]
        return (t[-1][2] if t[-1][1] else None, t[-1][4] if t[-1][3] else None) if t else (None, None)

    def orders(self):
        """(stock, shares, price) of every order sent."""
        return [(f[62:70], I.be(f[58:62]), I.be(f[70:74])) for f in self.ord]


def cfg_lines(c):
    keys = ("base_px", "buy_px", "qty", "en", "md_dport", "dst_mac", "src_mac", "src_ip", "dst_ip", "sport", "o_dport", "sig_en", "sig_edge", "x_guard", "max_qty", "max_exp",
            "col_lo", "col_hi", "kill", "tif", "min_qty", "trading")
    out = [f"cfg {k} {R.cfg_text(getattr(c, k))}" for k in keys]
    out.append("cfg ouch " + (c.tok_prefix + c.firm + c.display + c.capacity + c.iso + c.cross + c.customer).hex())
    out.append("cfg session " + c.session.hex())
    return out + [f"cfg watch{i} {w.hex()}" for i, w in enumerate(c.watch)]


def run_model(case):
    cfg, frames = case
    m = I.Model(cfg)
    for f in frames:
        m.process_frame(f)
    n = dict(m.st, drops=len(m.drops), orders=len(m.orders_tx))
    return Result([(t.sym, t.bid_vld, t.bid_px, t.ask_vld, t.ask_px) for t in m.tobs], m.drops, m.rejects, m.orders_tx, n)


def run_part(cases):
    text, last = [], None
    for cfg, frames in cases:
        c = cfg_lines(cfg)
        text += (c if c != last else []) + ["case"] + ["frame " + f.hex() for f in frames] + ["end"]
        last = c
    p = subprocess.run([BIN], input="\n".join(text) + "\n", capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"{BIN}: exit {p.returncode}: {p.stderr[-500:]}")
    out = []
    for line in p.stdout.splitlines():
        w = line.split()
        if w[0] == "case":
            out.append({})
        elif w[0] in ("rtl", "cpp"):
            r = out[-1][w[0]] = Result()
        elif w[0] == "TOB":
            r.tob.append(tuple(map(int, w[1:])))
        elif w[0] == "DROP":
            r.drop.append(int(w[1]))
        elif w[0] == "REJ":
            r.rej.append((int(w[1]), int(w[2])))
        elif w[0] == "ORD":
            r.ord.append(bytes.fromhex(w[1]))
        else:
            r.n = dict(zip(COUNTS, map(int, w[1:])))
    if len(out) != len(cases) or any(set(r) != {"rtl", "cpp"} for r in out):
        raise RuntimeError(f"{len(cases)} cases, {len(out)} answers")
    for r, case in zip(out, cases):
        r["model"] = run_model(case)
    return out


def run(cases, jobs=JOBS):
    """Answers in the order of the cases.  Much work is spread over processes: a script that calls this needs  if __name__ == "__main__"."""
    cases = list(cases)
    work = [RESET + len(frames) for _, frames in cases]
    if sum(work) < 64 * RESET:
        return run_part(cases)
    parts, room = [], 0
    for case, w in zip(cases, work):
        if room <= 0:
            parts.append([])
            room = sum(work) / (4 * jobs)
        parts[-1].append(case)
        room -= w
    with ProcessPoolExecutor(min(jobs, len(parts))) as pool:
        return [r for part in pool.map(run_part, parts) for r in part]
