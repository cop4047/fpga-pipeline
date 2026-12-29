# Random traffic through the RTL, the C++ port and the Python model at the same time: docs/AUDIT.md, backlog A3.
# Simulation only: Verilator 5, g++, python3 with pytest.  Times: Ryzen 9 8945HX under WSL2 with 16 of its 32 threads (J, half of what there is unless given).
#   make check      random and burst, 3 minutes with the builds
#   make random     8.3 million messages through five builds of the design, 1 minute.  Fails on any difference, and if a situation that can happen has not come up.
#                   SEED=<number>: other traffic.  MESSAGES=<number>: per process; fewer than this may miss the rarest situations
#   make burst      how long a burst of orders the queue holds, against docs/ITCH50.md (docs/AUDIT.md, finding 10: strict xfail), 8 s
#   make faults     505 faults planted in the RTL, the port and the model, one at a time: does the traffic notice them?  1 hour
# Generated files go to build/ and out/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
RTL  := $(addprefix $(ROOT)/rtl/,mdp_fifo.sv mdp_pkt_fifo.sv mdp_sync2.sv mdp_async_fifo.sv mdp_rst_sync.sv mdp_ptp_rtc.sv mdp_lat_stats.sv mdp_lat_hist.sv mdp_itch_unit.sv \
          mdp_itch_frame.sv mdp_itch_book.sv mdp_ouch_tx.sv mdp_tx_fifo.sv mdp_rx_cdc.sv mdp_ab_trust.sv mdp_ab_arb.sv mdp_ouch_rx.sv mdp_order_track.sv mdp_itch_top.sv)
PORT := $(ROOT)/baseline/cpu_itch50.cpp
J    ?= $(shell expr \( $$(nproc) + 1 \) / 2)
SEED ?= 1
MESSAGES ?= 600000

# name: SYM_W ORD_AW TICK ORDQ_AW ASYNC_CORE, then "assert" to compile the assertions inside the RTL in
fast   := 3 12 100 7 0
checked:= 3 12 100 7 0 assert
two    := 3 12 100 7 1 assert
small  := 1 8 1 3 0 assert
middle := 2 10 50 5 0 assert
BUILDS := $(addprefix build/,$(addsuffix /storm,fast checked two small middle))
.PHONY: check random burst faults

check: random burst

random: $(BUILDS)
	python3 -B storm.py --seed $(SEED) --messages $(MESSAGES) -j $(J)

burst: build/fast/storm build/two/storm
	python3 -B -m pytest -q -rxX -p no:cacheprovider test_burst.py

faults: $(BUILDS)
	python3 -B faults.py rtl -j $(J)
	python3 -B faults.py port -j $(J)
	python3 -B faults.py model -j $(J)

build/%/storm: storm.cpp $(PORT) $(RTL) Makefile
	mkdir -p $(@D)
	sed -e 's/^constexpr int SYM_W = [0-9]*/constexpr int SYM_W = $(word 1,$($*))/' -e "s/^constexpr int N_SET = [0-9]*/constexpr int N_SET = $$((1 << $(word 2,$($*))))/" \
	    -e "s/^constexpr uint64_t KEY = (1ull << [0-9]*)/constexpr uint64_t KEY = (1ull << $$(($(word 2,$($*)) + 12)))/" \
	    -e 's/^constexpr uint32_t TICK = [0-9]*/constexpr uint32_t TICK = $(word 3,$($*))/' $(PORT) > $(@D)/port.cpp
	verilator --cc --exe --build -j 8 -O3 --x-initial unique $(if $(word 6,$($*)),--assert,+define+SYNTHESIS) --top-module mdp_itch_top \
	    -GSYM_W=$(word 1,$($*)) -GORD_AW=$(word 2,$($*)) -GTICK=$(word 3,$($*)) -GORDQ_AW=$(word 4,$($*)) -GASYNC_CORE=$(word 5,$($*)) \
	    -CFLAGS '-O1 -std=c++20 -Wall -Wextra -DPORT=\"port.cpp\" -DP_SYM_W=$(word 1,$($*)) -DP_ORD_AW=$(word 2,$($*)) -DP_TICK=$(word 3,$($*)) -DP_ORDQ_AW=$(word 4,$($*)) -DP_ASYNC=$(word 5,$($*))' \
	    --Mdir $(@D) -o storm $(RTL) $(CURDIR)/storm.cpp > $(@D)/build.log 2>&1 || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)
