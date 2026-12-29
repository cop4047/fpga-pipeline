# Every short history of two receive lines (AB = 1) against "what one line loses the other one brings": docs/AUDIT.md, findings 33 and up.  Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      builds the design with the second witness (new) and the one before it (old), then plays the histories
#   make faults     faults planted in the logic of the second witness, one at a time: do the histories notice them?
#   J=<number>      processes at the same time (8);  LONG=1: larger enumerations;  FIRST=<number> SEEDS=<number>: other random histories
#   build/new/witness play ...   one history in full, see the head of witness.cpp
# new is the RTL of this tree if it has mdp_ab_trust.sv, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
# Generated files go to build/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= b1c2464
BASE ?= 93a0798
J    ?= 8
PY   := python3 -B
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_ab_trust.sv),$(ROOT)/rtl,build/$(REV)/rtl)
NAMES := mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_arb mdp_ouch_rx mdp_order_track mdp_itch_top
NEW  := $(patsubst %,$(SRC)/%.sv,mdp_ab_trust $(NAMES))
OLD  := $(NAMES:%=build/$(BASE)/rtl/%.sv)
SMALL := -GAB=1 -GSYM_W=1 -GLVL_W=5 -GORD_AW=7 -GORDQ_AW=3
BUILD = verilator --cc --exe --build -j 4 -O3 -MAKEFLAGS "OPT_FAST=-O2 OPT_GLOBAL=-O2" --assert --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module mdp_itch_top $(SMALL)
export J
.PHONY: check build faults clean
.SECONDARY:

check: build
	$(PY) -m pytest -q -s -rxX -p no:cacheprovider test_witness.py

build: build/new/witness build/old/witness

build/new/witness: $(NEW)
build/old/witness: $(OLD)
build/%/witness: witness.cpp witness.vlt Makefile
	mkdir -p $(@D)
	$(BUILD) -CFLAGS "-O2 -std=c++20 -Wall -Wextra $(if $(filter old,$*),-DOLD)" --Mdir $(@D) -o witness $(CURDIR)/witness.vlt $(abspath $(filter %.sv,$^)) $(CURDIR)/witness.cpp > $(@D)/build.log 2>&1 \
	    || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)

build/$(REV)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):rtl/$*.sv > $@.part && mv $@.part $@
build/$(BASE)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(BASE):rtl/$*.sv > $@.part && mv $@.part $@

faults: $(NEW)
	RTL_FILES="$(abspath $(NEW))" BUILD='$(BUILD)' $(PY) faults.py

clean:
	rm -rf build
