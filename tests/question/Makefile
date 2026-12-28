# What a book that waits on a conflict would lose against one that forwards: docs/research/QUESTION.md, backlog R2.  A model of the timing, and what holds it to the RTL.
#   make check      the model by hand, against the RTL's figures in docs/LATENCY_REPORT.md, and spacing: no Nasdaq file needed
#   make spacing    the RTL with its forwarding switched off is right at the distances that the model assumes, and wrong one cycle below (cocotb, Icarus)
#   make burst      Cancels for one order at line rate: when does a book that waits lose a message?
#   make real       the tables of the document, from the 16 windows of tests/moonshot/real_windows.sh (build and other).  FOLDERS="<window> ...": other ones
#   make why        the same windows: which hazard the difference comes from
#   make rtl        every book update of those windows, cycle by cycle, against rtl_update.f32 (make replay-run REPLAY=<window> writes it)
# Generated files go to build/ (ignored by git).
ROOT    := $(abspath $(CURDIR)/../..)
PY      := python3 -B
FOLDERS ?= $(sort $(wildcard $(ROOT)/tests/moonshot/out/real/*/ $(ROOT)/tests/moonshot/out/other/*/))
.PHONY: check unit spacing burst real why rtl

ifeq ($(FAR),)
check: unit spacing

unit:
	$(PY) -m pytest -q -p no:cacheprovider test_conflicts.py

burst:
	$(PY) conflicts.py --burst

real:
	$(PY) conflicts.py $(FOLDERS)

why:
	$(PY) conflicts.py --why $(FOLDERS)

rtl:
	$(PY) conflicts.py --rtl $(FOLDERS)

# distances FAR and NEAR, and what has to come out
spacing: build/mdp_itch_book.sv
	@$(MAKE) --no-print-directory -j 3 run-4-2-pass run-3-2-wrong run-4-1-wrong

build/mdp_itch_book.sv: $(ROOT)/rtl/mdp_itch_book.sv Makefile
	mkdir -p build
	sed -E "s/^( *wire +(s_a|s_w|s_l|f_sym) +=) .*;/\1 1'b0;/" $< > $@
	[ "$$(diff $< $@ | grep -c '^>')" = 4 ]

run-%:
	@mkdir -p build/$*
	@$(MAKE) -C build/$* -f $(ROOT)/tests/question/Makefile FAR=$(word 1,$(subst -, ,$*)) NEAR=$(word 2,$(subst -, ,$*)) sim > build/$*/log 2>&1 || true
	@if grep -q 'PASS=1 FAIL=0' build/$*/log; then got=pass; elif grep -q 'AssertionError: cycle' build/$*/log; then got=wrong; else got=broken; fi; \
	  echo "distances $*: $$got"; [ $$got = $(word 3,$(subst -, ,$*)) ]
else
override ROOT := $(abspath $(CURDIR)/../../../..)
SIM := icarus
TOPLEVEL_LANG := verilog
COCOTB_TOPLEVEL := mdp_itch_book
COCOTB_TEST_MODULES := test_spacing
VERILOG_SOURCES := $(ROOT)/tests/question/build/mdp_itch_book.sv
COMPILE_ARGS += -g2012
export FAR
export NEAR
export QUESTION_DIR := $(ROOT)/tests/question
export PYTHONDONTWRITEBYTECODE := 1
export PYTHONPATH := $(ROOT)/tests/question:$(ROOT)/tb_itch:$(ROOT)/model:$(PYTHONPATH)
include $(shell cocotb-config --makefiles)/Makefile.sim
endif
