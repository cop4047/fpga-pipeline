# Pilots for docs/research/GAPS.md (backlog R4).  Yosys 0.72 or newer with read_slang in PATH, git with the history of this repository, python3.
#   make area    LUTs of today's order book, of three that wait instead of forwarding, and of a control: 20 runs of Yosys, J at a time.  About 25 minutes with J=6 on a
#                busy machine, most of it for the last of the four flows (area.py run --flow default: 5 minutes)
#   make anon    a copy without git history, as for a double-blind review: which books of ../stall can still be built from it, and how many files name the author.
#                It goes to a new folder under /tmp, which is left there
J    ?= 6
ROOT := $(abspath $(CURDIR)/../..)
AUTHOR ?= $(shell git -c safe.directory='*' -C $(ROOT) log -1 --format=%an)|$(shell whoami)
.PHONY: area anon

area:
	python3 -B area.py run -j $(J)

anon:
	python3 -B anon.py $(ROOT) '$(AUTHOR)'
