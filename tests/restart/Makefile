# Resets while orders, answers and both receive lines are busy: docs/AUDIT.md, finding 27.  Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      the four builds (one or two clocks, one or two receive lines): a reset in every cycle behind a packet of fills, then random traffic with random resets
#   make faults     faults planted in the resets and in the wiring of the top level, one at a time: does the random traffic notice them?
#   J=<number>      simulations at the same time (8)
# The RTL is that of this tree if it has the way back, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
# Built with +define+SYNTHESIS: the checks inside the RTL are out, so what is seen here is what the hardware would do.  Generated files go to build/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 5846ea0
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_order_track.sv),$(ROOT)/rtl,build/$(REV)/rtl)
PY   := python3 -B
NAMES := mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_trust mdp_ab_arb \
         mdp_ouch_rx mdp_order_track mdp_itch_top
RTL  := $(NAMES:%=$(SRC)/%.sv)
export J ?= 8
# build "xy": x = 1 two clocks, y = 1 two receive lines
.PHONY: check build faults clean

check: build
	$(PY) -m pytest -q -s -rxX -p no:cacheprovider test_restart.py

build: build/00/restart build/01/restart build/10/restart build/11/restart

build/$(REV)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):rtl/$*.sv > $@.part && mv $@.part $@

build/%/restart: restart.cpp restart_top.sv $(RTL) Makefile
	mkdir -p $(@D)
	verilator --cc --exe --build -j 4 -O3 --unroll-count 4 +define+SYNTHESIS --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module restart_top \
	    -GASYNC_CORE=$(shell echo $* | cut -c1) -GAB=$(shell echo $* | cut -c2) -CFLAGS "-O2 -std=c++20 -Wall -Wextra -DTWO=$(shell echo $* | cut -c1) -DAB=$(shell echo $* | cut -c2)" --Mdir $(@D) -o restart \
	    $(abspath $(RTL)) $(CURDIR)/restart_top.sv $(CURDIR)/restart.cpp > $(@D)/build.log 2>&1 || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)

faults: $(RTL)
	RTL_FILES="$(abspath $(RTL))" $(PY) faults.py

clean:
	rm -rf build
