#!/bin/bash
# Windows of 600,000 messages from a real Nasdaq file (28 November 2025), in tests/moonshot/out/ (ignored by git).
#   real_windows.sh build <Nasdaq daily file, plain or gzip, may be cut off after 09:50>     the eight windows of docs/LATENCY_REPORT.md in out/real/,
#                                                                                            in parallel (model only)
#   real_windows.sh other <the same file>                                                    eight windows of other stocks and times in out/other/: fixed
#                                                                                            before anyone had looked at them, to check what was chosen on the first eight
#   real_windows.sh run                                                                      wire-to-wire simulation of out/real/, one window at a time
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
real=$here/out/real
export PYTHONDONTWRITEBYTECODE=1
times="0930 0935 0940 0945"
lists="cap:AAPL,MSFT,NVDA,TSLA,AMZN,META,GOOGL,AVGO low:INTC,F,SOFI,T,PFE,NVDA,PLTR,AAPL"
case "${1:-}" in
build|other)
    file=${2:?the Nasdaq daily file}
    if [ "$1" = other ]; then
        real=$here/out/other
        times="093230 093730 094230 094730"
        lists="etf:SPY,QQQ,TQQQ,SQQQ,SOXL,SOXS,TSLL,IWM act:AMD,BAC,CSCO,PLUG,NIO,RIVN,MARA,HOOD"
    fi
    mkdir -p "$real"
    pids=()
    for t in $times; do
        s=${t:4:2}
        for list in $lists; do
            name=${list%%:*}$t
            python3 "$root/scripts/replay_itch_pcap.py" itch "$file" --start "${t:0:2}:${t:2:2}:${s:-00}" --count 600000 --watch "${list#*:}" \
                -o "$real/$name" > "$real/$name.log" 2>&1 &
            pids+=($!)
        done
    done
    for p in "${pids[@]}"; do wait "$p"; done ;;
run)
    for f in "$real"/*/replay.json; do
        d=$(dirname "$f")
        make -s -C "$here" real REPLAY="$d" 2>&1 | tee "$d.w2w.log"
        [ "${PIPESTATUS[0]}" -eq 0 ]
    done ;;
*)  sed -n '2,7p' "$0"; exit 2 ;;
esac
