# Experiments behind docs/research/MOONSHOT.md.  Simulation only; needs Verilator 5, g++, python3 with cocotb and pytest, and once the network (fetch_mac.sh).
#   make check         everything below that needs no Nasdaq file (first `make -j 10 traffic`, which is faster in parallel)
#   make rule          no simulator: the shadow trigger's rule against the golden model, exhaustively for a small market; tables of the
#                      document; ../test_repo.py
#   make lanes         digital wire-to-wire latency per byte lane, idle pipeline, compared with scripts/moonshot_budget.py
#   make stress        damaged and dependent traffic at line rate: every order frame on the wire, and the shadow trigger
#   make faults        four faults planted in the shadow trigger, each of which has to be noticed
#   make microprice    the shadow trigger must be WRONG with the microprice signal on
#   make enable        and WRONG once per stock when the trigger is switched on while the book already holds low sell orders
#   make direct        orders that follow each other through the TX FIFO; and the bug this was until it was built in, by hiding the MAC's
#                      tready from the design: beats are lost
#   make badfcs        a frame with a wrong checksum sends no order; and the bug this was until 2026-12-24, by hiding the MAC's error flag from
#                      the design
#   make damage        0 to 2 damaged frames in front of every frame of the stress, lane and pair cases: the same results as without them
#   make real REPLAY=<folder>    a folder made by scripts/replay_itch_pcap.py itch; `real_windows.sh build` makes the eight documented ones in
#                      out/real/ and `real_windows.sh run` simulates them one after another
#   make rates ITCH=<file>       speculative frame starts per second in Nasdaq's daily file, against Eurex's limit (no simulator)
#   make aborts        the same with the golden model on the eight windows: aborted frames per order (no simulator)
# Everything generated goes to build/, build_fast/ and out/ (ignored by git, delete them by hand).
ROOT  := $(abspath $(CURDIR)/../..)
B     ?= build
OUT   ?= out
MAC   := third_party/verilog-ethernet
RTL    = $(addprefix $(ROOT)/rtl/, mdp_fifo.sv mdp_pkt_fifo.sv mdp_sync2.sv mdp_async_fifo.sv mdp_rst_sync.sv mdp_ptp_rtc.sv mdp_lat_stats.sv mdp_lat_hist.sv \
           mdp_itch_unit.sv mdp_itch_frame.sv mdp_itch_book.sv mdp_ouch_tx.sv mdp_tx_fifo.sv mdp_rx_cdc.sv mdp_ab_trust.sv mdp_ab_arb.sv mdp_ouch_rx.sv mdp_order_track.sv mdp_itch_top.sv)
SEEDS ?= 1 2 3 4 5 6
SETS   = $(SEEDS:%=$(OUT)/stress%) $(SEEDS:%=$(OUT)/hot%)
SIM    = $(B)/Vw2w_top
PY     = python3 -B
BUDGET = $(PY) $(ROOT)/scripts/moonshot_budget.py
.PHONY: check rule lanes stress faults microprice enable direct badfcs damage real rates aborts mac traffic
.SECONDARY:

check: rule lanes stress faults microprice enable direct badfcs damage

rule:
	$(PY) -m pytest -q -s -rx -p no:cacheprovider test_moonshot.py ../test_repo.py

mac:
	sh fetch_mac.sh $(MAC)

# -Wno-*: warnings of the third-party MAC; the design itself is linted by `make ptp-lint`.  --unroll-count: otherwise Verilator 5.032 unrolls
# the mask function of the MAC's lfsr.v into 200 MB of C++ (6 minutes).
# build_fast leaves out the checks inside the RTL (`ifndef SYNTHESIS: they scan the whole book in every cycle), for the long real windows;
# everything the harness compares stays.
$(SIM) build_fast/Vw2w_top: w2w.cpp w2w_top.sv fast_trigger.sv $(RTL) | mac
	mkdir -p $(@D)
	verilator --cc --exe --build -j 8 -O3 --unroll-count 4 --x-assign fast --x-initial fast --assert -CFLAGS "-O3 -march=native -std=c++20" \
	    $(if $(findstring build_fast,$@),+define+SYNTHESIS) -Wno-fatal -Wno-lint -Wno-style -Wno-TIMESCALEMOD --top-module w2w_top --Mdir $(@D) \
	    $(RTL) $(wildcard $(MAC)/*.v) fast_trigger.sv w2w_top.sv $(CURDIR)/w2w.cpp > $(@D)/build.log 2>&1 || (tail -30 $(@D)/build.log; false)

# the folders are rebuilt only when their recipe changes: `make -j traffic` makes them all in parallel, the simulations then run one at a time
traffic: $(OUT)/lanes/replay.json $(OUT)/pairs/replay.json $(OUT)/enable/replay.json $(OUT)/badfcs/replay.json $(SETS:%=%/replay.json) $(OUT)/signal1/replay.json
$(OUT)/lanes/replay.json $(OUT)/pairs/replay.json $(OUT)/enable/replay.json $(OUT)/badfcs/replay.json: gen_cases.py
	$(PY) gen_cases.py $(notdir $(@D)) -o $(@D)
$(OUT)/stress%/replay.json: gen_cases.py
	$(PY) gen_cases.py stress --seed $* -o $(@D)
$(OUT)/hot%/replay.json: gen_cases.py
	$(PY) gen_cases.py hot --seed $* -o $(@D)
$(OUT)/signal%/replay.json: gen_cases.py
	$(PY) gen_cases.py stress --seed $* --sig-edge 8 -o $(@D)

lanes: $(SIM) $(OUT)/lanes/replay.json
	$(SIM) $(OUT)/lanes --samples $(OUT)/lanes0.txt
	$(SIM) $(OUT)/lanes --lane4 --samples $(OUT)/lanes4.txt
	$(BUDGET) --samples $(OUT)/lanes0.txt $(OUT)/lanes4.txt

stress: $(SIM) $(SETS:%=%/replay.json)
	set -e; for s in $(SETS); do $(SIM) $$s; done

faults: $(SIM) $(SETS:%=%/replay.json)
	set -e; for b in 1 2 3 4; do n=0; for s in $(SETS); do if $(SIM) $$s --break $$b | grep -q 'FAIL wrong decisions'; then n=$$((n+1)); fi; done; \
	    echo "fault $$b noticed in $$n of $(words $(SETS)) runs"; [ $$n -gt 0 ]; done

# The count belongs to what the book holds, so it moves with the rules of the order table: 2148 until a replace that cannot be stored also removed the old
# order, 2192 until the table had four places per set.
microprice: $(SIM) $(OUT)/signal1/replay.json
	$(SIM) $(OUT)/signal1 --shadow-wrong 1970

enable: $(SIM) $(OUT)/enable/replay.json
	$(SIM) $(OUT)/enable --enable-at 2 --shadow-wrong 2

direct: $(SIM) $(OUT)/pairs/replay.json
	$(SIM) $(OUT)/pairs
	! $(SIM) $(OUT)/pairs --direct

badfcs: $(SIM) $(OUT)/badfcs/replay.json
	$(SIM) $(OUT)/badfcs --badfcs 1
	$(SIM) $(OUT)/badfcs --badfcs 1 --ignore-fcs | grep "FAIL order frames: 1, expected 0"

damage: $(SIM) $(SETS:%=%/replay.json) $(OUT)/lanes/replay.json $(OUT)/pairs/replay.json
	set -e; n=0; for s in $(SETS) $(OUT)/lanes $(OUT)/pairs; do n=$$((n+1)); $(SIM) $$s --damage $$n; $(SIM) $$s --damage $$((n+100)) --lane4; done
	! $(SIM) $(OUT)/stress1 --damage 1 --ignore-fcs

real: build_fast/Vw2w_top
	$< $(REPLAY) --samples $(REPLAY)/w2w.txt
	$(BUDGET) --samples $(REPLAY)/w2w.txt

$(OUT)/spec_rate: spec_rate.cpp
	mkdir -p $(OUT)
	g++ -O3 -std=c++20 -Wall -Wextra $< -o $@

# 09:30 to 09:50, the watch lists of real_windows.sh
rates: $(OUT)/spec_rate
	@test -n "$(ITCH)" || (echo "usage: make rates ITCH=<Nasdaq daily file, gzip, may be cut off after 09:50>"; exit 2)
	-gzip -dc $(ITCH) | $(OUT)/spec_rate 34200 35400 AAPL,MSFT,NVDA,TSLA,AMZN,META,GOOGL,AVGO
	-gzip -dc $(ITCH) | $(OUT)/spec_rate 34200 35400 INTC,F,SOFI,T,PFE,NVDA,PLTR,AAPL

aborts:
	$(PY) $(ROOT)/scripts/moonshot_traffic.py $(wildcard $(OUT)/real/*/)
