# v3 timing restructure (critical-path reduction)

Scope: the earlier fixed-format ITCH-lite design (`mdp_top`, `mdp_book`). The
`mdp_fifo` change also reaches the ITCH 5.0 design, which instantiates it; its
pipeline regression (14 tests) gives the same total sim time before and after
(1,351,520.01 ns). See `TIMING_LOG.md` ("ITCH-lite history") for the Vivado runs
this follows. That log found the 4.0 ns limiter to be input decode: message-FIFO
read pointer (fan-out 137) -> LUTRAM read -> bypass mux -> 32-bit price compare ->
drop logic -> `book/state`. Changes 6 and 8 below target that path directly;
changes 1-5 target the 6.4 ns worst path, which the log shows was not the
limiter at 4.0 ns.

Status: RTL changed and verified in simulation; **not yet re-run in Vivado**.
The numbers below are from the open-source Yosys STA proxy (`make sta`), which
counts cell delays only (no routing, no CARRY4/MUXF7/F8 arcs). Use it to compare
versions, not as a timing sign-off. Behaviour is cycle-for-cycle identical to v2.2
(same latency: Add 3 cycles, Del/Exe 4; same regression sim time to the ns).

## Starting point (Vivado 2026.1, xc7k70tfbg676-2, OOC post-route)

| Period | WNS |
|---|---|
| 6.4 ns (156.25 MHz) | +0.592 |
| 5.0 ns (200 MHz) | +0.059 |
| 4.0 ns (250 MHz) | -0.702 |
| 3.3 ns (303 MHz) | -1.504 |

Worst path at 6.4 ns: `u_book/w_sym_reg -> ord_lvl_reg/CE`, 8 logic levels,
5.55 ns, 86 % routing. Cone: `w_sym` (fanout 98) -> 4:1 mux of `mask[]` -> 64-bit
priority encoder -> `ask_lvl_c <= thr_lvl` compare -> fire decision -> 40-wide CE.
(The CE part was already removed in v2.2; the rest was still there.)

## Changes

| # | Where | Change | Why |
|---|---|---|---|
| 1 | `mdp_book` trigger | Fire decision is `cfg_en && \|(sel_ask & thr_mask)`; `thr_mask` is a static 64-bit "levels <= threshold" mask (2-cycle settle after cfg change) | "lowest ask <= thr" == "some ask bit at or below thr is set". Removes priority encoder + 6-bit compare from the fire path; it now runs in parallel with the encoder |
| 2 | `mdp_book` occupancy | `sel_bid` / `sel_ask` flop copies of the updated symbol's rows, loaded in the same cycle as the `mask[]` write | BT encodes flops directly; the `w_sym` 4:1 mux and its 98-fanout net leave the BT cycle |
| 3 | `mdp_book` encoder | Two-level priority encoder (8 groups of 8) | Bounded depth instead of whatever the tool builds from a 64-step `for` loop (Yosys built a 7-LUT chain) |
| 4 | `mdp_book` occupancy bit | Add: `(a^b) != ((a\|b)<<1)` for `a+b != 0`; Del/Exe: `a != b` for `a-b != 0` | Zero test without waiting for a 32-bit carry chain |
| 5 | `mdp_book` execute | One 33-bit subtract; borrow = "execute >= remaining" | Was: 32-bit compare -> mux -> second 32-bit subtract |
| 6 | `mdp_book` price check | One 33-bit subtract for `px >= base` and `px - base < 64` | Shares the carry chain |
| 7 | `mdp_book` | Symbol register `w_sym` loaded at accept for Add (drops `m_sym`) | Row copies read `mask[]` with one index -> fewer LUTs |
| 8 | `mdp_fifo` | Head register: `rd_data` is a flop loaded with `mem[next rp]`, with write-forward; next rp is a mux of `rp`/`rp+1` flops | Book's RAM read addresses now start at a flop, not at read-pointer -> LUTRAM -> mux |

## Results (Yosys STA proxy, `make sta`, same script for both)

| | v2.2 | v3 |
|---|---|---|
| Worst arrival (cell delay only) | 7.15 ns, 13 cells, book trigger cone | 3.88 ns, 6 cells, msg FIFO head -> book decode -> level-RAM address |
| LUT (all sizes) | ~2,490 | ~3,390 |
| FF | ~1,760 | ~2,040 |
| LUTRAM (RAM64M / RAM32M) | 355 / 14 | 355 / 14 |

Area cost is real: roughly +900 LUT and +280 FF in the Yosys mapping (row copies,
tree encoder, threshold mask, 208 FIFO head flops). Still ~8 % of an xc7k70t.
Vivado's numbers will differ.

## Verification

- cocotb regression 10/10, total sim time identical to v2.2 (779,968.01 ns), so
  the change is cycle-exact on every test.
- Long random run: 8 seeds x 3000 frames, bit-exact vs the Python model.
- Mutation test 16/16 killed (2 new mutants aimed at the v3 logic: row copy not
  cleared on Del/Exe, FIFO head missing the write forward).
- `make formal`: Yosys SAT proof, for all 2^64 input pairs, that the carry-free
  zero test and the single-subtract execute path equal the v2.2 expressions.
- Verilator `-Wall` lint clean.

## To do on the Windows/Vivado machine

1. `make vivado` then `make sweep` (6.4 / 5.0 / 4.0 / 3.3 ns).
2. Fill the table below and read `worst_paths_4.0ns.rpt` for the next limiter.
   Expected next suspects: msg FIFO head -> decode -> 512-deep level-LUTRAM read,
   and the 1024-deep order-table LUTRAM read (16 x RAM64M + MUXF7/F8).

| Period | v2.2 WNS | v3 WNS |
|---|---|---|
| 6.4 ns | +0.592 | |
| 5.0 ns | +0.059 | |
| 4.0 ns | -0.702 | |
| 3.3 ns | -1.504 | |
