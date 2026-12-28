# The order tracker that looks and writes in separate cycles, and the register at the end of the order queue (commits 0d8b971, 1c429d6 and 5846ea0): docs/AUDIT.md, "Checked without a finding".
# Needs Yosys 0.72 with bitwuzla and yices (OSS CAD Suite, as formal/), python3, git.
#   make check      the proofs, at the size that is built and at small ones, and the situations that have to come up (docs of the promises: heads of track_props.sv and tx_props.sv)
#   make early      what the proof takes for granted about early answers: without it, the counterexample at the ports
#   make faults     faults planted in the tracker, the transmitter and the queue, one at a time: do the proofs notice?
#   J=<number>      solvers at the same time (4)
# The RTL is that of this tree if it has the tracker, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 5846ea0
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_order_track.sv),$(ROOT),build/$(REV))
FILES := rtl/mdp_order_track.sv rtl/mdp_ouch_tx.sv rtl/mdp_async_fifo.sv formal/async_fifo.sv formal/gstep.v
J    ?= 4
.PHONY: check early faults clean

check early faults: $(FILES:%=$(SRC)/%)
	SRC=$(abspath $(SRC)) python3 -B prove.py $@ -j $(J)

build/$(REV)/%:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):$* > $@.part && mv $@.part $@

clean:
	rm -rf build
