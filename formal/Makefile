# Proofs for the FIFOs and for the forwarding in the order book.  What they say, and what they rest on: README.md
# Needs Yosys 0.72 with bitwuzla and yices: the OSS CAD Suite of 2026-12-27 (github.com/YosysHQ/oss-cad-suite-build) was used, its bin/ in PATH.  Times: Ryzen 9 8945HX under WSL2.
#   make check      every proof, the book at the smallest size, and the cover points
#   make built      the book at the size mdp_itch_top builds
#   make faults     faults planted one at a time: do the proofs notice?
#   make arith      carry-free arithmetic of the ITCH-lite book, 1 s
# J=<number>: solvers at a time.  ONLY=<regex>: some of them.  Models and logs go to build/ (ignored by git); BUILD=<folder> puts them elsewhere, which is faster than /mnt/c.
J    ?= $(shell expr \( $$(nproc) + 1 \) / 2)
ONLY ?= .
.PHONY: check built faults arith

check: arith
	python3 -B prove.py check -j $(J) --only '$(ONLY)'

built:
	python3 -B prove.py built -j $(J) --only '$(ONLY)'

faults:
	python3 -B prove.py faults -j $(J) --only '$(ONLY)'

arith:
	cd .. && yosys -q -s formal/eq_book_arith.ys
