# From the bytes of a message to the order: decoding, limits per stock, halts, guard and microprice of mdp_itch_book: docs/AUDIT.md, "Checked without a finding".
# Needs Yosys 0.72 with boolector, yices and bitwuzla (OSS CAD Suite, as formal/), python3, git.
#   make check      the proofs, at the size that is built and at the smallest one (promises: head of trig_props.sv).  About 2 hours in all on a busy machine, where it was run part by part
#   make cover      the situations that they are about can come up
#   make faults     faults planted in the book, one at a time: does a promise fail?
#   J=<number>      proofs or faults at the same time (2), I=<number> solvers for each proof (4)
# The RTL is that of this tree if it has the tracker, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 2227c28
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_order_track.sv),$(ROOT),build/$(REV))
FILE := rtl/mdp_itch_book.sv
J    ?= 2
I    ?= 4
.PHONY: check cover faults clean

check cover faults: $(SRC)/$(FILE)
	SRC=$(abspath $(SRC)) python3 -B prove.py $@ -j $(J) -i $(I)

build/$(REV)/%:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):$* > $@.part && mv $@.part $@

clean:
	rm -rf build
