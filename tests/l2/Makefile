# The L2 book that rtl/mdp_itch_book.sv stores, against an order book without limits (l2.cpp).  Simulation only: Verilator 5, g++, python3.
# Times: Ryzen 9 8945HX under WSL2 with 16 of its 32 threads (J, half of what there is unless given).
#   make check      limits, fixed, ghosts and search: everything that needs no Nasdaq file, 3 minutes
#   make limits     REPRODUCES LIMITS: levels that never get into the design (docs/AUDIT.md, finding 7)
#   make fixed      four bugs of the past by hand: two orders that share the low 12 bits of their reference, two replaces that cannot be stored, a trading halt
#   make ghosts     no order in the design that the exchange has not: 16 million messages as an exchange can send them, with prices outside the
#                   window, full sets of the order table and references with the same key
#   make search     no difference allowed: every short history of a ladder of 0 to 7 levels, every choice of five of the 64 levels, every
#                   (fourth, fifth, sixth) best level, a full order table on one level, 16 million random messages, and every history of three
#                   consecutive messages about three orders in one set of the table with one or two places left, with every kind of replace, and every
#                   history of four consecutive cycles around the beginning and the end of a trading halt
#   make moves      replaces with four messages (no message sees further back than that) and with four orders, halts with five cycles: long, nine runs
#   make asserted   some of the random messages with the assertions inside the RTL compiled in as well
#   make mutants    faults planted in the RTL, one at a time: does the comparison find them?  5 minutes
#   make real       the eight Nasdaq windows of tests/moonshot/real_windows.sh: what the design's limits cost
#   make recount    the same, and every count again with the Python model alone, 4 minutes
#   make tables     the same messages without the RTL: what order tables of other shapes would lose, under a minute
# Generated files go to build/, build_asserted/ and out/ (ignored by git).
ROOT  := $(abspath $(CURDIR)/../..)
RTL   := $(ROOT)/rtl/mdp_itch_book.sv
SIM   := build/l2
J     ?= $(shell expr \( $$(nproc) + 1 \) / 2)
FIVES := $(foreach s,ask bid,$(foreach p,0 1 2 3 4 5 6 7,fives-$(s)-$(p)-8))
DEEP  := $(foreach n,1 2 3 4 5 6 7 8,deep-$(n)-2000000)
FEED  := $(foreach n,1 2 3 4 5 6 7 8,feed-$(n)-2000000)
MOVES := $(foreach p,2 1,moves-ask-3-4-5-$(p) moves-bid-3-4-6-$(p) moves-ask-4-3-3-$(p) moves-bid-4-3-4-$(p))
.PHONY: check limits fixed ghosts feeds search runs moves long asserted mutants real recount tables

check: limits fixed ghosts search

$(SIM) build_asserted/l2: l2.cpp view.cpp view.h book.vlt $(RTL)
	mkdir -p $(@D)
	verilator --cc --exe --build -j 8 -O3 --x-initial unique $(if $(findstring asserted,$@),--assert,+define+SYNTHESIS) -CFLAGS "-I$(CURDIR) -O2 -march=native -std=c++20 -Wall -Wextra" \
	    --top-module mdp_itch_book --Mdir $(@D) -o l2 book.vlt $(RTL) $(CURDIR)/l2.cpp $(CURDIR)/view.cpp > $(@D)/build.log 2>&1 || (tail -30 $(@D)/build.log; false)

limits: $(SIM)
	$(SIM) show full
	$(SIM) show window

fixed: $(SIM)
	$(SIM) show collision
	$(SIM) show ghost
	$(SIM) show ghost-order
	$(SIM) show halt

ghosts: $(SIM)
	@$(MAKE) --no-print-directory -j $(J) feeds

feeds: $(addprefix run-,$(FEED))

search: $(SIM)
	@$(MAKE) --no-print-directory -j $(J) runs

runs: $(addprefix run-,walk-ask-2-3-11 walk-bid-2-3-12 $(FIVES) walk-ask-1-4-13 walk-bid-1-4-14 $(DEEP) nearest-ask-21 nearest-bid-22 stack-ask stack-bid moves-ask-3-3-1-1 moves-bid-3-3-2-1 moves-ask-3-3-1-2 moves-bid-3-3-2-2 halts-4-1)
run-%:
	@$(SIM) $(subst -, ,$*)

moves: $(SIM)
	@$(MAKE) --no-print-directory -j $(J) long

long: $(addprefix run-,$(MOVES) halts-5-2)

asserted: build_asserted/l2
	$< deep 1 200000
	$< deep 2 200000
	$< feed 1 200000
	$< halts 3 2
	$< nearest ask 3
	$< nearest bid 4

mutants: $(SIM)
	python3 -B mutants.py -j $(J)

real: $(SIM)
	python3 -B real.py

recount: $(SIM)
	python3 -B real.py --recount

tables: $(SIM)
	python3 -B real.py --tables
