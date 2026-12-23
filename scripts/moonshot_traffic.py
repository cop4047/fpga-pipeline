#!/usr/bin/env python3
"""What the traffic says about two ideas in docs/research/MOONSHOT.md, counted on replay folders (scripts/replay_itch_pcap.py).

1. Speculative start: raise the order frame before the message is complete, abort it if there is no trigger.  How many frames
   would be aborted for every real order, if the transmitter starts at a given byte of the message and only for a symbol that is armed
   (its ask is not at or below the threshold already)?
2. The MAC's verdict on the checksum arrives with the last beat of the frame.  An order leaves 4 cycles after the beat that holds the
   message's last byte (5 for a Replace).  For how many orders is the verdict known by then?
3. How many market-data bytes are on the wire in front of the byte that decides?  A system that starts at the first bit need not wait for them.

  moonshot_traffic.py FOLDER [FOLDER ...]

The packets of the real folders are rebuilt from Nasdaq's timestamps (the files hold no packets), so 2. and 3. depend on that assumption, 1. does not.
Model only, no RTL.  Folders are read in parallel.
"""
import json
import multiprocessing
import os
import struct
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "model"))
import itch50 as I  # noqa: E402

BYTE_NS = 0.8
POINTS = (("type", "byte 0, A F U of any stock"), ("locate", "byte 2, A F U of an armed watched stock"),
          ("side", "byte 19, sell Add / Replace of a sell, armed watched stock"))


class Spec(I.Model):
    """The golden model; every message is first looked at the way a speculative transmitter would."""

    def __init__(self, cfg):
        super().__init__(cfg)
        self.on, self.loc = False, {}                   # locate code -> symbol, learnt from the Adds
        self.starts = dict.fromkeys((k for k, _ in POINTS), 0)
        self.missed = 0                                 # orders that none of the start rules had foreseen

    def _message(self, m):
        t, n = chr(m[0]), len(self.orders_tx)
        side = locate = False
        if t in "AFU" and len(m) == I.MSG_LEN[m[0]]:
            code = I.be(m[1:3])
            if t != "U":
                if code and m[24:32] in self.cfg.watch:
                    self.loc[code] = self.cfg.watch.index(m[24:32])
                sym = self.cfg.watch.index(m[24:32]) if m[24:32] in self.cfg.watch else None
                sell = m[19] == I.SIDE_S
            else:
                e = self._lookup(I.be(m[11:19]))
                sym, sell = (e[1], e[2] == 1) if e else (self.loc.get(code), False)
            locate = sym is not None and not self.fired[sym]
            side = locate and sell
            if self.on:
                self.starts["type"] += 1
                self.starts["locate"] += locate
                self.starts["side"] += side
        super()._message(m)
        if self.on and len(self.orders_tx) > n:
            self.missed += not side


def busiest(cycles, second=round(1e9 / (8 * BYTE_NS))):
    """Most starts in any second."""
    best = tail = 0
    for head, c in enumerate(cycles):
        while c - cycles[tail] >= second:
            tail += 1
        best = max(best, head + 1 - tail)
    return best


def analyse(folder):
    d = json.load(open(os.path.join(folder, "replay.json")))
    c = d["cfg"]
    cfg = I.Cfg(**{k: v for k, v in c.items() if k not in ("session", "watch")})
    cfg.session, cfg.watch = bytes.fromhex(c["session"]), [bytes.fromhex(w) for w in c["watch"]]
    raw, frames, p = open(os.path.join(folder, "frames.bin"), "rb").read(), [], 0
    while p < len(raw):
        n = struct.unpack_from("<I", raw, p)[0]
        frames.append(raw[p + 4:p + 4 + n])
        p += 4 + n
    cycle = struct.unpack(f"<{len(frames)}Q", open(os.path.join(folder, "starts.bin"), "rb").read())
    m = Spec(cfg)
    when = {k: [] for k, _ in POINTS}                   # cycle of every start
    for i, f in enumerate(frames):
        if i == d["opening_frames"]:
            m.on, first = True, len(m.orders_tx)
        old = dict(m.starts)
        m.process_frame(f)
        for k, n in m.starts.items():
            when[k] += [cycle[i]] * (n - old[k])
    behind, front = [], []                              # per order: beats behind the message's last byte, bytes up to and with it
    for k in m.order_msg[first:]:
        fno, byte = m.emit_pos[k]
        behind.append((len(frames[fno]) - 1) // 8 - byte // 8)
        front.append(byte + 1)
    kinds = "".join(chr(m.emitted[k][0]) for k in m.order_msg[first:])
    return dict(name=os.path.basename(os.path.normpath(folder)), orders=len(behind), starts=m.starts, missed=m.missed, behind=behind, front=front, kinds=kinds,
                busiest={k: busiest(v) for k, v in when.items()},
                frames=len(frames) - d["opening_frames"], seconds=d["info"]["span_us"] / 1e6)


def main():
    folders = sys.argv[1:]
    if not folders or folders[0].startswith("-"):
        raise SystemExit(__doc__)
    with multiprocessing.Pool(min(8, len(folders))) as pool:
        res = pool.map(analyse, folders)
    orders = sum(r["orders"] for r in res)
    kinds = "".join(r["kinds"] for r in res)
    print(f"{len(res)} folders, {sum(r['seconds'] for r in res):.1f} s of traffic, {orders} orders, triggered by "
          + ", ".join(f"{kinds.count(k)} {k}" for k in "AFUEXDC"))
    print(f"orders whose trigger is not a sell Add or a Replace of a sell order: {sum(r['missed'] for r in res)}")
    print("\n| Frame starts at | ns before the end of an Add | Starts | Aborted per order | Starts in the busiest second |\n|---|---|---|---|---|")
    for k, what in POINTS:
        s = sum(r["starts"][k] for r in res)
        worst = max(r["busiest"][k] for r in res)
        lead = {"type": 35, "locate": 33, "side": 16}[k] * BYTE_NS
        print(f"| {what} | {lead:.1f} | {s:,} | {(s - orders) / orders:,.0f} | {worst:,.0f} |")
    b = [x for r in res for x in r["behind"]]
    print(f"\nchecksum verdict: with the message's own last beat for {sum(x == 0 for x in b)} of {len(b)} orders, "
          f"at most 3 beats later for {sum(x <= 3 for x in b)}, later than the order starts for {sum(x > 3 for x in b)}")
    b = sorted(x for r in res for x in r["front"])
    low, mid, high = b[0], b[(len(b) - 1) // 2], b[-1]
    print(f"market-data frame up to the deciding byte: {low} bytes at least, median {mid}, most {high} "
          f"= {low * BYTE_NS:.1f}, {mid * BYTE_NS:.1f}, {high * BYTE_NS:.1f} ns behind the first bit of its destination address")


if __name__ == "__main__":
    main()
