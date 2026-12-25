#!/usr/bin/env python3
"""Which bits of the input does nobody look at?  Every bit of typical frames is flipped, one at a time, in front of the RTL, the C++ port and the model.

  bits.py             the map: for each field of the specifications how many of its bits change anything, now or in the messages that follow
  bits.py --check     only compare it with UNREAD below, the list that docs/research/SHARED.md explains
  bits.py [--check] GROUP ...     the same for some of the groups: A F E C X D U H skipped packet heartbeat "end of session"

A bit counts as read if flipping it changes a top of book, a drop, an order or one of the 11 counters.  The follow-up messages are chosen so that every
field with a meaning for the design must show: after an order of s shares, for example, s - 1 are taken away and then 1, which empties the level only if s was right.
Messages are tried in every byte lane they can start in.
"""
import sys

from trio import I, WHO, run

CFG = I.Cfg()                                                        # level 0 = $150.00, buy at $152.50 or less
AAPL, MSFT = I.STOCKS[0], I.STOCKS[1]
OLD, NEW, OTHER = 0x0123456789ABCDEF, 0x0FEDCBA987654321, 0x0011223344556677
SHS, PART, PX = 1000, 300, 1_502_000

HEADER = [("Ethernet destination", 0, 6), ("Ethernet source", 6, 6), ("EtherType", 12, 2), ("IP version, header length", 14, 1), ("IP type of service", 15, 1),
          ("IP total length", 16, 2), ("IP identification", 18, 2), ("IP flags, fragment offset", 20, 2), ("IP time to live", 22, 1), ("IP protocol", 23, 1),
          ("IP header checksum", 24, 2), ("IP source", 26, 4), ("IP destination (multicast group)", 30, 4), ("UDP source port", 34, 2), ("UDP destination port", 36, 2),
          ("UDP length", 38, 2), ("UDP checksum", 40, 2), ("MoldUDP64 session", 42, 10), ("MoldUDP64 sequence number", 52, 8), ("MoldUDP64 message count", 60, 2)]
COMMON = [("block length", -2, 2), ("type", 0, 1), ("stock locate", 1, 2), ("tracking number", 3, 2), ("timestamp", 5, 6)]
FIELDS = {"A": [("order reference", 11, 8), ("side", 19, 1), ("shares", 20, 4), ("stock", 24, 8), ("price", 32, 4)],
          "E": [("order reference", 11, 8), ("executed shares", 19, 4), ("match number", 23, 8)],
          "X": [("order reference", 11, 8), ("cancelled shares", 19, 4)],
          "D": [("order reference", 11, 8)],
          "U": [("original order reference", 11, 8), ("new order reference", 19, 8), ("shares", 27, 4), ("price", 31, 4)],
          "H": [("stock", 11, 8), ("trading state", 19, 1), ("reserved", 20, 1), ("reason", 21, 4)]}
FIELDS["F"] = FIELDS["A"] + [("attribution", 36, 4)]
FIELDS["C"] = FIELDS["E"] + [("printable", 31, 1), ("execution price", 32, 4)]
# the types the design skips, with their lengths in the specification
SKIPPED = {"S": 12, "R": 39, "Y": 20, "L": 26, "V": 35, "W": 12, "K": 28, "J": 35, "h": 21, "P": 44, "Q": 40, "B": 19, "I": 50, "N": 20, "O": 48}

UNREAD = {"packet": {"Ethernet destination", "Ethernet source", "IP type of service", "IP total length", "IP identification", "IP flags, fragment offset", "IP time to live",
                     "IP header checksum", "IP source", "IP destination (multicast group)", "UDP source port", "UDP length", "UDP checksum", "bytes behind the last block"},
          "A": set(), "F": {"attribution"}, "E": {"match number"}, "C": {"match number", "printable", "execution price"}, "X": set(), "D": set(), "U": set(),
          "H": {"reserved", "reason"}}
for _t in UNREAD.keys() - {"packet"}:
    UNREAD[_t] |= {"stock locate", "tracking number", "timestamp"}
UNREAD["heartbeat"] = UNREAD["end of session"] = UNREAD["packet"]


def msg(t):
    """(messages before, the message itself, messages after) for a type."""
    sell = I.pack_add(OLD, I.SIDE_S, SHS, AAPL, PX)
    take = lambda ref, q: [I.pack_cancel(ref, q - 1), I.pack_cancel(ref, 1)]
    ts = 34_200_123_456_789
    if t in "AF":
        return [], I.pack_add(NEW, I.SIDE_S, SHS, AAPL, PX, mpid=t == "F", ts=ts, locate=13), take(NEW, SHS)
    if t in "EC":
        return [sell], I.pack_exec(OLD, PART, with_price=t == "C", px=PX, ts=ts), take(OLD, SHS - PART)
    if t == "X":
        return [sell], I.pack_cancel(OLD, PART, ts), take(OLD, SHS - PART)
    if t == "D":
        return [sell], I.pack_delete(OLD, ts), [I.pack_cancel(OLD, 1)]
    if t == "U":
        return [sell], I.pack_replace(OLD, NEW, SHS, PX - 200, ts), take(NEW, SHS)
    if t == "H":                                                     # the end of a halt: the sell order behind it is bought only if every bit was right
        return [I.pack_trading_action(AAPL, b"P")], I.pack_trading_action(AAPL, b"T", b"LUDP", ts), [sell]
    body = bytes((37 * i + 11) & 255 for i in range(SKIPPED[t] - 1))
    return [], t.encode() + body, [sell]


def packets(before, frame_msgs, after, tail=b""):
    """One packet per message before and after; returns (frames, index of the packet in the middle)."""
    seq, out = 7, []
    for m in before:
        out.append(I.build_frame([m], CFG, seq))
        seq += 1
    out.append(I.build_frame(frame_msgs, CFG, seq) + tail)
    seq += len(frame_msgs)
    for m in after:
        out.append(I.build_frame([m], CFG, seq))
        seq += 1
    return out, len(before)


def scenarios():
    """(group, lane, frames, index of the frame to damage, [(field, offset in the frame, bytes)])"""
    last = I.pack_add(OTHER, I.SIDE_B, 100, MSFT, I.Cfg.base_px + 500)     # behind the message under test in the same packet: a wrong length moves it
    for t in "AFECXDUH":
        before, m, after = msg(t)
        for lane in range(8):
            pad = [I.pack_other(ord("S"), {1: 15, 2: 16, 3: 17, 4: 18, 5: 19, 6: 12, 7: 13}[lane])] if lane else []
            frames, i = packets(before, pad + [m, last], after)
            at = I.BLOCKS_OFF + sum(2 + len(p) for p in pad) + 2
            assert at % 8 == lane and frames[i][at:at + len(m)] == m
            yield t, lane, frames, i, [(n, at + o, k) for n, o, k in COMMON + FIELDS[t]]
    for t, n in SKIPPED.items():
        before, m, after = msg(t)
        frames, i = packets(before, [m, last], after)
        yield "skipped", t, frames, i, [("block length", 62, 2), ("type", 64, 1), ("everything else", 65, n - 1)]
    before, m, after = msg("A")
    frames, i = packets([last], [m], after, tail=b"\x00\x24A\xff")
    yield "packet", 0, frames, i, HEADER + [("bytes behind the last block", len(frames[i]) - 4, 4)]
    for name, count in (("heartbeat", 0), ("end of session", I.EOS_COUNT)):       # as the first packet: its number is the one all others are measured by
        frames = [I.build_frame([], CFG, 7, count=count) + bytes(4)] + packets([], [m], after)[0]
        yield name, 0, frames, 0, HEADER + [("bytes behind the last block", 62, 4)]


def measure(groups=()):
    """({(group, field): [bits tried, {who: bits read}, bits on which the three differ]}, number of runs)"""
    jobs, cases = [], []
    for group, lane, frames, i, fields in scenarios():
        if groups and group not in groups:
            continue
        jobs.append((None, None, len(cases)))
        base = len(cases)
        cases.append((CFG, frames))
        for name, at, n in fields:
            for bit in range(8 * n):
                f = bytearray(frames[i])
                f[at + bit // 8] ^= 0x80 >> bit % 8
                jobs.append(((group, name), base, len(cases)))
                cases.append((CFG, frames[:i] + [bytes(f)] + frames[i + 1:]))
    res = run(cases)
    out = {}
    for key, base, at in jobs:
        r = res[at]
        if key is None:
            assert r["rtl"] == r["cpp"] == r["model"] and r["rtl"].tob, "the undamaged frames already go wrong"
            continue
        o = out.setdefault(key, [0, dict.fromkeys(WHO, 0), 0])
        o[0] += 1
        for w in WHO:
            o[1][w] += r[w] != res[base][w]
        o[2] += not r["rtl"] == r["cpp"] == r["model"]
    return out, len(cases)


def problems(out):
    """Differences between the map and UNREAD, or between the three."""
    bad = []
    for (group, name), (tried, read, differ) in out.items():
        if differ:
            bad.append(f"{group}, {name}: RTL, C++ and model differ after {differ} of {tried} flips")
        if group == "skipped":
            want = {"block length": tried, "everything else": 0}.get(name)
        else:
            want = 0 if name in UNREAD[group] else tried
        if want is not None and set(read.values()) != {want}:
            bad.append(f"{group}, {name}: {read} of {tried} bits read, expected {want}")
    return bad


def main():
    args = sys.argv[1:]
    out, n = measure([a for a in args if a != "--check"])
    if not out:
        print(__doc__)
        return 2
    if "--check" not in args:
        print(f"{'':16}{'field':36}{'bits tried':>10}{'read':>8}")
        last = None
        for (group, name), (tried, read, _) in out.items():
            r = set(read.values())
            print(f"{group if group != last else '':16}{name:36}{tried:10}{r.pop() if len(r) == 1 else str(read):>8}")
            last = group
    bad = problems(out)
    print("\n".join(bad) if bad else f"{n:,} runs: RTL, C++ and model read the same bits, and leave out exactly the fields listed in bits.py")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
