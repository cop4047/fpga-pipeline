# Which packets of a receive line are believed (mdp_itch_frame with WITNESS = 1, mdp_ab_trust): docs/AUDIT.md.  Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      builds the RTL with the fix of finding 37 (new) and the one before it (before), then plays every short history and random ones
#   make faults     plants faults in both modules, one at a time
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
export J
# $(1): RTL, $(2): FAR_W, $(3): more options
BUILD = verilator --cc --exe --build -j 4 -O3 -MAKEFLAGS "OPT_FAST=-O2 OPT_GLOBAL=-O2" --assert --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module wrap -GFAR_W=$(2) $(3) \
	-CFLAGS "-O2 -std=c++20 -Wall -Wextra -DFARW=$(2)" --Mdir $(@D)/obj -o ../verdict $(1) $(CURDIR)/wrap.sv $(CURDIR)/verdict.cpp > $(@D)/log 2>&1 || (grep -m5 -A8 -i error $(@D)/log; tail -5 $(@D)/log; false)
.PHONY: check build faults clean
.SECONDARY:

check: build
	$(PY) -m pytest -q -s -rxX -p no:cacheprovider test_verdict.py
build: build/new2/verdict build/new7/verdict build/before2/verdict
faults: build
	$(PY) faults.py
build/new%/verdict: $(NAMES:%=$(SRC)/%.sv) wrap.sv verdict.cpp Makefile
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
