# Two receive lines (AB = 1) against "what one line loses the other one brings": docs/AUDIT.md, findings 16 to 19.
# Simulation only: Verilator 5, g++, python3 with pytest, git.
#   make check      builds the design three times, then the cases and the random traffic.  Open bugs are strict xfails: green while they are there, red once they are fixed
#   make faults     twelve faults planted in the path of the two lines: does the comparison notice them?
#   make pauses     how often the feed is silent for longer than cfg_ab_hold, in the same windows
#   make span       how long an outage has to be to miss 128 messages, in the Nasdaq windows of tests/moonshot/real_windows.sh.  FOLDERS="<window> ...": other ones
# The RTL is that of this tree if it has the second line, else that of commit REV from the history (a git worktree made on Windows has to be cloned for that in WSL).
# Generated files go to build/ and out/ (ignored by git).
ROOT := $(abspath $(CURDIR)/../..)
REV  ?= de150da
SRC  := $(if $(wildcard $(ROOT)/rtl/mdp_ab_arb.sv),$(ROOT)/rtl,build/$(REV)/rtl)
PY   := python3 -B
FOLDERS ?= $(sort $(wildcard $(ROOT)/tests/moonshot/out/real/*/ $(ROOT)/tests/moonshot/out/other/*/))
NAMES := mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_trust mdp_ab_arb $(if $(wildcard $(ROOT)/rtl/mdp_ouch_rx.sv),mdp_ouch_rx mdp_order_track) mdp_itch_top
RTL  := $(NAMES:%=$(SRC)/%.sv)
# lines, FAR_W.  "believe": a packet is only doubted from 65,536 messages on, the control that shows where a loss comes from
two     := 1 7
believe := 1 16
one     := 0 7
.PHONY: check build span pauses faults clean

check: build
	$(PY) -m pytest -q -rxX -p no:cacheprovider test_lines.py test_broken.py

build: build/two/lines build/believe/lines build/one/lines

build/$(REV)/rtl/%.sv:
	@mkdir -p $(@D)
	git -C $(ROOT) show $(REV):rtl/$*.sv > $@.part && mv $@.part $@

build/%/lines: lines.cpp lines.vlt $(RTL) Makefile
	mkdir -p $(@D)
	verilator --cc --exe --build -j 4 -O3 --assert --x-initial unique -Wno-fatal --top-module mdp_itch_top -GAB=$(word 1,$($*)) -GFAR_W=$(word 2,$($*)) \
	    -CFLAGS "-O2 -std=c++20 -Wall -Wextra -DLINES=$(if $(filter 1,$(word 1,$($*))),2,1)" --Mdir $(@D) -o lines \
	    $(CURDIR)/lines.vlt $(abspath $(RTL)) $(CURDIR)/lines.cpp > $(@D)/build.log 2>&1 || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)

faults: $(RTL)
	RTL_DIR=$(abspath $(SRC)) RTL_FILES="$(RTL)" $(PY) faults.py

span:
	$(PY) span.py $(FOLDERS)

pauses:
	$(PY) pauses.py $(FOLDERS)

clean:
	rm -rf build out
