#!/usr/bin/env python3
"""Traffic for the comparison, and what the old design has to answer.

  traffic.py synthetic OUT            folders with made-up traffic, the same in every run
  traffic.py old MODEL FOLDER FILE    FILE: expected.txt of a folder from the golden model of commit bd9f519 (the same file in deea6a5), which MODEL holds

The old model gets the sizes of today's table (8 stocks, 4,096 sets), as the old RTL does.  It has one place per set, today's has four, so the two find
different orders: only books of the same column of the tables answer the same.
"""
import json
import os
import random
import struct
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))


def frames_of(folder):
    raw, out, p = open(os.path.join(folder, "frames.bin"), "rb").read(), [], 0
    while p < len(raw):
        n = struct.unpack_from("<I", raw, p)[0]
        out.append(raw[p + 4:p + 4 + n])
        p += 4 + n
    return out


def old(model, folder, out):
    src = open(os.path.join(model, "itch50.py"), encoding="utf-8").read()
    for a, b in (("SYM_W = 2\n", "SYM_W = 3\n"), ("ORD_AW = 10\n", "ORD_AW = 12\n")):
        if src.count(a) != 1:
            raise SystemExit("traffic.py: this is not the model of bd9f519")
        src = src.replace(a, b)
    sys.path.insert(0, model)
    sys.modules["old_itch50"] = type(sys)("old_itch50")
    exec(compile(src, "itch50.py", "exec"), sys.modules["old_itch50"].__dict__)
    I = sys.modules["old_itch50"]
    d = json.load(open(os.path.join(folder, "replay.json")))
    c = d["cfg"]
    cfg = I.Cfg(**{k: v for k, v in c.items() if k not in ("session", "watch", "trading")})
    cfg.session, cfg.watch = bytes.fromhex(c["session"]), [bytes.fromhex(w) for w in c["watch"]]
    m = I.Model(cfg)
    for f in frames_of(folder):
        m.process_frame(f)
    with open(os.path.join(folder, "expected.txt")) as fh:
        head = [x for x in fh if x.startswith(("CFG ", "OPEN "))]
    with open(out + ".part", "w") as fh:
        fh.writelines(head)
        fh.writelines(f"TOB {t.sym} {t.bid_vld} {t.bid_px} {t.ask_vld} {t.ask_px}\n" for t in m.tobs)
        fh.writelines(f"DROP {r}\n" for r in m.drops)
        fh.writelines(f"ORD {o.hex()}\n" for o in m.orders_tx)
    os.replace(out + ".part", out)


def synthetic(out):
    sys.path.insert(0, os.path.join(HERE, "..", "..", "model"))
    import itch50 as I
    import itch_replay as R
    cfg = I.Cfg()
    cfg.buy_px = cfg.base_px + 32 * cfg.tick

    def located(msgs):
        """The stock's number in bytes 1 and 2, as the exchange sends it (the packers leave 0)."""
        stock, name, done = {}, {}, []
        for t, m in msgs:
            loc = 0
            if m[0] in b"AF":
                loc = stock[I.be(m[11:19])] = name.setdefault(m[24:32], 1 + len(name))
            elif m[0] in b"ECXDU":
                loc = stock.get(I.be(m[11:19]), 0)
                if m[0] == ord("U"):
                    stock[I.be(m[19:27])] = loc
            done.append((t, m[:1] + loc.to_bytes(2, "big") + m[3:]))
        return done

    def add(ref, stock, side=I.SIDE_S):
        return I.pack_add(ref, side, 1 << 20, cfg.watch[stock], cfg.base_px + 40 * cfg.tick)
    cases = {f"quotes{s}": R.gen_burst(random.Random(s), cfg, 200_000) for s in (1, 2, 3, 4)}
    n = 4000                                        # everything below is due at once: full packets with the smallest legal gap
    line = {"one-order": [add(1, 0)] + [I.pack_cancel(1, 1)] * n,
            "trade": [add(1, 0), I.pack_exec(1, 10), I.pack_exec(1, 10), I.pack_exec(1, 10), I.pack_delete(1)] * (n // 5),
            "one-stock": [add(r, 0) for r in range(1, 9)] + [I.pack_cancel(1 + k % 8, 1) for k in range(n)],
            "eight-stocks": [add(1 + s, s) for s in range(8)] + [I.pack_cancel(1 + k % 8, 1) for k in range(n)],
            "replace": [add(1, 0)] + [I.pack_replace(1 + k, 2 + k, 100, cfg.base_px + (40 + k % 3) * cfg.tick) for k in range(n)]}
    cases.update({f"line-{k}": [(0, m) for m in v] for k, v in line.items()})
    for name, msgs in cases.items():
        frames, starts = R.packetise(located(msgs), cfg, 1, 0)
        m = R.Checked(cfg)
        m.on = True
        for f in frames:
            m.process_frame(f)
        R.write_replay(os.path.join(out, name), cfg, frames, starts, 0, m, dict(source="tests/stall/traffic.py"))


if __name__ == "__main__":
    if sys.argv[1:2] == ["synthetic"] and len(sys.argv) == 3:
        synthetic(sys.argv[2])
    elif sys.argv[1:2] == ["old"] and len(sys.argv) == 5:
        old(*sys.argv[2:])
    else:
        raise SystemExit(__doc__)
