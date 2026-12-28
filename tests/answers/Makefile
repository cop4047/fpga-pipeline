# Position, open shares and the exposure that goes down again, against an exchange written from Nasdaq's documents: docs/AUDIT.md, findings 22 to 25.  Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      random orders, answers, losses, clears, kills with one and two clocks, then the directed cases.  Open bugs are strict xfails: green while they are there, red once they are fixed
#   make faults     faults planted in the way back, one at a time: does the random traffic notice them?
#   J=<number>      simulations at the same time (4)
# The RTL is that of this tree if it has the way back, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
# Built with +define+SYNTHESIS: the checks inside the RTL are out, so what is seen here is what the hardware would do.
# Generated files go to build/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 03d55cf
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_order_track.sv),$(ROOT)/rtl,build/$(REV)/rtl)
PY   := python3 -B
NAMES := mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_arb \
         mdp_ouch_rx mdp_order_track mdp_itch_top
RTL  := $(NAMES:%=$(SRC)/%.sv)
one  := 0
two  := 1
.PHONY: check build faults clean

check: build
	$(PY) -m pytest -q -s -rxX -p no:cacheprovider test_answers.py

build: build/one/answers build/two/answers

build/$(REV)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):rtl/$*.sv > $@.part && mv $@.part $@

build/%/answers: answers.cpp answers_top.sv $(RTL) Makefile
	mkdir -p $(@D)
	verilator --cc --exe --build -j 4 -O3 --unroll-count 4 +define+SYNTHESIS --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module answers_top -GASYNC_CORE=$($*) \
	    -CFLAGS "-O2 -std=c++20 -Wall -Wextra -DTWO=$($*)" --Mdir $(@D) -o answers \
	    $(abspath $(RTL)) $(CURDIR)/answers_top.sv $(CURDIR)/answers.cpp > $(@D)/build.log 2>&1 || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)

faults: $(RTL)
	RTL_DIR=$(abspath $(SRC)) RTL_FILES="$(RTL)" $(PY) faults.py

clean:
	rm -rf build
