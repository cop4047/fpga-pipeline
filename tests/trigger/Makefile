# From the bytes of a message to the order: decoding, limits per stock, halts, guard and microprice of mdp_itch_book: docs/AUDIT.md, "Checked without a finding".
# Needs Yosys 0.72 with yices (OSS CAD Suite, as formal/), python3, git.
#   make check      the proofs, at the size that is built and at the smallest one (promises: head of trig_props.sv)
#   J=<number>      solvers at the same time (4)
# The RTL is that of this tree if it has the tracker, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 2227c28
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_order_track.sv),$(ROOT),build/$(REV))
FILE := rtl/mdp_itch_book.sv
J    ?= 4
.PHONY: check clean

check: $(SRC)/$(FILE)
	SRC=$(abspath $(SRC)) python3 -B prove.py -j $(J)

build/$(REV)/%:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):$* > $@.part && mv $@.part $@

clean:
	rm -rf build
