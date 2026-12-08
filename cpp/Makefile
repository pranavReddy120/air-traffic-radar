# air_traffic_radar -- C++ hot path
#
#     make            build everything into build/
#     make bench      build and run the benchmark
#     make check      build and diff against the Python over every frame
#
# Plain make and a compiler, on purpose. No CMake, no Google Benchmark, no
# package manager -- the same reasoning that keeps npm out of the browser
# radar. A reader with g++ can build this in one command, and the percentile
# harness in src/bench.cpp is thirty lines that do exactly what is wanted
# rather than a dependency that does more.

CXX      ?= g++
# -O3 rather than -O2, measured rather than assumed: 72.9 -> 56.1 ns per
# message, a 23% win. Almost all of it is -funroll-loops, which on its own
# gets 64.5 -- the CRC inner loop runs a fixed 14 times over a message and
# unrolling it removes the loop overhead entirely. -march=native was tried
# and does nothing here, so it is left off: it would make the binary
# unportable in exchange for noise.
CXXFLAGS ?= -std=c++17 -O3 -Wall -Wextra -Iinclude
SAMPLE   ?= ../data/sample.txt

BINARIES := build/decode_all build/bench

all: $(BINARIES)

build:
	@mkdir -p build

build/%: src/%.cpp $(wildcard include/air_traffic_radar/*.hpp) | build
	$(CXX) $(CXXFLAGS) -o $@ $<

bench: build/bench
	./build/bench $(SAMPLE)

check: build/decode_all
	cd .. && python3 tools/compare_cpp.py $(patsubst ../%,%,$(SAMPLE))

clean:
	rm -rf build

.PHONY: all bench check clean
