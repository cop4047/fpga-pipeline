#!/usr/bin/env python3
"""Replay Nasdaq TotalView-ITCH 5.0 traffic through the RTL and the C++ baseline and compare their latency.

  itch  FILE   a window of one of Nasdaq's daily files (https://emi.nasdaq.com/ITCH/, plain or gzip, may be cut off);
               these files hold the messages but not the packets, so the MoldUDP64 frames are rebuilt from the timestamps
  pcap  FILE   captured Ethernet frames (pcap or pcapng), replayed byte for byte at their capture times
  gen          synthetic multi-symbol bursts
  report DIR.. p50 / p99 / p99.9 of RTL and C++ side by side, all folders pooled, once both have run on them (make replay-run)

The first three write a replay folder (-o): frames, start cycles, and everything the golden model expects.

  python3 scripts/replay_itch_pcap.py itch ~/itch/S112825-v50.txt.gz --start 09:30:00 --count 200000 \\
          --watch NVDA,TSLA,AMZN,INTC,PLTR,F,SOFI,T -o replay/open
  make replay-run REPLAY=replay/open
"""
import argparse
import array
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "model"))
import itch50 as I  # noqa: E402
import itch_replay as R  # noqa: E402

NS = R.CYCLE_PS / 1000


def hms(s: str) -> int:
    h, m, sec = s.split(":")
    return (int(h) * 3600 + int(m) * 60) * 10**9 + round(float(sec) * 1e9)


def make_cfg(a) -> I.Cfg:
    cfg = I.Cfg(sig_en=int(a.sig_edge > 0), sig_edge=a.sig_edge or 8, base_px=a.base_px, x_guard=int(a.guard))
    cfg.buy_px = cfg.base_px + a.buy_level * cfg.tick
    if a.watch:
        names = a.watch.split(",")
        if len(names) != I.N_SYM or len(set(names)) != I.N_SYM or any(not 1 <= len(n) <= 8 for n in names):
            raise SystemExit(f"--watch needs {I.N_SYM} different symbols of 1 to 8 characters")
        cfg.watch = [b"%-8s" % n.encode() for n in names]
    return cfg


def finish(a, cfg, frames, starts, n_open, info):
    m = R.Checked(cfg)
    for i, f in enumerate(frames):
        if i == n_open:
            m.on = True
            before = (len(m.tobs), len(m.orders_tx), len(m.emitted))
        m.process_frame(f)
    cycles = starts[-1] + R.beats(frames[-1]) - starts[n_open]
    busy = sum(R.beats(f) + R.GAP_CYCLES for f in frames[n_open:])
    info.update(frames=len(frames) - n_open, opening_frames=n_open, messages=len(m.emitted) - before[2], book_updates=len(m.tobs) - before[0],
                orders=len(m.orders_tx) - before[1], span_us=round(cycles * NS / 1000, 1), wire_load=round(busy / cycles, 4),
                sig_edge=a.sig_edge, buy_level=a.buy_level, watch=[w.decode().strip() for w in cfg.watch],
                types=dict(sorted(m.types.items(), key=lambda x: -x[1])), book_quality=m.n,
                opening_orders_dropped={I.REASON_NAMES[r]: m.open_drops.count(r) for r in sorted(set(m.open_drops))})
    R.write_replay(a.out, cfg, frames, starts, n_open, m, info)
    print(json.dumps(info, indent=1))


def cmd_itch(a):
    cfg, t0 = make_cfg(a), time.time()
    opening, msgs, off = R.cut_window(R.read_itch(a.file), cfg, hms(a.start), a.count, not a.no_shift and not a.own_base, a.own_base)
    of, os_ = R.packetise([(0, m) for m in opening], cfg, 1, 0)
    t = (os_[-1] + R.beats(of[-1]) if of else 0) + 1000
    f, s = R.packetise(msgs, cfg, 1 + len(opening), t)
    finish(a, cfg, of + f, os_ + s, len(of), dict(
        source="Nasdaq daily file " + os.path.basename(a.file), start=a.start, opening_orders=len(opening),
        price_shift_usd={w.decode().strip(): x / 10000 for w, x in zip(cfg.watch, off)},
        base_usd={w.decode().strip(): x / 10000 for w, x in zip(cfg.watch, I.each(cfg.base_px))}, read_s=round(time.time() - t0)))


def cmd_gen(a):
    cfg = make_cfg(a)
    f, s = R.packetise(R.gen_burst(random.Random(a.seed), cfg, a.count), cfg, 1, 0)
    if a.pcap:
        R.write_pcap(a.pcap, ((34_200 * 10**9 + int(c * NS), x) for c, x in zip(s, f)))
    finish(a, cfg, f, s, 0, dict(source=f"synthetic, gen_burst seed {a.seed}"))


def cmd_pcap(a):
    cfg, caps = make_cfg(a), []
    for ns, f in R.read_pcap(a.file):
        if len(f) >= I.BLOCKS_OFF and f[12:15] == b"\x08\x00\x45" and f[23] == 17 and (a.port is None or I.be(f[36:38]) == a.port):
            caps.append((ns, f))
            if len(caps) == a.count:
                break
    if not caps:
        raise SystemExit("no UDP/IPv4 frame of the wanted port in the file")
    cfg.md_dport, cfg.session = I.be(caps[0][1][36:38]), caps[0][1][42:52]
    finish(a, cfg, [f for _, f in caps], R.starts_from_times(caps), 0, dict(
        source="capture " + os.path.basename(a.file), udp_port=cfg.md_dport, session=cfg.session.decode("latin1")))


def samples(dirs, name):
    v = array.array("f")
    for d in dirs:
        v.frombytes(open(os.path.join(d, name + ".f32"), "rb").read())
    return sorted(v)


def cmd_report(a):
    infos = [json.load(open(os.path.join(d, "replay.json")))["info"] for d in a.dirs]
    for d, i in zip(a.dirs, infos):
        q = i["book_quality"]
        print(f"{os.path.basename(os.path.normpath(d))}: {i['source']} {i.get('start', '')}, {i['messages']:,} messages in {i['span_us'] / 1000:,.0f} ms, "
              f"{i['book_updates']:,} book updates, {i['orders']} orders, wire load {100 * i['wire_load']:.1f} %, "
              f"best bid and ask right after {100 * q['bbo_right'] / max(q['watched'], 1):.1f} % of {q['watched']:,} messages for watched stocks")
    print("\n| From the last byte of the message on the wire (ns) | events | p50 | p99 | p99.9 | max |\n|---|---|---|---|---|---|")
    for key, what in (("order", "Order"), ("update", "Book update")):
        n = len(samples(a.dirs, "rtl_" + key))
        for who, name in (("RTL", "rtl_" + key), ("C++", "cpu_" + key)) + ((("C++, frame in memory, no queue", "cpu_order_service"),) if key == "order" else ()):
            v = samples(a.dirs, name)
            if v:                                   # a percentile needs enough different events; repeated C++ passes do not add any
                cell = [f"{R.pct(v, p):.1f}" if n >= need else f"(n < {need})" for p, need in ((50, 10), (99, 100), (99.9, 1000))]
                print(f"| {what}: {who} | {n:,}" + (f" x {len(v) // n}" if len(v) > n else "") + " | " + " | ".join(cell) + f" | {v[-1]:.1f} |")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    com = argparse.ArgumentParser(add_help=False)
    com.add_argument("-o", "--out", required=True)
    com.add_argument("--count", type=int, default=200_000, help="messages (pcap: frames)")
    com.add_argument("--watch", help=f"{I.N_SYM} symbols, comma separated")
    com.add_argument("--base-px", type=int, default=1_500_000, help="price of level 0, in 1/10000 dollar")
    com.add_argument("--buy-level", type=int, default=32, help="fire when the best ask is at or below this level (0..63)")
    com.add_argument("--sig-edge", type=int, default=0, help="1..15: also require the microprice signal")
    com.add_argument("--guard", action="store_true", help="no order for a stock whose own book is locked or crossed")
    p = sub.add_parser("itch", parents=[com])
    p.add_argument("file")
    p.add_argument("--start", default="09:30:00", help="exchange time hh:mm:ss[.fraction]")
    p.add_argument("--no-shift", action="store_true", help="keep the prices and one base price (then at most one stock fits the price window)")
    p.add_argument("--own-base", action="store_true", help="keep the prices and give every stock its own base price and threshold")
    p.set_defaults(f=cmd_itch)
    p = sub.add_parser("pcap", parents=[com])
    p.add_argument("file")
    p.add_argument("--port", type=int, help="UDP destination port of the feed")
    p.set_defaults(f=cmd_pcap)
    p = sub.add_parser("gen", parents=[com])
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--pcap", help="also write the frames as a pcap file")
    p.set_defaults(f=cmd_gen)
    p = sub.add_parser("report")
    p.add_argument("dirs", nargs="+")
    p.set_defaults(f=cmd_report)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
