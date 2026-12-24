#!/usr/bin/env python3
"""Checks census.cpp: the same table once more in plain Python, for the few stocks whose messages the census has written to files.

  recount.py CENSUS FILE ...      CENSUS: the program; it reads all the files one after the other, as if they were the whole feed
"""
import re
import subprocess
import sys
from collections import Counter, defaultdict

OPEN = 34_200 * 10**9


def be(b):
    return int.from_bytes(b, "big")


def count(paths):
    n, most, types = Counter(), Counter(), defaultdict(set)
    seen, top_ref, last = set(), 0, 0
    for path in paths:
        orders, book, state = {}, {"B": {}, "S": {}}, None           # reference -> [side, price, shares]; price -> [shares, orders]
        raw, pos = open(path, "rb").read(), 0

        def move(side, px, shs, orders_more):
            lv = book[side].setdefault(px, [0, 0])
            lv[0] += shs
            lv[1] += orders_more
            most["shares on one price level"] = max(most["shares on one price level"], lv[0])
            most["orders on one price level"] = max(most["orders on one price level"], lv[1])
            if not lv[1]:
                del book[side][px]

        def add(ref, side, px, shs):
            nonlocal top_ref
            n["new"] += 1
            n["used before"] += ref in seen
            n["lower than an earlier one"] += ref < top_ref
            seen.add(ref)
            top_ref = max(top_ref, ref)
            n["not a whole cent"] += px % 100 != 0
            n["1 dollar or more"] += px % 100 != 0 and px >= 10_000
            most["highest price"] = max(most["highest price"], px)
            most["shares in one order"] = max(most["shares in one order"], shs)
            orders[ref] = [side, px, shs]
            move(side, px, shs, 1)
            most["orders of one stock"] = max(most["orders of one stock"], len(orders))

        while pos < len(raw):
            size = be(raw[pos:pos + 2])
            m, pos = raw[pos + 2:pos + 2 + size], pos + 2 + size
            t, ns = chr(m[0]), be(m[5:11])
            n["messages"] += 1
            types[t].add(size)
            n["timestamp before"] += ns < last
            last = ns
            if t == "H":
                state = chr(m[19])
            if t not in "AFECXDU":
                continue
            n["change a book"] += 1
            n["before 9:30"] += ns < OPEN
            if t in "AF":
                add(be(m[11:19]), chr(m[19]), be(m[32:36]), be(m[20:24]))
            else:
                ref = be(m[11:19])
                side, px, left = orders[ref]                          # a KeyError here would be an unknown reference
                gone = left if t in "DU" else be(m[19:23])
                n["more shares than are left"] += gone > left
                n["0 shares"] += gone == 0
                if gone >= left:
                    del orders[ref]
                    move(side, px, -left, -1)
                else:
                    orders[ref][2] -= gone
                    move(side, px, -gone, 0)
                if t == "U":
                    add(be(m[19:27]), side, be(m[31:35]), be(m[27:31]))
            if ns < OPEN or not book["B"] or not book["S"]:
                continue
            n["leave a bid and an ask"] += 1
            bid, ask = max(book["B"]), min(book["S"])
            if bid >= ask:
                n["stock trading" if state == "T" else "halted or paused"] += 1
                continue
            n["above 31 cents"] += ask - bid > 3100
            most["they had together"] = max(most["they had together"], book["B"][bid][0] + book["S"][ask][0])
    return n, most, types


def main():
    census, paths = sys.argv[1], sys.argv[2:]
    if not paths:
        print("no files: the census writes them, see the Makefile")
        return 2
    text = subprocess.run([census], input=b"".join(open(p, "rb").read() for p in paths), stdout=subprocess.PIPE, check=True).stdout.decode()
    n, most, types = count(paths)
    bad, checked = [], 0

    def compare(what, mine, line):
        nonlocal checked
        checked += 1
        if mine != line:
            bad.append(f"{what}: census {line}, recount {mine}")

    head = re.match(r"(\d+) messages .*; (\d+) change a book", text)
    compare("messages", (n["messages"], n["change a book"]), tuple(map(int, head.groups())))
    got = re.search(r"length of each type:(.*)", text)[1].split()
    compare("lengths", {t: sorted(s) for t, s in types.items()}, {t: [int(x) for x in s.split("-")] for t, s in zip(got[::2], got[1::2])})
    lines = text.splitlines()
    for what, value in list(n.items()) + list(most.items()):
        if what in ("messages", "change a book"):
            continue
        where = {"new": "order reference used before", "used before": "order reference used before", "0 shares": "0 shares", "before 9:30": "book changes before 9:30"}.get(what, what)
        line = [x for x in lines if where in x]
        if len(line) != 1:
            raise RuntimeError(f"{len(line)} lines of the census contain \"{where}\"")
        numbers = re.findall(r"(\d+)(?:  of (\d+)|$)", line[0].split("  ", 1)[1].strip())
        compare(what, value, int(numbers[-1][1 if what == "new" else 0]))
    print("\n".join(bad) if bad else f"{n['messages']:,} messages of {len(paths)} stocks: all {checked} numbers of the census agree with the recount")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
