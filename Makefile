# Top-level convenience targets.
#   make sim        cocotb regression (Icarus)               ~12 s
#   make lint       Verilator -Wall lint of the RTL
#   make mutation   inject bugs one at a time, check the TB catches them  ~2 min
#   make sta        open-source timing PROXY for mdp_top (yosys sta, cell delays only) ~30 s
#   make formal     SAT proof of mdp_book's carry-free arithmetic rewrites  ~1 s;  make -C formal check  FIFOs and forwarding of the ITCH book, 7 min
#   make yosys      open-source synthesis (resource ESTIMATE, not Vivado) ~25 s
#   make vivado     OOC synth+impl, reports in syn/out   (needs Vivado on PATH)
#   make sweep      Fmax sweep                           (needs Vivado, after make vivado)
#   make itch-sim       ITCH 5.0 framer cocotb regression (Icarus)      ~30 s
#   make itch-pipe      full ITCH 5.0 pipeline cocotb regression         ~40 s
#   make itch-book      book alone, one message offered per cycle (hazards, throughput)  ~45 s
#   make itch-hist      latency histogram alone  ~30 s
#   make itch-lint      Verilator -Wall lint of the whole ITCH design
#   make itch-mutation  inject bugs into the framer, check the TB catches them
#   make itch-book-mutation  same for the book, its forwarding paths and trading halts (book tests, then pipeline tests), 16 at a time
#   make itch-size-mutation  table sizes and widths, and the latency histogram
#   make itch-inv-mutation   faults that the assertions in the RTL (FIFOs, occupancy) must report themselves  ~3 min
#   make itch-hold-mutation  damaged frames: the hold FIFO, and the way from the MAC's verdict to the book
#   make itch-hold-states    the hold FIFO at the depth that mdp_itch_top builds: every state it can be in, with every input
#   make itch-seq-states     the framer's sequence numbers: every small state with every small packet, and random ones with all 64 bits  ~1 min
#   make itch-txfifo    FIFO between the order transmitter and the MAC alone: a MAC that is not always ready, the kill switch
#   make itch-ab        two receive lines: arbiter, crossing, pipeline
#   make itch-exec      answers of the exchange: parser, order tracker, then position and exposure in the pipeline, one and two clocks
#   make itch-exec-mutation  faults in those, and in their assertions
#   make itch-ouch-mutation  same for the OUCH transmitter and the early start, and for the TX FIFO and its wiring
#   syn/sweep_par.tcl   all clock targets at once (separate Vivado processes)
#   make itch-yosys     open-source resource ESTIMATE of the ITCH design
#   make ptp-sim        hardware clock + async FIFO unit tests, then the whole pipeline with one clock
#                       and with two unrelated clocks (CDC-aware simulation model)          ~6 min
#   make ptp-lint       Verilator -Wall lint: one and two clocks, one and two receive lines
#   make ptp-mutation   inject bugs into the clock, FIFO, timestamp path and CDC wiring      ~40 min
#   make replay-gen     synthetic multi-symbol burst replay folder (real data: scripts/replay_itch_pcap.py itch)
#   make replay-run REPLAY=<folder>   same frames through RTL (Verilator) and C++, both checked against the model, latency side by side
#   make replay-ab REPLAY=<folder>    the same frames on two lines that both lose 1 %: the results must be those without losses
#   make replay-test    unit tests of the replay tools (file readers, packetiser, window cut)
#   make evidence       rewrite the result tables in README.md and the dossier from the raw reports
#   make evidence-check  fail if those tables disagree with the reports
#   scripts/regress.sh  every suite in parallel on a clean export of the git index (-m: mutation suites too)
#   make clean
PART   ?= xc7k70tfbg676-2
PERIOD ?= 6.4

.PHONY: sim lint mutation sta formal yosys vivado sweep clean itch-sim itch-book itch-hist itch-size-mutation itch-pipe itch-lint itch-mutation itch-book-mutation itch-ouch-mutation itch-inv-mutation itch-hold-mutation itch-hold-states itch-seq-states itch-txfifo itch-ab itch-exec itch-exec-mutation itch-yosys \
        ptp-sim ptp-lint ptp-mutation replay-gen replay-run replay-ab replay-test evidence evidence-check

sim:
	$(MAKE) -C tb

lint:
	verilator --lint-only -Wall -Wno-DECLFILENAME --top-module mdp_top rtl/*.sv

mutation:
	python3 tb/mutation_test.py

sta:
	mkdir -p syn/out; yosys -q -l syn/out/yosys_sta.log -s syn/yosys_sta.ys >/dev/null; grep -A30 'Latest arrival' syn/out/yosys_sta.log | head -30

formal:
	yosys -q -s formal/eq_book_arith.ys

itch-sim:
	$(MAKE) -C tb_itch

itch-book:
	$(MAKE) -C tb_itch TOP=book SIM_BUILD=sim_build_book

itch-hist:
	$(MAKE) -C tb_itch TOP=hist SIM_BUILD=sim_build_hist

itch-pipe:
	$(MAKE) -C tb_itch TOP=pipeline

ITCH_RTL = rtl/mdp_fifo.sv rtl/mdp_pkt_fifo.sv rtl/mdp_sync2.sv rtl/mdp_async_fifo.sv rtl/mdp_rst_sync.sv rtl/mdp_ptp_rtc.sv rtl/mdp_lat_stats.sv rtl/mdp_lat_hist.sv \
           rtl/mdp_itch_unit.sv rtl/mdp_itch_frame.sv rtl/mdp_itch_book.sv rtl/mdp_ouch_tx.sv rtl/mdp_tx_fifo.sv rtl/mdp_rx_cdc.sv rtl/mdp_ab_trust.sv rtl/mdp_ab_arb.sv rtl/mdp_ouch_rx.sv rtl/mdp_order_track.sv rtl/mdp_itch_top.sv

itch-lint: ptp-lint

ptp-lint:
	verilator --lint-only -Wall -GASYNC_CORE=0 --top-module mdp_itch_top $(ITCH_RTL)
	verilator --lint-only -Wall -GASYNC_CORE=1 --top-module mdp_itch_top $(ITCH_RTL)
	verilator --lint-only -Wall -GAB=1 -GASYNC_CORE=0 --top-module mdp_itch_top $(ITCH_RTL)
	verilator --lint-only -Wall -GAB=1 -GASYNC_CORE=1 --top-module mdp_itch_top $(ITCH_RTL)

ptp-sim:
	$(MAKE) -C tb_itch TOP=rtc SIM_BUILD=sim_build_rtc
	$(MAKE) -C tb_itch TOP=fifo SIM_BUILD=sim_build_fifo
	$(MAKE) -C tb_itch TOP=sfifo SIM_BUILD=sim_build_sfifo
	$(MAKE) -C tb_itch TOP=pfifo SIM_BUILD=sim_build_pfifo
	$(MAKE) -C tb_itch TOP=txfifo SIM_BUILD=sim_build_txfifo
	$(MAKE) -C tb_itch TOP=pipeline ASYNC=0 SIM_BUILD=sim_build_pipeline
	$(MAKE) -C tb_itch TOP=pipeline ASYNC=1 SIM_BUILD=sim_build_pipeline_async

ptp-mutation:
	python3 tb_itch/mutation_test.py --suite rtc
	python3 tb_itch/mutation_test.py --suite fifo
	python3 tb_itch/mutation_test.py --suite ts-framer
	python3 tb_itch/mutation_test.py --suite ts-pipe
	python3 tb_itch/mutation_test.py --suite cdc-pipe

itch-size-mutation:
	python3 tb_itch/mutation_test.py --suite hist -j 16
	python3 tb_itch/mutation_test.py --suite size -j 16

itch-ouch-mutation:
	python3 tb_itch/mutation_test.py --suite ouch -j 16
	python3 tb_itch/mutation_test.py --suite txfifo -j 16

itch-inv-mutation:
	python3 tb_itch/mutation_test.py --suite inv-sfifo -j 8
	python3 tb_itch/mutation_test.py --suite inv-fifo -j 8
	python3 tb_itch/mutation_test.py --suite inv-pfifo -j 8
	python3 tb_itch/mutation_test.py --suite inv-txfifo -j 8
	python3 tb_itch/mutation_test.py --suite inv-book -j 8
	python3 tb_itch/mutation_test.py --suite inv-pipe -j 8
	python3 tb_itch/mutation_test.py --suite inv-cdc -j 8

itch-hold-mutation:
	python3 tb_itch/mutation_test.py --suite pfifo -j 8
	python3 tb_itch/mutation_test.py --suite hold -j 11

HOLD_AW = $(shell sed -n 's/.*parameter int MSGQ_AW *= *\([0-9]*\).*/\1/p' rtl/mdp_itch_top.sv)
itch-hold-states:
	verilator --cc --exe --build -j 4 -O3 --public-flat-rw -GAW=$(HOLD_AW) -GW=32 -CFLAGS "-O2 -std=c++20 -Wall -DFIFO_AW=$(HOLD_AW)" --top-module mdp_pkt_fifo \
	    --Mdir tb_itch/sim_build_states -o pkt_fifo_states rtl/mdp_pkt_fifo.sv $(CURDIR)/tb_itch/pkt_fifo_states.cpp > /dev/null
	tb_itch/sim_build_states/pkt_fifo_states

FAR_W = $(shell sed -n 's/.*parameter int FAR_W *= *\([0-9]*\).*/\1/p' rtl/mdp_itch_frame.sv)
SEQ_PACKETS ?= 1000000
itch-seq-states: tb_itch/sim_build_seq2/seq_states tb_itch/sim_build_seq$(FAR_W)/seq_states
	tb_itch/sim_build_seq2/seq_states states
	set -e; for w in 2 $(FAR_W); do for s in 1 2 3; do tb_itch/sim_build_seq$$w/seq_states random $$s $(SEQ_PACKETS); done; done

tb_itch/sim_build_seq%/seq_states: tb_itch/seq_states.cpp rtl/mdp_itch_unit.sv rtl/mdp_itch_frame.sv
	verilator --cc --exe --build -j 4 -O3 --assert --public-flat-rw -GFAR_W=$* -CFLAGS "-O2 -std=c++20 -Wall -DFAR_WIDTH=$*" --top-module mdp_itch_frame \
	    --Mdir $(@D) -o seq_states rtl/mdp_itch_unit.sv rtl/mdp_itch_frame.sv $(CURDIR)/tb_itch/seq_states.cpp > /dev/null

itch-txfifo:
	$(MAKE) -C tb_itch TOP=txfifo

itch-ab:
	$(MAKE) -C tb_itch TOP=arb
	$(MAKE) -C tb_itch TOP=rxcdc
	$(MAKE) -C tb_itch TOP=ab SYM_W=2 ORD_AW=10

itch-exec:
	$(MAKE) -C tb_itch TOP=ouchrx
	$(MAKE) -C tb_itch TOP=track
	$(MAKE) -C tb_itch TOP=exec
	$(MAKE) -C tb_itch TOP=exec ASYNC=1

itch-exec-mutation:
	python3 tb_itch/mutation_test.py --suite exec -j 16
	python3 tb_itch/mutation_test.py --suite inv-exec -j 7

itch-mutation:
	python3 tb_itch/mutation_test.py

itch-book-mutation:
	python3 tb_itch/mutation_test.py --suite book -j 16
	python3 tb_itch/mutation_test.py --suite hazard -j 16
	python3 tb_itch/mutation_test.py --suite halt -j 16

REPLAY       ?= replay/gen
REPLAY_BUILD ?= tb_itch/sim_build_replay
REPLAY_PIN   ?= 2
REPLAY_PASSES ?= 20

$(REPLAY_BUILD)/Vmdp_itch_top: $(ITCH_RTL) tb_itch/replay/replay.cpp
	verilator --cc --exe --build -j 8 -O3 --x-assign fast --x-initial fast --assert -CFLAGS "-O3 -march=native -std=c++20" -GASYNC_CORE=0 --top-module mdp_itch_top \
	    --Mdir $(REPLAY_BUILD) $(ITCH_RTL) $(abspath tb_itch/replay/replay.cpp) > /dev/null

replay-gen:
	python3 scripts/replay_itch_pcap.py gen -o $(REPLAY)

replay-run: $(REPLAY_BUILD)/Vmdp_itch_top
	$(MAKE) -C baseline cpu_itch50
	$(REPLAY_BUILD)/Vmdp_itch_top $(REPLAY)
	baseline/cpu_itch50 --replay $(REPLAY) --pin $(REPLAY_PIN) --passes $(REPLAY_PASSES)
	python3 scripts/replay_itch_pcap.py report $(REPLAY)

# the same folder on two lines that both lose packets: the results must be those of the feed without losses
# AB_LAG and AB_WAIT are cycles.  A line that waits can hold 2^(AB_QUEUE+1) - 112 messages: with 7 (as built) that is enough for 1 us at the open and not for 10 us
REPLAY_AB_BUILD ?= tb_itch/sim_build_replay_ab
AB_LOSS ?= 10000 10000
AB_LAG  ?= 156
AB_WAIT ?= 2000
AB_QUEUE ?= 7
$(REPLAY_AB_BUILD)/Vmdp_itch_top: $(ITCH_RTL) tb_itch/replay/replay_ab.cpp
	verilator --cc --exe --build -j 8 -O3 --x-assign fast --x-initial fast --assert -CFLAGS "-O3 -march=native -std=c++20" -GAB=1 -GASYNC_CORE=0 -GMSGQ_AW=$(AB_QUEUE) --top-module mdp_itch_top \
	    --Mdir $(REPLAY_AB_BUILD) $(ITCH_RTL) $(abspath tb_itch/replay/replay_ab.cpp) > /dev/null

replay-ab: $(REPLAY_AB_BUILD)/Vmdp_itch_top
	$(REPLAY_AB_BUILD)/Vmdp_itch_top $(REPLAY) $(AB_LOSS) $(AB_LAG) $(AB_WAIT)
	$(REPLAY_AB_BUILD)/Vmdp_itch_top $(REPLAY) $(AB_LOSS) -$(AB_LAG) $(AB_WAIT) 2

replay-test:
	python3 -m pytest -q model/test_itch_replay.py

evidence:
	python3 scripts/evidence.py

evidence-check:
	python3 scripts/evidence.py --check

itch-yosys:
	mkdir -p syn/out_itch
	yosys -s syn/yosys_itch.ys || yowasp-yosys -s syn/yosys_itch.ys
	yosys -s syn/yosys_itch_async.ys || yowasp-yosys -s syn/yosys_itch_async.ys

yosys:
	mkdir -p syn/out
	yosys -s syn/yosys.ys || yowasp-yosys -s syn/yosys.ys

vivado:
	vivado -mode batch -source syn/build.tcl -tclargs $(PART) $(PERIOD)

sweep:
	vivado -mode batch -source syn/sweep.tcl -tclargs $(PART) "6.4 5.0 4.0 3.3"

clean:
	rm -rf tb/sim_build tb/results.xml tb/__pycache__ model/__pycache__ syn/out tb_itch/sim_build* tb_itch/results.xml tb_itch/results_pipeline.json tb_itch/__pycache__
