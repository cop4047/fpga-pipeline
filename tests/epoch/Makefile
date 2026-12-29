# The exposure gate with its epochs, and what may look at the memory of a crossing (commit 2227c28): docs/AUDIT.md, "Checked without a finding".
# Needs Yosys 0.72 with yices (OSS CAD Suite, as formal/), python3, git.
#   make check      the proof of the gate, at the size that is built and at a small one, and the situations that have to come up (promises: head of gate_props.sv)
#   make before     the same proof for 5846ea0, the RTL before the commit: the same promises, so the same decisions
#   make cross      every path between two clocks of the top level, in Yosys' netlist (rules: head of crossings.py), and the same for 5846ea0, where one flop has to be found
#   make open       finding 28: the read port of the order table is enabled while the word in front of it may move (Icarus 12, pytest)
#   make faults     faults planted in the gate and in the crossings, one at a time: are they noticed?
#                   (three parts that do not depend on each other: faults-gate, faults-cross, faults-port, or make -j3 faults)
#   J=<number>      solvers or netlists at the same time (4)
# The RTL is that of this tree if it has the tracker, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 2227c28
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_order_track.sv),$(ROOT),build/$(REV))
OLD  := build/5846ea0
NAMES := mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_trust mdp_ab_arb \
         mdp_ouch_rx mdp_order_track mdp_itch_top
FILES := $(NAMES:%=rtl/%.sv)
OLDF  := $(filter-out rtl/mdp_ab_trust.sv,$(FILES))              # that one is newer than OLD
J    ?= 4
.PHONY: check before cross open faults faults-gate faults-cross faults-port clean

check: $(FILES:%=$(SRC)/%)
	SRC=$(abspath $(SRC)) python3 -B prove.py check -j $(J)

before: $(OLDF:%=$(OLD)/%)
	SRC=$(abspath $(OLD)) OPT=-DBEFORE python3 -B prove.py check -j $(J)

cross: $(FILES:%=$(SRC)/%) $(OLDF:%=$(OLD)/%)
	SRC=$(abspath $(SRC)) OLD=$(abspath $(OLD)) python3 -B crossings.py check

open: $(FILES:%=$(SRC)/%)
	@mkdir -p build
	iverilog -g2012 -DSYNTHESIS -DXMSG_AW=$(shell sed -n 's/.*parameter int XMSG_AW *= *\([0-9]*\).*/\1/p' $(SRC)/rtl/mdp_itch_top.sv) -o build/open.vvp -s open_tb open_tb.sv $(SRC)/rtl/mdp_itch_book.sv $(SRC)/rtl/mdp_async_fifo.sv $(SRC)/rtl/mdp_sync2.sv
	python3 -B -m pytest -q -s -rxX -p no:cacheprovider test_open.py

faults: faults-gate faults-cross faults-port

faults-gate: $(FILES:%=$(SRC)/%)
	SRC=$(abspath $(SRC)) python3 -B prove.py faults -j $(J)

faults-cross: $(FILES:%=$(SRC)/%)
	SRC=$(abspath $(SRC)) J=$(J) python3 -B crossings.py faults

faults-port: $(FILES:%=$(SRC)/%)
	@mkdir -p build/leak
	sed 's/= dx_first ? r_ref2\[ORD_AW-1:0\] : in_idx;/= in_idx;/' $(SRC)/rtl/mdp_itch_book.sv > build/leak/mdp_itch_book.sv
	! cmp -s $(SRC)/rtl/mdp_itch_book.sv build/leak/mdp_itch_book.sv
	iverilog -g2012 -DSYNTHESIS -DXMSG_AW=5 -o build/leak/open.vvp -s open_tb open_tb.sv build/leak/mdp_itch_book.sv $(SRC)/rtl/mdp_async_fifo.sv $(SRC)/rtl/mdp_sync2.sv
	vvp build/leak/open.vvp | grep 'RESULT.*leaks=[1-9]'                             # without the mux in front of the table the address does move

build/%:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(firstword $(subst /, ,$*)):$(patsubst $(firstword $(subst /, ,$*))/%,%,$*) > $@.part && mv $@.part $@

clean:
	rm -rf build
