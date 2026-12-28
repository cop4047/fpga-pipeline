# The exposure gate with its epochs, and what may look at the memory of a crossing (commit 2227c28): docs/AUDIT.md, "Checked without a finding".
# Needs Yosys 0.72 with bitwuzla and yices (OSS CAD Suite, as formal/), python3, git.
#   make check      the proof of the gate, at the size that is built and at a small one, and the situations that have to come up (promises: head of gate_props.sv)
#   make cross      every path between two clocks of the top level, in Yosys' netlist (rules: head of crossings.py), and the same for 5846ea0, where one flop has to be found
#   make faults     faults planted in the gate and in the crossings, one at a time: are they noticed?
#   J=<number>      solvers at the same time (4)
# The RTL is that of this tree if it has the tracker, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 2227c28
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_order_track.sv),$(ROOT),build/$(REV))
OLD  := build/5846ea0
NAMES := mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_arb \
         mdp_ouch_rx mdp_order_track mdp_itch_top
FILES := $(NAMES:%=rtl/%.sv)
J    ?= 4
.PHONY: check cross faults clean

check: $(FILES:%=$(SRC)/%)
	SRC=$(abspath $(SRC)) python3 -B prove.py check -j $(J)

cross: $(FILES:%=$(SRC)/%) $(FILES:%=$(OLD)/%)
	SRC=$(abspath $(SRC)) OLD=$(abspath $(OLD)) python3 -B crossings.py check

faults: $(FILES:%=$(SRC)/%)
	SRC=$(abspath $(SRC)) python3 -B prove.py faults -j $(J)
	SRC=$(abspath $(SRC)) python3 -B crossings.py faults

build/%:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(firstword $(subst /, ,$*)):$(patsubst $(firstword $(subst /, ,$*))/%,%,$*) > $@.part && mv $@.part $@

clean:
	rm -rf build
