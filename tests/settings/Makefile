# Settings that change while the design is idle, without a reset: docs/AUDIT.md, finding 30.  Simulation only: Verilator 5, g++, python3 with pytest.
#   make check      random traffic with changes in between, in three builds; how long a change takes; another stock in the same place of the watch list
#   make faults     faults planted in the way of the settings, one at a time: does the random traffic notice them?
#   J=<number>      processes at the same time (8)
#   SEEDS=<number>  random runs per build (12), FIRST=<number>: the first seed, MESSAGES=<number>: per run (150000)
#   SRC=<folder>    another tree with rtl/ in it
# Generated files go to build/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
SRC  ?= $(ROOT)
RTL  := $(addprefix $(abspath $(SRC))/rtl/,mdp_fifo.sv mdp_pkt_fifo.sv mdp_sync2.sv mdp_async_fifo.sv mdp_rst_sync.sv mdp_ptp_rtc.sv mdp_lat_stats.sv mdp_lat_hist.sv mdp_itch_unit.sv \
          mdp_itch_frame.sv mdp_itch_book.sv mdp_ouch_tx.sv mdp_tx_fifo.sv mdp_rx_cdc.sv mdp_ab_trust.sv mdp_ab_arb.sv mdp_ouch_rx.sv mdp_order_track.sv mdp_itch_top.sv)
PORT := $(ROOT)/baseline/cpu_itch50.cpp
J    ?= 8
# name: SYM_W ORD_AW TICK ORDQ_AW ASYNC_CORE
one   := 3 12 100 7 0
two   := 3 12 100 7 1
small := 1 8 1 3 0
export J SEEDS FIRST MESSAGES
.PHONY: check build faults clean

check: build
	python3 -B -m pytest -q -s -rxX -p no:cacheprovider test_settings.py

build: build/one/settings build/two/settings build/small/settings

faults:
	RTL_FILES="$(RTL)" PORT=$(PORT) python3 -B faults.py

# the port only lends its constants and its list of settings to storm.cpp, so they have to fit the size of the design
build/%/settings: settings.cpp ../random/storm.cpp $(PORT) $(RTL) Makefile
	mkdir -p $(@D)
	sed -e 's/^constexpr int SYM_W = [0-9]*/constexpr int SYM_W = $(word 1,$($*))/' -e "s/^constexpr int N_SET = [0-9]*/constexpr int N_SET = $$((1 << $(word 2,$($*))))/" \
	    -e "s/^constexpr uint64_t KEY = (1ull << [0-9]*)/constexpr uint64_t KEY = (1ull << $$(($(word 2,$($*)) + 12)))/" \
	    -e 's/^constexpr uint32_t TICK = [0-9]*/constexpr uint32_t TICK = $(word 3,$($*))/' $(PORT) > $(@D)/port.cpp
	verilator --cc --exe --build -j 4 -O3 --x-initial unique --assert -Wno-fatal -Wno-lint -Wno-style --top-module mdp_itch_top \
	    -GSYM_W=$(word 1,$($*)) -GORD_AW=$(word 2,$($*)) -GTICK=$(word 3,$($*)) -GORDQ_AW=$(word 4,$($*)) -GASYNC_CORE=$(word 5,$($*)) \
	    -CFLAGS '-O1 -std=c++20 -DPORT=\"port.cpp\" -DP_SYM_W=$(word 1,$($*)) -DP_ORD_AW=$(word 2,$($*)) -DP_TICK=$(word 3,$($*)) -DP_ORDQ_AW=$(word 4,$($*)) -DP_ASYNC=$(word 5,$($*))' \
	    --Mdir $(@D) -o settings $(RTL) $(CURDIR)/settings.cpp > $(@D)/build.log 2>&1 || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)

clean:
	rm -rf build
