# Packets that a receive line puts off, because the next one stands 128 messages or more behind them: docs/AUDIT.md, findings 40 to 42.  Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      builds the design with the fix of finding 37 (new), the one before it (before) 0146eb7, which had findings 40 to 42 (was), and that one with the idea of findings 40 and 42 (idea, see idea.py), then plays the same histories
#   LONG=1          6 packets instead of 5;  J=<number>: processes at the same time (8);  FIRST=<number> SEEDS=<number>: other random histories
#   build/new/putoff play ...   one history in full, see the head of putoff.cpp
# new is the RTL of this tree if its framer can put packets off, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
# Generated files go to build/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 0146eb7
BASE ?= b1c2464
J    ?= 8
PY   := python3 -B
SRC  := $(if $(shell grep -l w_keep $(ROOT)/rtl/mdp_itch_frame.sv),$(ROOT)/rtl,build/$(REV)/rtl)
NAMES := mdp_ab_trust mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_arb mdp_ouch_rx mdp_order_track mdp_itch_top
NEW    := $(NAMES:%=$(SRC)/%.sv)
BEFORE := $(NAMES:%=build/$(BASE)/rtl/%.sv)
WAS    := $(NAMES:%=build/$(REV)/rtl/%.sv)
IDEA   := $(filter-out %/mdp_itch_frame.sv,$(WAS)) build/idea/rtl/mdp_itch_frame.sv
TESTS  := $(ROOT)/tests
SMALL := -GAB=1 -GSYM_W=1 -GLVL_W=5 -GORD_AW=7 -GORDQ_AW=3
BUILD = verilator --cc --exe --build -j 4 -O3 -MAKEFLAGS "OPT_FAST=-O2 OPT_GLOBAL=-O2" --assert --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module mdp_itch_top $(SMALL)
export J
.PHONY: check build clean
.SECONDARY:

check: build
	$(PY) -m pytest -q -s -rxX -p no:cacheprovider test_putoff.py

build: build/new/putoff build/before/putoff build/was/putoff build/idea/putoff build/new/twins build/before/twins build/was/twins

build/new/putoff build/new/twins: $(NEW)
build/before/putoff build/before/twins: $(BEFORE)
build/was/putoff build/was/twins: $(WAS)
build/idea/putoff: $(IDEA)
build/%/putoff: putoff.cpp Makefile $(TESTS)/witness/witness.cpp $(TESTS)/witness/witness.vlt
	mkdir -p $(@D)/putoff.d
	$(BUILD) -CFLAGS "-O2 -std=c++20 -Wall -Wextra -Wno-unused-function" --Mdir $(@D)/putoff.d -o ../putoff $(TESTS)/witness/witness.vlt $(abspath $(filter %.sv,$^)) $(CURDIR)/putoff.cpp > $(@D)/putoff.log 2>&1 \
	    || (grep -m5 -A8 -i error $(@D)/putoff.log; tail -5 $(@D)/putoff.log; false)
build/%/twins: Makefile $(TESTS)/twins/twins.cpp $(TESTS)/twins/twins.vlt
	mkdir -p $(@D)/twins.d
	$(BUILD) -CFLAGS "-O2 -std=c++20 -Wall -Wextra" --Mdir $(@D)/twins.d -o ../twins $(TESTS)/twins/twins.vlt $(abspath $(filter %.sv,$^)) $(TESTS)/twins/twins.cpp > $(@D)/twins.log 2>&1 \
	    || (grep -m5 -A8 -i error $(@D)/twins.log; tail -5 $(@D)/twins.log; false)

build/$(REV)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):rtl/$*.sv > $@.part && mv $@.part $@
build/$(BASE)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(BASE):rtl/$*.sv > $@.part && mv $@.part $@

build/idea/rtl/mdp_itch_frame.sv: build/$(REV)/rtl/mdp_itch_frame.sv idea.py
	@mkdir -p $(@D)
	$(PY) idea.py $< $@

clean:
	rm -rf build
