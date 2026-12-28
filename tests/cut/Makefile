# Which order never left?  The counter in mdp_itch_top.sv that names the orders which the kill switch takes out of the TX FIFO, and everything else that the order tracker is told: docs/AUDIT.md.
# Needs Yosys 0.72 with bitwuzla (OSS CAD Suite, as formal/), python3.
#   make check      the promises, for any length of time: one clock, two clocks, two receive lines (promises and what is taken for granted: head of cut_props.sv)
#   make faults     faults planted in the top level, the TX FIFO and the transmitter, one at a time
#   J=<number>      solvers at the same time (4)
#   SRC=<folder>    another tree with rtl/ in it
SRC ?= $(abspath $(CURDIR)/../..)
J   ?= 4
.PHONY: check faults clean

check faults:
	SRC=$(abspath $(SRC)) python3 -B prove.py $@ -j $(J)

clean:
	rm -rf build
