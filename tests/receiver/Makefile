# The receiver of the exchange's answers alone (rtl/mdp_ouch_rx.sv), against a receiver written from docs/ITCH50.md: docs/AUDIT.md, finding 26, fixed since (docs/FIXES.md, 10), and finding 29, open.  Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      random traffic, every shape of a packet, every short sequence against the rule and against the truth, and the cases of the late heartbeat
#   make faults     faults planted in the receiver and its hold FIFO, one at a time: does the comparison notice?
#   J=<number>      simulations at the same time (16)
# The RTL is that of this tree; the parameter FITS came with the fix, so older commits do not build here.
# Built with +define+SYNTHESIS: the checks inside the RTL are out.  Generated files go to build/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
SRC  := $(ROOT)/rtl
RTL  := $(patsubst %,$(SRC)/%.sv,mdp_fifo mdp_pkt_fifo mdp_ouch_rx)
export J ?= 16
.PHONY: check build faults clean

check: build
	python3 -B -m pytest -q -s -rxX -p no:cacheprovider test_receiver.py

build: build/receiver build/receiver2 build/receiver26

# receiver2: two used packets are enough (FITS = 2 instead of 16), so that short sequences reach the rule from both sides
fits_receiver  := 16
fits_receiver2 := 2
build/receiver build/receiver2: receiver.cpp $(RTL) Makefile
	mkdir -p $@.obj
	verilator --cc --exe --build -j 4 -O3 +define+SYNTHESIS --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module mdp_ouch_rx -GFITS=$(fits_$(@F)) -CFLAGS "-O2 -std=c++20 -Wall -Wextra -DN_FITS=$(fits_$(@F))" \
	    --Mdir $@.obj -o ../$(@F) $(abspath $(RTL)) $(CURDIR)/receiver.cpp > $@.txt 2>&1 || (grep -m5 -A8 -i error $@.txt; false)

# receiver26: finding 26 planted again (one used packet is enough), to show that the comparison with the truth sees it
build/receiver26: receiver.cpp $(RTL) Makefile
	mkdir -p $@.obj
	sed "s/(some_q \&\& fits_q == '1)/some_q/" $(SRC)/mdp_ouch_rx.sv > $@.obj/mdp_ouch_rx.sv; ! cmp -s $(SRC)/mdp_ouch_rx.sv $@.obj/mdp_ouch_rx.sv
	verilator --cc --exe --build -j 4 -O3 +define+SYNTHESIS --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module mdp_ouch_rx -CFLAGS "-O2 -std=c++20 -Wall -Wextra -DN_FITS=16" \
	    --Mdir $@.obj -o ../$(@F) $(filter-out %/mdp_ouch_rx.sv,$(abspath $(RTL))) $(CURDIR)/$@.obj/mdp_ouch_rx.sv $(CURDIR)/receiver.cpp > $@.txt 2>&1 || (grep -m5 -A8 -i error $@.txt; false)

faults: $(RTL)
	RTL_FILES="$(abspath $(RTL))" python3 -B faults.py

clean:
	rm -rf build
