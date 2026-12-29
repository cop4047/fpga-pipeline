#!/bin/bash
# Every test suite, lint and (with -m) every mutation suite, on a clean export of the git index, in parallel.
#   scripts/regress.sh       tests only; the three pipeline runs take half an hour to an hour, depending on the load, the rest much less
#   scripts/regress.sh -m    and the mutation suites, 28 simulations at a time (needs 32 threads; hours, not minutes)
# Each suite gets its own export, so nothing from the working copy (old simulation builds, for example) can leak in.
# Run `git add` first: files that git does not know are not tested.  Output: one line per suite, logs in $W/log.
set -u
SRC=$(cd "$(dirname "$0")/.." && pwd)
W=${W:-$HOME/mdpipe_regress}
[ -e "$W" ] && { echo "$W exists; remove it or set W"; exit 1; }
mkdir -p "$W/log"
T=$(git -C "$SRC" write-tree) || exit 1
echo "tree $T"
echo "rtl $(git -C "$SRC" rev-parse "$T:rtl")"      # evidence.py compares it with today's
mk() { mkdir -p "$W/$1"; git -C "$SRC" archive "$T" Makefile rtl tb tb_itch model scripts baseline | tar x -C "$W/$1"; }
go() { n=$1; shift; mk "$n"
    ( s=$SECONDS; cd "$W/$n"; "$@" > "$W/log/$n.txt" 2>&1
      echo "$n exit=$? $((SECONDS-s))s $(grep -ohE 'TESTS=.*SKIP=[0-9]+|[0-9]+ passed.*' "$W/log/$n.txt" | tr '\n' ';')" ) & }
go lint   make itch-lint lint
go units  make -C tb_itch TOP=rtc
go fifo   make -C tb_itch TOP=fifo
go sfifo  make -C tb_itch TOP=sfifo
go pfifo  make -C tb_itch TOP=pfifo
go txfifo make -C tb_itch TOP=txfifo
go seqs   make itch-seq-states
go hist   make itch-hist
go framer make itch-sim
go book   make itch-book
go book_s make -C tb_itch TOP=book SYM_W=2 ORD_AW=10
go pipe1  make -C tb_itch TOP=pipeline ASYNC=0
go pipe2  make -C tb_itch TOP=pipeline ASYNC=1
go pipe_s make -C tb_itch TOP=pipeline SYM_W=2 ORD_AW=10
go arb    make -C tb_itch TOP=arb
go trust  make -C tb_itch TOP=trust
go rx     make -C tb_itch TOP=rxcdc
go ab1    make -C tb_itch TOP=ab SYM_W=2 ORD_AW=10
go ab2    make -C tb_itch TOP=ab ASYNC=1 SYM_W=2 ORD_AW=10
go orx    make -C tb_itch TOP=ouchrx
go track  make -C tb_itch TOP=track
go exec1  make -C tb_itch TOP=exec
go exec2  make -C tb_itch TOP=exec ASYNC=1
go lite   make sim
go rtest  make replay-test
go cppchk make -C baseline itch-check
go replay make replay-gen replay-run replay-ab
wait
grep -ohE '[0-9]+ orders in [0-9]+ cycles.*last order waited [0-9]+ ns' "$W/log/pipe1.txt" | sed 's/^/burst /'
grep -ohE 'wire rate, [0-9]+ orders: .*waited [0-9]+ ns' "$W/log/pipe1.txt"
[ "${1:-}" = -m ] || exit 0
mk mut; cd "$W/mut" || exit 1
# the two-clock pipeline alone takes over half an hour when the machine is busy: the 1,800 s default would make a verdict impossible
export MUTATION_TIMEOUT=${MUTATION_TIMEOUT:-6000}
m() { j=$1; shift; for s in "$@"; do t=$SECONDS
    python3 tb_itch/mutation_test.py --suite "$s" -j "$j" > "$W/log/mut_$s.txt" 2>&1
    echo "mut_$s exit=$? $((SECONDS-t))s $(tail -1 "$W/log/mut_$s.txt")"; done; }
m 10 hazard & m 10 book & m 8 halt framer rtc fifo pfifo ts-framer hist inv-sfifo inv-fifo inv-pfifo inv-txfifo inv-book size inv-pipe inv-cdc ts-pipe cdc-pipe hold ouch txfifo ab exec inv-exec &
wait
