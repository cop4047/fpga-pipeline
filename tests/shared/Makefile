# What the RTL, the C++ port and the Python model assume together, and so cannot show each other: docs/research/SHARED.md.
# Simulation only: Verilator 5, g++, python3 with pytest.  Times: Ryzen 9 8945HX under WSL2.
#   make check      small, map and selftest: everything that needs no Nasdaq file, 2.5 minutes
#   make small      one small case per assumption, against the specification; open bugs of docs/AUDIT.md are strict xfails, 10 s
#   make map        every bit of typical frames flipped, one at a time: which ones does nobody read?  1 minute
#   make selftest   faults planted in one of the three, one at a time: does the map find them?  1.5 minutes
#   make census     FILE=<Nasdaq daily file, plain or gzip, may be cut off>: do the assumptions hold there?  30 s, and a recount of 9 stocks in Python
#   make halts      after census: the real trading halts through all three, and those stocks from the first message of the day, 1 minute
#   make windows    the eight Nasdaq windows of tests/moonshot/real_windows.sh: is the design's book one that can exist?  1 minute
# The assertions inside the RTL are compiled in for small and halts, and left out where only the comparison counts (2.5 times as fast).
# Generated files go to build/, build_asserted/ and out/ (ignored by git).
ROOT   := $(abspath $(CURDIR)/../..)
RTL    := $(addprefix $(ROOT)/rtl/,mdp_fifo.sv mdp_pkt_fifo.sv mdp_sync2.sv mdp_async_fifo.sv mdp_rst_sync.sv mdp_ptp_rtc.sv mdp_lat_stats.sv mdp_lat_hist.sv mdp_itch_unit.sv \
            mdp_itch_frame.sv mdp_itch_book.sv mdp_ouch_tx.sv mdp_tx_fifo.sv mdp_rx_cdc.sv mdp_ab_trust.sv mdp_ab_arb.sv mdp_ouch_rx.sv mdp_order_track.sv mdp_itch_top.sv)
# the stocks with a halt or pause after 9:30 in the file of 28 November 2025 up to 10:03, without test stocks; for another file take them from the table
HALTED := ADTX BDCX IPST KTTA LRGC NCIQ NXTT SMX ZBAI
PY     := python3 -B
.PHONY: check small map selftest census halts windows

check: small map selftest

build/trio build_asserted/trio: trio.cpp $(ROOT)/baseline/cpu_itch50.cpp $(RTL)
	mkdir -p $(@D)
	verilator --cc --exe --build -j 8 -O3 --x-initial unique $(if $(findstring asserted,$@),--assert,+define+SYNTHESIS) -CFLAGS "-O2 -march=native -std=c++20 -Wall -Wextra" --top-module mdp_itch_top --Mdir $(@D) \
	    -o trio $(RTL) $(CURDIR)/trio.cpp > $(@D)/build.log 2>&1 || (tail -30 $(@D)/build.log; false)

small: build_asserted/trio
	TRIO=$(CURDIR)/$< $(PY) -m pytest -q -rxX -p no:cacheprovider test_shared.py

map: build/trio
	$(PY) bits.py

selftest:
	$(PY) selftest.py

build/census: census.cpp
	mkdir -p build
	g++ -std=c++20 -O3 -march=native -pthread -Wall -Wextra -o $@ $<

census: build/census
	@test -r "$(FILE)" || { echo "make census FILE=<Nasdaq daily file>"; exit 2; }
	mkdir -p out/halted
	(gzip -dcf "$(FILE)" || echo "gzip: the end of the file is missing, the census covers what is there" >&2) | build/census out/halted $(HALTED) > out/census.txt
	cat out/census.txt
	$(PY) recount.py build/census $(HALTED:%=out/halted/%.bin)

halts: build_asserted/trio
	TRIO=$(CURDIR)/$< $(PY) halts.py $(wildcard out/halted/*.bin)
	TRIO=$(CURDIR)/$< $(PY) halts.py --guard $(wildcard out/halted/*.bin)
	TRIO=$(CURDIR)/$< $(PY) halts.py --day $(wildcard out/halted/*.bin)

windows:
	$(PY) windows.py
