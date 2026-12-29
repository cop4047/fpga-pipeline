# Which order never left?  The counter in mdp_itch_top.sv that names the orders which the kill switch takes out of the TX FIFO, and everything else that the order tracker is told: docs/AUDIT.md.
# Needs Yosys 0.72 with bitwuzla (OSS CAD Suite, as formal/), Verilator 5, python3. If both are in PATH, the folder of the OSS CAD Suite has to come last: its own Verilator does not build this.
#   make check      the promises, for any length of time: one clock, two clocks, two receive lines (promises and what is taken for granted: head of cut_props.sv)
#   make sim        the same checker in simulation, with random modules in place of those that are cut out
#   make faults     faults planted in the top level, the TX FIFO and the transmitter, one at a time, in that simulation
#   J=<number>      solvers at the same time (4)
#   SRC=<folder>    another tree with rtl/ in it
SRC ?= $(abspath $(CURDIR)/../..)
J   ?= 4
.PHONY: check sim faults clean

check sim faults:
	SRC=$(abspath $(SRC)) python3 -B prove.py $@ -j $(J)

clean:
	rm -rf build
