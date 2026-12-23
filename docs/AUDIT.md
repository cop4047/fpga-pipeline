# Audit findings

Bugs and limits, **reported and not fixed**. Each has a test or command that shows it. Tests marked *xfail* keep a run green while the bug is there and turn it red once it is
fixed, so that the marker gets removed.

| # | Finding | Weight | Shown by |
|---|---|---|---|
| 1 | The target part cannot carry 10GBASE-R | rules out every board with it; the timing of the logic stays valid | `pytest tests/test_repo.py -k 10g` (xfail) |
| 2 | In a fresh clone `make ptp-sim` runs a design from October, not the RTL | the documented regression fails for everybody else and never reaches the current pipeline | `pytest tests/test_repo.py -k compiled` (xfail) |
| 3 | A frame with a wrong checksum still sends an order | a wrong order on a damaged link | `make -C tests/moonshot badfcs` |
| 4 | Orders vanish when the MAC is not ready | documented requirement, but the loss is silent | `make -C tests/moonshot direct` |
| 5 | The README says that 222 MHz is met, its own table says that it is not | wording | README, introduction and "Vivado timing" row |
| 6 | The planned Alveo U50 is discontinued | plan | [AMD XCN26004](https://docs.amd.com/v/u/en-US/XCN26004) |

**1. Target part.** All post-route results are for `xc7k70tfbg676-2`. In the FBG676 package a -2 Kintex-7 transceiver reaches 6.6 Gb/s; 10GBASE-R needs 10.3125 (AMD DS182 v2.16, table 56, read in a
[mirror copy](https://yibeiic-shop.oss-cn-hangzhou.aliyuncs.com/media/store/1/file/20250403/1743664873861207.pdf)). The same table allows 10.3125 Gb/s in the FBG484 package, in which the data sheet also
lists the XC7K70T, with Vivado 2017.1 or newer.

**2. Compiled simulations in git.** `tb_itch/sim_build_pipeline/sim.vvp` and `tb_itch/sim_build/sim.vvp` have been tracked since 17 October 2026 (89fa290). A checkout writes `rtl/` before `tb_itch/`, so make takes the
old file for newer than the RTL and skips the compiler. Seen in a fresh clone of a53fa4e: of the five simulations of `make ptp-sim` only the one-clock pipeline has no compile step; it runs a design without
`mdp_ouch_tx`, fails 25 of its 27 tests (the old watch-list port has half the width) and ends the recipe before the two-clock pipeline. There is no false pass. After `touch rtl/*.sv` make compiles as it should.

**3. Wrong checksum.** `s_axis` has no error input. In the test a sell order at $151.00 arrives as $150.00, the MAC flags the frame, and the buy order leaves 4 cycles later [simulation]. The book keeps the wrong
order as well. On the eight real windows the MAC's verdict came in the same beat as the message's last byte for 210 of 214 orders [model; packets rebuilt from timestamps], so there an error input would stop the
order without costing a cycle. For the other 4 the order starts before the verdict exists.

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
