"""How often is the feed silent for longer than cfg_ab_hold, so that a wrong number on one line makes the arbiter jump (docs/AUDIT.md, finding 18)?   python3 pauses.py <window> ...
The windows are those of span.py.  The packets are rebuilt from the time stamps of the messages, so the pauses are a model."""
import os
import struct
import sys

HOLDS = (400, 600, 2000, 65535)                                 # cycles of 6.4 ns: tb_itch/test_ab.py, lines.cpp, the setting's largest value
if len(sys.argv) < 2:
    sys.exit("no window: see tests/moonshot/real_windows.sh")
for d in sys.argv[1:]:
    raw = open(os.path.join(d, "frames.bin"), "rb").read()
    starts = memoryview(open(os.path.join(d, "starts.bin"), "rb").read()).cast("Q")
    pause, p, i, end = [], 0, 0, None
    while p < len(raw):
        n = struct.unpack_from("<I", raw, p)[0]
        if end is not None:
            pause.append(starts[i] - end)
        end = starts[i] + (n + 7) // 8
        i, p = i + 1, p + 4 + n
    assert i == len(starts) and min(pause) >= 0
    print(f"{os.path.basename(os.path.normpath(d))}: {i} packets; a pause longer than " + ", ".join(f"{h} cycles behind {100 * sum(x > h for x in pause) / len(pause):.1f} %" for h in HOLDS))
