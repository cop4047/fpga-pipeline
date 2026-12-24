# Audit findings

Bugs and limits, **reported, not fixed by the audit**. Each has a test or command that shows it. Tests marked *xfail* keep a run green while the bug is there and turn it red once it is
fixed, so that the marker gets removed.

| # | Finding | Weight | Shown by |
|---|---|---|---|
| 1 | The target part cannot carry 10GBASE-R | rules out every board with it; the timing of the logic stays valid | `pytest tests/test_repo.py -k 10g` (xfail) |
| 2 | *Fixed in 953f436.* In a fresh clone `make ptp-sim` ran a design from October, not the RTL | | `pytest tests/test_repo.py -k compiled` now guards it |
| 3 | *Fixed on 2026-12-24, see [FIXES.md](FIXES.md).* A frame with a wrong checksum still sent an order | | `make -C tests/moonshot badfcs` now guards it |
| 4 | Orders vanish when the MAC is not ready | documented requirement, but the loss is silent | `make -C tests/moonshot direct` |
| 5 | *Fixed in 958001a.* The README contradicted its own table on 222 MHz | | |
| 6 | The planned Alveo U50 is discontinued | plan | [AMD XCN26004](https://docs.amd.com/v/u/en-US/XCN26004) |

**1. Target part.** All post-route results are for `xc7k70tfbg676-2`. In the FBG676 package a -2 Kintex-7 transceiver reaches 6.6 Gb/s; 10GBASE-R needs 10.3125 (AMD DS182 v2.16, table 56, read in a
[mirror copy](https://yibeiic-shop.oss-cn-hangzhou.aliyuncs.com/media/store/1/file/20250403/1743664873861207.pdf)). The same table allows 10.3125 Gb/s in the FBG484 package, in which the data sheet also
lists the XC7K70T, with Vivado 2017.1 or newer.

**3. Wrong checksum**, as the audit found it. `s_axis` had no error input. In the test a sell order at $151.00 arrived as $150.00, the MAC flagged the frame, and the buy order left 4 cycles later [simulation]. The book kept
the wrong order as well. On the eight real windows the MAC's verdict came in the same beat as the message's last byte for 210 of 214 orders [model; packets rebuilt from timestamps]; for the other 4 the order started
before the verdict existed. Since the fix every message waits for the verdict: 202 of these orders leave as before, 8 leave 1 to 12 cycles later, and those 4 about 1 µs later [simulation].

**4. No `tready` on `m_axis`.** `docs/ITCH50.md` asks for a MAC that takes 12 beats in a row and buffers. With one that does not, 28 of 35 orders in bursts lost their first beats, 63 in all [simulation].
They leave with a *valid* checksum and pieces of the IP header as destination address: nobody receives them, while the design counts them as sent and adds them to the exposure. A 64-beat FIFO that is bypassed while
empty cures it without an extra cycle (`tb_txfifo` in `tests/moonshot/w2w_top.sv`).

**5. 222 MHz.** The introduction quotes run 19 (+0.134 ns at 222 MHz, -0.320 ns at 250). The table quotes run 21, the current RTL: -0.045 and -0.586 ns [post-route, `syn/runs/21-ram-read-enable`].

## Checked without a finding

- **Hardcoded paths to the original repository**, in all tracked files: no script uses one. `syn/build.tcl:4` names the author's folder in a comment, `syn/run_sweep_par.bat:7` the Vivado installation. The reports in
  `syn/runs` and the two compiled simulations of finding 2 contain old absolute paths.
- **Trigger switched on over a filled book**: RTL and model agree, but no document says so: nothing is sent at once. The order leaves on the stock's next accepted message, whatever that is, for instance a
  buy order, at the best ask of that moment [simulation, `make -C tests/moonshot enable`].
- **Orders on the wire**: 10,216 orders from damaged and dependent traffic at line rate and 214 from real messages all left as valid 10GBASE-R frames equal to the golden model's [simulation, `tests/moonshot`].
