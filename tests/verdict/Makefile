# Which packets of a receive line are believed (mdp_itch_frame with WITNESS = 1, mdp_ab_trust): docs/AUDIT.md.  Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      builds the RTL with the fix of finding 37 (new) and the one before it (before), then plays every short history and random ones
#   make faults     plants faults in both modules, one at a time
# was is 0146eb7, which had findings 43 and 44, idea the same with idea.py.
#   LONG=1          one packet more;  J=<number>: processes at the same time (8);  FIRST=<number> SEEDS=<number>: other random histories
#   build/new2/verdict play 1:2 7:1 9:0    one history in full
# new is the RTL of this tree if its framer can put packets off, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 0146eb7
BASE ?= b1c2464
J    ?= 8
PY   := python3 -B
SRC  := $(if $(shell grep -l w_keep $(ROOT)/rtl/mdp_itch_frame.sv),$(ROOT)/rtl,build/$(REV)/rtl)
NAMES := mdp_itch_unit mdp_itch_frame mdp_ab_trust
export RTL_FILES = $(abspath $(NAMES:%=$(SRC)/%.sv))
TESTS := $(ROOT)/tests
TOP := mdp_ab_trust mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_arb mdp_ouch_rx mdp_order_track mdp_itch_top
export J
# $(1): RTL, $(2): FAR_W, $(3): more options
BUILD = verilator --cc --exe --build -j 4 -O3 -MAKEFLAGS "OPT_FAST=-O2 OPT_GLOBAL=-O2" --assert --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module wrap -GFAR_W=$(2) $(3) \
	-CFLAGS "-O2 -std=c++20 -Wall -Wextra -DFARW=$(2)" --Mdir $(@D)/obj -o ../verdict $(1) $(CURDIR)/wrap.sv $(CURDIR)/verdict.cpp > $(@D)/log 2>&1 || (grep -m5 -A8 -i error $(@D)/log; tail -5 $(@D)/log; false)
.PHONY: check build faults clean
.SECONDARY:

check: build
	$(PY) -m pytest -q -s -rxX -p no:cacheprovider test_verdict.py
build: build/new2/verdict build/new7/verdict build/before2/verdict build/new/putoff build/before/putoff build/new/overtake build/before/overtake build/idea2/verdict build/idea/putoff build/was2/verdict
faults: build
	$(PY) faults.py
build/new%/verdict: $(NAMES:%=$(SRC)/%.sv) wrap.sv verdict.cpp Makefile
	mkdir -p $(@D)
	$(call BUILD,$(abspath $(filter %.sv,$(filter-out wrap.sv,$^))),$*,+define+PUT_OFF)
build/was%/verdict: $(NAMES:%=build/$(REV)/rtl/%.sv) wrap.sv verdict.cpp Makefile
	mkdir -p $(@D)
	$(call BUILD,$(abspath $(filter %.sv,$(filter-out wrap.sv,$^))),$*,+define+PUT_OFF)
build/before%/verdict: $(NAMES:%=build/$(BASE)/rtl/%.sv) wrap.sv verdict.cpp Makefile
	mkdir -p $(@D)
	$(call BUILD,$(abspath $(filter %.sv,$(filter-out wrap.sv,$^))),$*,)
build/$(REV)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):rtl/$*.sv > $@.part && mv $@.part $@
build/$(BASE)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(BASE):rtl/$*.sv > $@.part && mv $@.part $@
clean:
	rm -rf build

# the whole design with a small book, driven by the benches of tests/putoff and tests/overtake: the findings have to show there too
build/new/putoff build/new/overtake: $(TOP:%=$(SRC)/%.sv)
build/before/putoff build/before/overtake: $(TOP:%=build/$(BASE)/rtl/%.sv)
WHOLE = mkdir -p $(1).d && verilator --cc --exe --build -j 4 -O3 -MAKEFLAGS "OPT_FAST=-O2 OPT_GLOBAL=-O2" --assert --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module mdp_itch_top \
	-GAB=1 -GSYM_W=1 -GLVL_W=5 -GORD_AW=7 -GORDQ_AW=3 -CFLAGS "-O2 -std=c++20 -Wno-unused-function" --Mdir $(1).d -o $(abspath $(1)) $(2) $(abspath $(filter %.sv,$^)) $(3) > $(1).log 2>&1 || (tail -8 $(1).log; false)
build/%/putoff: $(TESTS)/putoff/putoff.cpp $(TESTS)/witness/witness.cpp Makefile
	$(call WHOLE,$@,$(TESTS)/witness/witness.vlt,$<)
build/%/overtake: $(TESTS)/overtake/overtake.cpp $(TESTS)/twins/twins.cpp Makefile
	$(call WHOLE,$@,$(TESTS)/twins/twins.vlt,$<)

# the idea of finding 43 (idea.py), on a copy of the RTL that had the finding: commit REV.  The tree has been fixed in another way
build/idea/rtl/%.sv: build/$(REV)/rtl/%.sv idea.py
	@mkdir -p $(@D)
	$(if $(filter mdp_itch_frame,$*),$(PY) idea.py $< $@,cp $< $@)
build/idea2/verdict: $(NAMES:%=build/idea/rtl/%.sv) wrap.sv verdict.cpp Makefile
	mkdir -p $(@D)
	$(call BUILD,$(abspath $(filter %.sv,$(filter-out wrap.sv,$^))),2,+define+PUT_OFF)
build/idea/putoff: $(TOP:%=build/idea/rtl/%.sv)
