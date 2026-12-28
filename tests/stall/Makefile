# The order book before and after deea6a5, and the control that this pair lacks: the same pipeline with stalls instead of forwarding.  docs/research/BEFORE_AFTER.md, backlog R3.
# Simulation only: Verilator 5, g++, python3, and git with the history of this repository.  Times: Ryzen 9 8945HX under WSL2 with 16 of its 32 threads (J, half of what there is unless given).
#   make check      build, synthetic and faults: no Nasdaq file needed, 6 to 8 minutes, nearly all of it the builds
#   make synthetic  quotes in bursts and five kinds of full packets back to back through eleven books.  Fails on any wrong result, and if other books lose messages than stated
#   make faults     waiting books with a distance one cycle too short: does the comparison with the golden model notice every one?
#   make real       the 16 windows of tests/moonshot/real_windows.sh (build and other) through nine books.  FOLDERS="<window> ...": other ones
#   make model      after `make real`: every book update of today's four books against the timing model tests/question/conflicts.py
# books.py writes the RTL of each book, bench.cpp drives it, traffic.py makes traffic and the old answers.  Generated files go to build/ and out/ (ignored by git).
ROOT    := $(abspath $(CURDIR)/../..)
PY      := python3 -B
J       ?= $(shell expr \( $$(nproc) + 1 \) / 2)
FOLDERS ?= $(sort $(wildcard $(ROOT)/tests/moonshot/out/real/*/ $(ROOT)/tests/moonshot/out/other/*/))
.PHONY: check build synthetic faults real model

check: synthetic faults

build:
	$(PY) run.py build -j $(J)

synthetic faults: build
	$(PY) run.py $@ -j $(J)

real: build
	$(PY) run.py real $(FOLDERS) -j $(J)

model:
	$(PY) run.py model $(FOLDERS) -j $(J)
