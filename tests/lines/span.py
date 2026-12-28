"""How long does a line have to be out to miss 128 messages, so that its next packet is not used (docs/AUDIT.md, finding 16)?   python3 span.py <window> ...
The windows are those of tests/moonshot/real_windows.sh: frames.bin has all packets of the feed, each with its length in front, starts.bin the cycle (6.4 ns) in which each one starts.
The packets are rebuilt from the time stamps of the messages, so how messages share a packet is a model."""
import os
import struct
import sys

FAR = 128
if len(sys.argv) < 2:
    sys.exit("no window: see tests/moonshot/real_windows.sh")
for d in sys.argv[1:]:
    raw = open(os.path.join(d, "frames.bin"), "rb").read()
    starts = memoryview(open(os.path.join(d, "starts.bin"), "rb").read()).cast("Q")
    number, p = [], 0
    while p < len(raw):
        number.append(int.from_bytes(raw[p + 4 + 52:p + 4 + 60], "big"))
        p += 4 + struct.unpack_from("<I", raw, p)[0]
    assert len(number) == len(starts) and number == sorted(number)
    spans, j = [], 0
    for i in range(len(number)):                                # packet i is the first one that is missed, j the first one behind the outage
        while j < len(number) and number[j] < number[i] + FAR:
            j += 1
        if j == len(number):
            break
        spans.append((starts[j] - starts[i]) * 0.0064)
    spans.sort()
    at = lambda q: spans[int(q * (len(spans) - 1))]
    print(f"{os.path.basename(os.path.normpath(d))}: {len(number)} packets, 128 messages take {spans[0]:.1f} us at least, {at(.01):.1f} us (1 %), {at(.5):.0f} us (median), {at(.99):.0f} us (99 %)")
