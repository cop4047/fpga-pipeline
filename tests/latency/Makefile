# The latency that the hardware reports: docs/AUDIT.md, findings 31 and 32.  Simulation only: Verilator 5, g++, python3 with pytest.
#   make check      random traffic in four builds, then a clock that is stepped and a MAC that stands still
#   make faults     faults planted in the way of the stamps and in the statistics, one at a time: does the random traffic notice them?
#   J=<number>      processes at the same time (8);  SEEDS=<number>  random runs per build (12), FIRST=<number>: the first seed, ORDERS=<number>: per run (20000)
#   SRC=<folder>    another tree with rtl/ in it
# Generated files go to build/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
SRC  ?= $(ROOT)
RTL  := $(addprefix $(abspath $(SRC))/rtl/,mdp_fifo.sv mdp_pkt_fifo.sv mdp_sync2.sv mdp_async_fifo.sv mdp_rst_sync.sv mdp_ptp_rtc.sv mdp_lat_stats.sv mdp_lat_hist.sv mdp_itch_unit.sv \
          mdp_itch_frame.sv mdp_itch_book.sv mdp_ouch_tx.sv mdp_tx_fifo.sv mdp_rx_cdc.sv mdp_ab_arb.sv mdp_ouch_rx.sv mdp_order_track.sv mdp_itch_top.sv)
J    ?= 8
# name: ASYNC_CORE AB
one   := 0 0
two   := 1 0
lines := 0 1
both  := 1 1
export J SEEDS FIRST ORDERS
.PHONY: check build faults clean

check: build
	python3 -B -m pytest -q -s -rxX -p no:cacheprovider test_latency.py

build: build/one/latency build/two/latency build/lines/latency build/both/latency

faults:
	RTL_FILES="$(RTL)" python3 -B faults.py

build/%/latency: latency.cpp $(RTL) Makefile
	mkdir -p $(@D)
	verilator --cc --exe --build -j 8 -O3 --output-split 6000 --x-initial unique --assert -Wno-fatal -Wno-lint -Wno-style --top-module mdp_itch_top -GASYNC_CORE=$(word 1,$($*)) -GAB=$(word 2,$($*)) \
	    -CFLAGS '-O1 -std=c++20 -Wall -Wextra -DP_ASYNC=$(word 1,$($*)) -DP_AB=$(word 2,$($*))' --Mdir $(@D) -o latency $(RTL) $(CURDIR)/latency.cpp > $(@D)/build.log 2>&1 \
	    || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)

clean:
	rm -rf build
