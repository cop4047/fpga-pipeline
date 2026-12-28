# The receiver of the exchange's answers alone (rtl/mdp_ouch_rx.sv as of commit 5846ea0), against a receiver written from docs/ITCH50.md: docs/AUDIT.md, finding 26.  Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      random traffic, every shape of a packet, every short sequence, and the case of the late heartbeat
#   make faults     faults planted in the receiver and its hold FIFO, one at a time: does the comparison notice?
#   J=<number>      simulations at the same time (16)
# The RTL is that of this tree if it has the receiver, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
# Built with +define+SYNTHESIS: the checks inside the RTL are out.  Generated files go to build/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= 5846ea0
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_ouch_rx.sv),$(ROOT)/rtl,build/$(REV)/rtl)
RTL  := $(patsubst %,$(SRC)/%.sv,mdp_fifo mdp_pkt_fifo mdp_ouch_rx)
export J ?= 16
.PHONY: check build faults clean

check: build
	python3 -B -m pytest -q -s -rxX -p no:cacheprovider test_receiver.py

build: build/receiver

build/$(REV)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):rtl/$*.sv > $@.part && mv $@.part $@

build/receiver: receiver.cpp $(RTL) Makefile
	mkdir -p build/obj
	verilator --cc --exe --build -j 4 -O3 +define+SYNTHESIS --x-initial unique -Wno-fatal -Wno-lint -Wno-style --top-module mdp_ouch_rx -CFLAGS "-O2 -std=c++20 -Wall -Wextra" \
	    --Mdir build/obj -o ../receiver $(abspath $(RTL)) $(CURDIR)/receiver.cpp > build/build.txt 2>&1 || (grep -m5 -A8 -i error build/build.txt; false)

faults: $(RTL)
	RTL_FILES="$(abspath $(RTL))" python3 -B faults.py

clean:
	rm -rf build
