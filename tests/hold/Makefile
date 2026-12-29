# The hold FIFO before and after commit 34f03d9 ("a read chooses between two registers and no longer addresses the memory"): docs/AUDIT.md, "Checked without a finding".
# Needs Yosys 0.72 with yices (OSS CAD Suite, as formal/), python3, git.  check takes 2 1/2 minutes on a busy machine, the others less; they do not depend on each other (make -j3 check faults paths).
#   make check      no port differs in any cycle, at the sizes that are built and at the smallest one (promises: head of miter.sv)
#   make faults     faults planted in the new FIFO, one at a time: does a port differ?
#   make both       packets that are good and damaged at once, which no writer sends
#   make paths      what the read enable reaches in Yosys' netlist, alone and in the whole design (promises: head of paths.py)
#   J=<number>      solvers at the same time (4)
# The new RTL is that of this tree if it has the change, else that of commit REV; the old one always comes from commit OLDREV.  (A git worktree made on Windows has to be cloned for that in WSL.)
ROOT   := $(abspath $(CURDIR)/../..)
REV    ?= 34f03d9
OLDREV := 88ab015
NEW    := $(if $(shell grep -l rp_p2 $(ROOT)/rtl/mdp_pkt_fifo.sv),$(ROOT),build/$(REV))
OLD    := build/$(OLDREV)
NAMES  := mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_trust mdp_ab_arb \
          mdp_ouch_rx mdp_order_track mdp_itch_top
FILES  := $(NAMES:%=rtl/%.sv)                           # mdp_ab_trust is newer than OLDREV
FIFO   := rtl/mdp_pkt_fifo.sv
J      ?= 4
.PHONY: check faults both paths clean

check faults both: $(NEW)/$(FIFO) $(OLD)/$(FIFO)
	NEW=$(abspath $(NEW)/$(FIFO)) OLD=$(abspath $(OLD)/$(FIFO)) python3 -B prove.py $@ -j $(J)

paths: $(FILES:%=$(NEW)/%) $(patsubst %,$(OLD)/%,$(filter-out rtl/mdp_ab_trust.sv,$(FILES)))
	NEW=$(abspath $(NEW)) OLD=$(abspath $(OLD)) NAMES="$(NAMES)" python3 -B paths.py

build/%:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(firstword $(subst /, ,$*)):$(patsubst $(firstword $(subst /, ,$*))/%,%,$*) > $@.part && mv $@.part $@

clean:
	rm -rf build
