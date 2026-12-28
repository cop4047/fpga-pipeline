#!/usr/bin/env python3
"""How often do ITCH messages need the result of the one in front, and what would a book lose that waits for it?  (docs/research/QUESTION.md)

  conflicts.py FOLDER [FOLDER ...]      replay folders (scripts/replay_itch_pcap.py), pooled; prints the tables of the document
  conflicts.py --why FOLDER ...         which hazard the difference comes from, with and without the wait for the end of the packet, and window by window
  conflicts.py --rtl FOLDER ...         the forwarding book of this model against rtl_update.f32, which tb_itch/replay writes: every book update
  conflicts.py --burst                  Cancels for one order at line rate: how long until a book that waits loses a message
  -j N    folders at a time (default 6)

A MODEL of timing, not RTL.  What it assumes: messages wait until the last beat of their packet, then go to the book one after the other; every
book has the 4 cycles from message to new best price that today's has; a conflict only delays the message that needs the result, and with
it those behind.  Whether a message changes the book, and which stock and set it touches, comes from the golden model.
"""
import array
import itertools
import json
import multiprocessing
import os
import struct
import sys

sys.dont_write_bytecode = True
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "model"))
import itch50 as I  # noqa: E402
import itch_replay as R  # noqa: E402

NS = R.CYCLE_PS / 1000
SETS = 1 << 12                      # ORD_AW of mdp_itch_top: the set of the order table is ref[11:0]
MANY = 1 << 18                      # the same for a book of every stock, which needs a larger table
HOLD = 128                          # places in the hold FIFO
BOOKS = ("forward", "stall, exact", "stall, cautious", "stall per stock", "one at a time")
# Smallest distance in cycles to a step on the same set of the order table, on the same stock, and between the two halves of a replace.
WAIT = {"stall, exact": (4, 2, 2), "stall, cautious": (4, 2, 2), "stall per stock": (4, 4, 4),
        "only replaces wait, for themselves": (1, 1, 2), "waits for the order table only": (4, 1, 1), "waits for the top of book only": (1, 2, 2)}
WHY = ("forward",) + tuple(WAIT)[3:] + ("stall, cautious",)
ORDER = frozenset(b"AFECXDU")
PCTS = (50, 99, 99.9, 99.99)


class Msg:
    """One message as the timing needs it."""
    __slots__ = ("ns", "size", "kind", "stock", "ref", "ref2", "hit", "half")

    def __init__(self, m):
        self.ns, self.size, self.kind = R.msg_ns(m), len(m) + 2, m[0]
        self.stock = I.be(m[1:3])
        order = m[0] in ORDER and len(m) == I.MSG_LEN[m[0]]
        self.ref = I.be(m[11:19]) if order else None
        self.ref2 = I.be(m[19:27]) if order and m[0] == 85 else None
        self.hit = self.half = False                # changed the book; a replace whose new order could not be stored


def two(m):
    return m.ref2 is not None


# ------------------------------------------------------------------ the books
def steps(m, book, sets):
    """[(set, stock)] of the one or two steps of a message that count as a change of the book, for the detector of this book; None: a step that does not."""
    if m.ref is None or (book == "stall, exact" and not m.hit):
        return [None] * (1 + two(m))
    out = [(m.ref % sets, m.stock)]
    if two(m):
        out.append(None if m.half and book == "stall, exact" else (m.ref2 % sets, m.stock))
    return out


def run(msgs, seen, free, book, sets=SETS):
    """Cycle of the first step and of the one that brings the new best price, for every message.  seen: cycle of its last byte, free: of its packet's last beat."""
    out, t = [], -10
    if book == "forward":
        for m, v in zip(msgs, free):
            a = max(v, t + 1)
            t = a + two(m)
            out.append((a, t - (m.half and two(m))))
        return out
    if book == "one at a time":
        t = -100
        for m, v in zip(msgs, free):
            a = max(v, t)
            t = a + (6 if two(m) and m.hit and not m.half else 4 if m.hit else 3)
            out.append((a, a + (2 if two(m) and m.hit and not m.half else 0)))
        return out
    far, near, own = WAIT[book]
    last = []                                       # (cycle, set, stock) of the steps that can still matter
    for m, v in zip(msgs, free):
        at = []
        for step in steps(m, book, sets):
            a = max(v, t + 1)
            if step:
                for c, s0, k0 in last:
                    if at and c == at[-1]:          # its own first half: the table hands that over directly, tests/stall/books.py
                        a = max(a, c + own)
                        continue
                    if s0 == step[0]:
                        a = max(a, c + far)
                    if k0 == step[1]:
                        a = max(a, c + near)
                last = [x for x in last if x[0] > a - 4] + [(a, *step)]
            t = a
            at.append(a)
        out.append((at[0], at[0] if m.half else t))
    return out


def peak(seen, runs):
    """Most places of the hold FIFO in use at once, without the message that the book is just taking."""
    k = best = 0
    for i, (a, _) in enumerate(runs):
        while k < len(seen) and seen[k] <= a:
            k += 1
        best = max(best, k - i - 1)
    return best


# ----------------------------------------------------------------- the packets
def wire(msgs, rate=1, hold_ns=0):
    """Rule of R.packetise for a link `rate` times as fast, and a sender that waits hold_ns for more messages.  (last byte, last beat) in cycles."""
    beat, t0 = 8 * rate, msgs[0].ns
    due = [-(-(m.ns - t0) * 1000 // R.CYCLE_PS) for m in msgs]
    wait = hold_ns * 1000 // R.CYCLE_PS
    seen, free, i, idle, n = [], [], 0, 0, len(msgs)
    while i < n:
        now, j, size, ends = max(due[i], idle), i, I.BLOCKS_OFF, []
        if wait:                                    # a packet that is full leaves at once
            now = max(now, due[i] + wait)
        while j < n and due[j] <= now and size + msgs[j].size <= R.MAX_FRAME:
            size += msgs[j].size
            ends.append(size - 1)
            j += 1
        if wait and j < n and due[j] <= now:
            now = max(due[j], idle)
        seen += [now + e // beat for e in ends]
        free += [now + (size - 1) // beat] * len(ends)
        idle = now + -(-(size + 24) // beat)
        i = j
    return seen, free


def load(folder):
    """Messages of a folder after its opening book, the same for its packets as they are in the folder, and the messages that changed the book."""
    d = json.load(open(os.path.join(folder, "replay.json")))
    c = d["cfg"]
    cfg = I.Cfg(**{k: v for k, v in c.items() if k not in ("session", "watch")})
    cfg.session, cfg.watch = bytes.fromhex(c["session"]), [bytes.fromhex(w) for w in c["watch"]]
    raw, frames, p = open(os.path.join(folder, "frames.bin"), "rb").read(), [], 0
    while p < len(raw):
        n = struct.unpack_from("<I", raw, p)[0]
        frames.append(raw[p + 4:p + 4 + n])
        p += 4 + n
    starts = struct.unpack(f"<{len(frames)}Q", open(os.path.join(folder, "starts.bin"), "rb").read())
    m = R.Checked(cfg)
    for f in frames:
        m.process_frame(f)
    opening = d["opening_frames"]
    skip = sum(f < opening for f, _ in m.emit_pos)
    msgs = [Msg(x) for x in m.emitted[skip:]]
    for k in m.tob_msg:
        if k >= skip:
            msgs[k - skip].hit = True
    for k in m.half_msg:
        if k >= skip:
            msgs[k - skip].half = True
    seen = [starts[f] + e // 8 for f, e in m.emit_pos[skip:]]
    free = [starts[f] + (len(frames[f]) - 1) // 8 for f, _ in m.emit_pos[skip:]]
    return msgs, seen, free


def count(v, into):
    for x in v:
        into[x] = into.get(x, 0) + 1


def pct(h, p):
    """Nearest rank in a histogram {value: how many}."""
    n = sum(h.values())
    left = max(1, -(-n * round(p * 100) // 10000))
    for x in sorted(h):
        left -= h[x]
        if left <= 0:
            return x


def latencies(msgs, seen, runs):
    """Cycles from the last byte of a message to the new best price, for those that change the book."""
    return [b + 4 - s for m, s, (_, b) in zip(msgs, seen, runs) if m.hit]


def order_facts(msgs):
    """What does not depend on packets: how many messages in front is the last one about the same order / stock?"""
    n = dict(order=0, ref1=0, ref2=0, ref3=0, stock1=0, ref1_ns=0, stock1_ns=0, run=0)
    prev, run_ = [], 0
    for m in msgs:
        if m.ref is None:
            prev = (prev + [None])[-3:]
            run_ = 0
            continue
        n["order"] += 1
        mine = {m.ref, m.ref2} - {None}
        d = next((k for k, x in enumerate(reversed(prev), 1) if x and mine & x[0]), 0)
        if d:
            n[f"ref{d}"] += 1
        if d == 1:
            n["ref1_ns"] += m.ns - prev[-1][2] <= 3 * NS
        if prev and prev[-1] and prev[-1][1] == m.stock:
            n["stock1"] += 1
            n["stock1_ns"] += m.ns - prev[-1][2] <= 3 * NS
        run_ = run_ + 1 if d == 1 else 1
        n["run"] = max(n["run"], run_)
        prev = (prev + [(mine, m.stock, m.ns)])[-3:]
    return n


CASES = [("as in the folder", 1, 0), ("sender collects for 10 µs", 1, 10_000), ("sender collects for 100 µs", 1, 100_000),
         ("40 Gb/s, same clock", 4, 0), ("100 Gb/s, same clock", 10, 0)]


def study(folder):
    msgs, seen, free = load(folder)
    first = min(m.ns for m in msgs)
    again = wire(msgs)
    off = seen[0] - again[0][0]
    if [x + off for x in again[0]] != seen or [x + off for x in again[1]] != free or msgs[0].ns != first:
        raise SystemExit(f"{folder}: the packets rebuilt here are not those of the folder")
    res = dict(name=os.path.basename(os.path.normpath(folder)), n=len(msgs), hits=sum(m.hit for m in msgs), span=msgs[-1].ns - msgs[0].ns,
               facts=order_facts(msgs), hash=hash(tuple((m.ns, m.ref) for m in msgs)), lat={}, peak={}, late={}, own={})
    for scope in ("8 stocks", "every stock"):
        sets = SETS if scope == "8 stocks" else MANY
        if scope == "every stock":                  # every order message changes a book: the most work there can be
            for m in msgs:
                m.hit, m.half = m.ref is not None, False
        for name, rate, hold in CASES:
            s, f = (seen, free) if (rate, hold) == (1, 0) else wire(msgs, rate, hold)
            base = None
            for book in BOOKS:
                r = run(msgs, s, f, book, sets)
                lat = latencies(msgs, s, r)
                h = {}
                count(lat, h)
                base = base or lat
                key = (scope, name, book)
                res["lat"][key], res["peak"][key] = h, peak(s, r)
                more = [(x - y, m) for x, y, m in zip(lat, base, (m for m in msgs if m.hit)) if x > y]
                res["late"][key] = len(more)
                res["own"][key] = sum(d == 1 and two(m) for d, m in more)
    return res


# --------------------------------------------------------------------- output
def table(res, scope):
    print(f"\n### {scope}: last byte to new best price, cycles of 6.4 ns\n")
    print("| Packets | Book | p50 | p99 | p99.9 | p99.99 | max | Later than with forwarding | ... without replaces that are 1 cycle later | Most messages in the hold FIFO |\n|---|---|---|---|---|---|---|---|---|---|")
    for name, _, _ in CASES:
        for book in BOOKS:
            h = {}
            for r in res:
                for x, k in r["lat"][scope, name, book].items():
                    h[x] = h.get(x, 0) + k
            n, late, own = sum(h.values()), sum(r["late"][scope, name, book] for r in res), sum(r["own"][scope, name, book] for r in res)
            top = max(r["peak"][scope, name, book] for r in res)
            print(f"| {name} | {book} | " + " | ".join(str(pct(h, p)) for p in PCTS) + f" | {max(h)} | {late:,} of {n:,} ({100 * late / n:.3f} %) | {late - own:,} | {top}{' **lost**' if top >= HOLD else ''} |")


def report(folders, jobs):
    with multiprocessing.Pool(jobs) as pool:
        res = pool.map(study, folders, 1)
    print(f"{len(res)} folders, {sum(r['n'] for r in res):,} messages, {sum(r['hits'] for r in res):,} book updates")
    alone, known = [], set()                        # two watch lists share the same traffic: count it once
    for r in res:
        if r["hash"] not in known:
            known.add(r["hash"])
            alone.append(r)
    f = {k: (max if k == "run" else sum)(r["facts"][k] for r in alone) for k in alone[0]["facts"]}
    o = f["order"]
    print(f"\n{len(alone)} different stretches of traffic, {sum(r['n'] for r in alone):,} messages, {o:,} about orders, {sum(r['span'] for r in alone) / 1e9:.1f} s")
    print("same order as the message 1 / 2 / 3 in front: " + " / ".join(f"{f[k]:,} ({100 * f[k] / o:.2f} %)" for k in ("ref1", "ref2", "ref3")))
    print(f"   of those 1 in front, stamped at most 3 cycles later: {f['ref1_ns']:,} ({100 * f['ref1_ns'] / o:.3f} %)")
    print(f"same stock as the message in front: {f['stock1']:,} ({100 * f['stock1'] / o:.2f} %), stamped at most 3 cycles later: {f['stock1_ns']:,} ({100 * f['stock1_ns'] / o:.3f} %)")
    print(f"longest run of messages about one order, one directly behind the other: {f['run']}")
    table(res, "8 stocks")
    table(alone, "every stock")


def causes(folder):
    msgs, seen, free = load(folder)
    out = {}
    for wait, f in (("after the end of its packet", free), ("as soon as it is complete", seen)):
        for book in WHY:
            h = {}
            count(latencies(msgs, seen, run(msgs, seen, f, book)), h)
            out[wait, book] = h
    return os.path.basename(os.path.normpath(folder)), out


def why(folders, jobs):
    with multiprocessing.Pool(jobs) as pool:
        res = pool.map(causes, folders, 1)
    print("| A message goes to the book | Book | p50 | p99 | p99.9 | p99.99 | max |\n|---|---|---|---|---|---|---|")
    for key in res[0][1]:
        h = {}
        for _, o in res:
            for x, k in o[key].items():
                h[x] = h.get(x, 0) + k
        print(f"| {key[0]} | {key[1]} | " + " | ".join(str(pct(h, p)) for p in PCTS) + f" | {max(h)} |")
    print("\n| Window | Book updates | p99, forward | p99, stall, cautious | p99.9, forward | p99.9, stall, cautious |\n|---|---|---|---|---|---|")
    for name, o in res:
        a, b = (o["after the end of its packet", x] for x in ("forward", "stall, cautious"))
        print(f"| {name} | {sum(a.values()):,} | {pct(a, 99)} | {pct(b, 99)} | {pct(a, 99.9)} | {pct(b, 99.9)} |")


def against_rtl(folders):
    bad = 0
    for d in folders:
        msgs, seen, free = load(d)
        mine = latencies(msgs, seen, run(msgs, seen, free, "forward"))
        v = array.array("f")
        with open(os.path.join(d, "rtl_update.f32"), "rb") as fh:
            v.frombytes(fh.read())
        rtl = [round(x / NS) for x in v]
        diff = sum(a != b for a, b in itertools.zip_longest(mine, rtl))
        bad += diff
        print(f"{os.path.basename(os.path.normpath(d))}: {len(rtl):,} book updates in the RTL, {len(mine):,} in the model, {diff} differ in their cycle")
    return bad


def cancels(n):
    """n Cancels for one order, in full packets, one directly behind the other."""
    c = I.Cfg()
    msgs = [Msg(I.pack_add(7, I.SIDE_S, 1 << 20, c.watch[0], c.base_px))] + [Msg(I.pack_cancel(7, 1)) for _ in range(n)]
    for m in msgs:
        m.hit, m.ns = True, 0
    return msgs


def first_lost(seen, runs):
    """Which message is the first to find the hold FIFO full (counted from 1), or 0.  The message that the book is just taking still has its place then."""
    k = 0
    for i, (a, _) in enumerate(runs):
        while k < len(seen) and seen[k] <= a:
            k += 1
        if k - i - 1 >= HOLD:
            return k
    return 0


def burst():
    msgs = cancels(4000)
    seen, free = wire(msgs)
    for book in BOOKS + WHY[1:4]:
        r = run(msgs, seen, free, book)
        lost = first_lost(seen, r)
        print(f"{book}: " + (f"message {lost} finds no place, {seen[lost - 1] * NS / 1000:.2f} µs after the first" if lost
                             else f"never more than {peak(seen, r)} messages wait, all {len(msgs):,} taken"))


def main():
    a, jobs = sys.argv[1:], 6
    if "-j" in a:
        k = a.index("-j")
        jobs = int(a[k + 1])
        del a[k:k + 2]
    if a == ["--burst"]:
        burst()
    elif a[:1] == ["--rtl"] and a[1:]:
        raise SystemExit(1 if against_rtl(a[1:]) else 0)
    elif a[:1] == ["--why"] and a[1:]:
        why(a[1:], jobs)
    elif a and not a[0].startswith("-"):
        report(a, jobs)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
