# The way of an order out of the design, and a reset while one is on its way: docs/AUDIT.md, finding 20.  The live risk controls: finding 21.  Simulation only: Verilator 5, g++, python3 with pytest, git; once the network (../moonshot/fetch_mac.sh).
#   make check      random orders, MAC, kill switch, halts and guard with one and two clocks; a reset at every beat of an order.  Open bugs are strict xfails: green while they are there, red once they are fixed
#                   the limit on the exposure with clears in the middle of traffic, and the kill switch, at core clocks from 3 to 10 ns
#   make faults     31 faults planted in that path and in the limit on the exposure, one at a time: does the random traffic notice them?
#   J=<number>      simulations at the same time (4)
# The RTL is that of this tree if it has the TX FIFO, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
# Generated files go to build/ and out/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= de150da
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_tx_fifo.sv),$(ROOT)/rtl,build/$(REV)/rtl)
MAC  := $(abspath ../moonshot/third_party/verilog-ethernet)
PY   := python3 -B
NAMES := mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_trust mdp_ab_arb $(if $(wildcard $(ROOT)/rtl/mdp_ouch_rx.sv),mdp_ouch_rx mdp_order_track) mdp_itch_top
RTL  := $(NAMES:%=$(SRC)/%.sv)
one  := 0
two  := 1
.PHONY: check build faults clean

check: build
	$(PY) -m pytest -q -s -rxX -p no:cacheprovider test_send.py test_risk.py

build: build/one/send build/two/send

build/$(REV)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):rtl/$*.sv > $@.part && mv $@.part $@

$(MAC)/axis_baser_tx_64.v:
	sh ../moonshot/fetch_mac.sh $(MAC)

build/%/send: send.cpp send_top.sv $(RTL) $(MAC)/axis_baser_tx_64.v Makefile
	mkdir -p $(@D)
	verilator --cc --exe --build -j 4 -O3 --unroll-count 4 --assert --x-initial unique -Wno-fatal -Wno-lint -Wno-style -Wno-TIMESCALEMOD --top-module send_top -GASYNC_CORE=$($*) \
	    -CFLAGS "-O2 -std=c++20 -Wall -Wextra -DTWO=$($*)" --Mdir $(@D) -o send \
	    $(abspath $(RTL)) $(MAC)/axis_baser_tx_64.v $(MAC)/lfsr.v $(CURDIR)/send_top.sv $(CURDIR)/send.cpp > $(@D)/build.log 2>&1 || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)

faults: $(RTL) $(MAC)/axis_baser_tx_64.v
	RTL_DIR=$(abspath $(SRC)) RTL_FILES="$(RTL)" MAC=$(MAC) $(PY) faults.py

clean:
	rm -rf build out
