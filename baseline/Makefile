# C++ CPU baseline.  Run in WSL/Linux:  make check   then   make bench PIN=2
CXX      ?= g++
CXXFLAGS ?= -std=c++20 -O3 -Wall -Wextra
PIN      ?= -1
PASSES   ?= 50

cpu_baseline: cpu_baseline.cpp
	$(CXX) $(CXXFLAGS) -o $@ $<

vectors/frames.bin vectors/expected.txt: gen_vectors.py ../model/mdp_model.py
	python3 gen_vectors.py

check: cpu_baseline vectors/frames.bin
	./cpu_baseline --check vectors

bench: cpu_baseline vectors/frames.bin
	./cpu_baseline --bench vectors --pin $(PIN) --passes $(PASSES)

cpu_itch50: cpu_itch50.cpp
	$(CXX) $(CXXFLAGS) -o $@ $<

vectors_itch/frames.bin vectors_itch/expected.txt: gen_itch_vectors.py ../model/itch50.py ../model/mdp_model.py
	python3 gen_itch_vectors.py

vectors_itch/halts/frames.bin: gen_itch_vectors.py ../model/itch50.py ../model/mdp_model.py
	python3 gen_itch_vectors.py --halts 0.03 --seed 2 --frames 10000 --out vectors_itch/halts

vectors_itch/jumps/frames.bin: gen_itch_vectors.py ../model/itch50.py ../model/mdp_model.py
	python3 gen_itch_vectors.py --jumps 0.1 --seed 3 --frames 10000 --out vectors_itch/jumps

vectors_itch/own/frames.bin: gen_itch_vectors.py ../model/itch50.py ../model/mdp_model.py
	python3 gen_itch_vectors.py --own --halts 0.01 --seed 4 --frames 10000 --out vectors_itch/own

vectors_itch/ownsig/frames.bin: gen_itch_vectors.py ../model/itch50.py ../model/mdp_model.py
	python3 gen_itch_vectors.py --own --signal --seed 5 --frames 5000 --out vectors_itch/ownsig

# ITCH 5.0 / MoldUDP64 version
itch-check: cpu_itch50 vectors_itch/frames.bin vectors_itch/halts/frames.bin vectors_itch/jumps/frames.bin vectors_itch/own/frames.bin vectors_itch/ownsig/frames.bin
	./cpu_itch50 --check vectors_itch
	./cpu_itch50 --check vectors_itch/halts
	./cpu_itch50 --check vectors_itch/jumps
	./cpu_itch50 --check vectors_itch/own
	./cpu_itch50 --check vectors_itch/ownsig

itch-bench: cpu_itch50 vectors_itch/frames.bin
	./cpu_itch50 --bench vectors_itch --pin $(PIN) --passes $(PASSES)

clean:
	rm -rf cpu_baseline cpu_itch50 vectors vectors_itch

.PHONY: check bench itch-check itch-bench clean
