# Two receive lines (AB = 1) that have both lost the same packet, with messages of every length: docs/AUDIT.md, finding 38.  Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      builds the design with the second witness (new), the one before it (old) and new with the idea of finding 38 (idea), then plays the histories
#   J=<number>      processes at the same time (8);  FIRST=<number> SEEDS=<number>: other random histories
#   build/new/twins play ...   one history in full, see the head of twins.cpp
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
IDEA := $(patsubst %,build/idea/rtl/%.sv,mdp_ab_trust $(NAMES))
SMALL := -GAB=1 -GSYM_W=1 -GLVL_W=5 -GORD_AW=7 -GORDQ_AW=3
BUILD = verilator --cc --exe --build -j 4 -O3 -MAKEFLAGS "OPT_FAST=-O2 OPT_GLOBAL=-O2" --assert --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module mdp_itch_top $(SMALL)
export J
.PHONY: check build clean
.SECONDARY:

check: build
	$(PY) -m pytest -q -s -rxX -p no:cacheprovider test_twins.py

build: build/new/twins build/old/twins build/idea/twins

build/new/twins: $(NEW)
build/old/twins: $(OLD)
build/idea/twins: $(IDEA)
build/%/twins: twins.cpp twins.vlt Makefile
	mkdir -p $(@D)
	$(BUILD) -CFLAGS "-O2 -std=c++20 -Wall -Wextra $(if $(filter old,$*),-DOLD)" --Mdir $(@D) -o twins $(CURDIR)/twins.vlt $(abspath $(filter %.sv,$^)) $(CURDIR)/twins.cpp > $(@D)/build.log 2>&1 \
	    || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)

build/$(REV)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):rtl/$*.sv > $@.part && mv $@.part $@
build/$(BASE)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(BASE):rtl/$*.sv > $@.part && mv $@.part $@

# the idea: the two lines compare the length and the first 19 bytes (up to the order reference), not all 36.  A copy, rtl/ stays as it is
build/idea/rtl/%.sv: $(SRC)/%.sv
	@mkdir -p $(@D)
	sed "s/_data\[CMP-1:0\]/_data[CMP-1 -: 168]/g" $< > $@
	if [ $* = mdp_ab_arb ]; then test "$$(grep -o "CMP-1 -: 168" $@ | wc -l)" = 4; fi

clean:
	rm -rf build
