# MoldUDP64 packets that are lost, late, repeated, cut or malformed: docs/AUDIT.md, backlog A4.
# Simulation only: Verilator 5, g++, python3 with pytest.  Times: Ryzen 9 8945HX under WSL2 with 16 of its 32 threads (J, half of what there is unless given).
#   make check      cases, packets and line: everything that needs no Nasdaq file, 3 minutes with the builds
#   make cases      small cases through RTL, C++ port and Python model, against the specification; open bugs of docs/AUDIT.md are strict xfails, 10 s
#   make packets    every short sequence of packets through the framer and the C++ port, and random ones, against a receiver written from the specification (rx.h), 10 s.
#                   SHARE=<below 1>: only that part of them
#   make line       random traffic over a bad line through the whole pipeline in three sizes, 1 to 2 minutes.  Fails on any difference, and if a kind of packet has not come up.
#                   SEED=<number>: other traffic.  MESSAGES=<number>: per process
#   make loss       what one lost packet costs (docs/AUDIT.md, finding 11), on the eight Nasdaq windows of tests/moonshot/real_windows.sh, 2 to 3 minutes.  FOLDERS="<window> ...": other ones
#   make faults     faults planted in the packet logic of the RTL, the port and the model, one at a time: do these tests notice them?  4 to 12 minutes
# Generated files go to build/ and out/ (ignored by git).
ROOT   := $(abspath $(CURDIR)/../..)
RTL    := $(addprefix $(ROOT)/rtl/,mdp_fifo.sv mdp_pkt_fifo.sv mdp_sync2.sv mdp_async_fifo.sv mdp_rst_sync.sv mdp_ptp_rtc.sv mdp_lat_stats.sv mdp_lat_hist.sv mdp_itch_unit.sv \
            mdp_itch_frame.sv mdp_itch_book.sv mdp_ouch_tx.sv mdp_tx_fifo.sv mdp_rx_cdc.sv mdp_ab_trust.sv mdp_ab_arb.sv mdp_ouch_rx.sv mdp_order_track.sv mdp_itch_top.sv)
FRAMER := $(addprefix $(ROOT)/rtl/,mdp_itch_unit.sv mdp_itch_frame.sv)
PORT   := $(ROOT)/baseline/cpu_itch50.cpp
PY     := python3 -B
J      ?= $(shell expr \( $$(nproc) + 1 \) / 2)
SHARE  ?= 1
SEED   ?= 1
MESSAGES ?= 400000
FOLDERS  ?= $(sort $(wildcard $(ROOT)/tests/moonshot/out/real/*/))

# as in tests/random/Makefile: SYM_W ORD_AW TICK ORDQ_AW ASYNC_CORE, then "assert" to compile the assertions inside the RTL in
fast   := 3 12 100 7 0
checked:= 3 12 100 7 0 assert
two    := 3 12 100 7 1 assert
small  := 1 8 1 3 0 assert
.PHONY: check cases packets line loss faults

check: cases packets line

cases:
	$(MAKE) -C ../shared build_asserted/trio
	TRIO=$(ROOT)/tests/shared/build_asserted/trio $(PY) -m pytest -q -rxX -p no:cacheprovider test_mold.py

packets: build/packets/packets
	$(PY) run.py packets --share $(SHARE) -j $(J)

line: $(addprefix build/,$(addsuffix /line,checked two small))
	$(PY) run.py line --seed $(SEED) --messages $(MESSAGES) -j $(J)

loss: build/loss build/fast/line
	$(PY) run.py loss $(FOLDERS) -j $(J)

faults: build/packets/packets build/small/line
	$(PY) faults.py -j $(J)

build/packets/packets: packets.cpp rx.h $(PORT) $(FRAMER) Makefile
	mkdir -p $(@D)
	verilator --cc --exe --build -j 8 -O3 --x-initial unique --assert -CFLAGS "-O2 -march=native -std=c++20 -Wall -Wextra" --top-module mdp_itch_frame --Mdir $(@D) -o packets \
	    $(FRAMER) $(CURDIR)/packets.cpp > $(@D)/build.log 2>&1 || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)

build/loss: loss.cpp rx.h $(PORT) Makefile
	mkdir -p build
	g++ -std=c++20 -O3 -march=native -Wall -Wextra -o $@ $<

build/%/line: line.cpp rx.h ../random/storm.cpp $(PORT) $(RTL) Makefile
	mkdir -p $(@D)
	sed -e 's/^constexpr int SYM_W = [0-9]*/constexpr int SYM_W = $(word 1,$($*))/' -e "s/^constexpr int N_SET = [0-9]*/constexpr int N_SET = $$((1 << $(word 2,$($*))))/" \
	    -e "s/^constexpr uint64_t KEY = (1ull << [0-9]*)/constexpr uint64_t KEY = (1ull << $$(($(word 2,$($*)) + 12)))/" \
	    -e 's/^constexpr uint32_t TICK = [0-9]*/constexpr uint32_t TICK = $(word 3,$($*))/' $(PORT) > $(@D)/port.cpp
	verilator --cc --exe --build -j 8 -O3 --x-initial unique $(if $(word 6,$($*)),--assert,+define+SYNTHESIS) --top-module mdp_itch_top \
	    -GSYM_W=$(word 1,$($*)) -GORD_AW=$(word 2,$($*)) -GTICK=$(word 3,$($*)) -GORDQ_AW=$(word 4,$($*)) -GASYNC_CORE=$(word 5,$($*)) \
	    -CFLAGS '-O1 -std=c++20 -Wall -Wextra -DPORT=\"$(abspath $(@D))/port.cpp\" -DP_SYM_W=$(word 1,$($*)) -DP_ORD_AW=$(word 2,$($*)) -DP_TICK=$(word 3,$($*)) -DP_ORDQ_AW=$(word 4,$($*)) -DP_ASYNC=$(word 5,$($*))' \
	    --Mdir $(@D) -o line $(RTL) $(CURDIR)/line.cpp > $(@D)/build.log 2>&1 || (grep -m5 -A8 -i error $(@D)/build.log; tail -5 $(@D)/build.log; false)
