#!/bin/bash
# The eight real windows of docs/LATENCY_REPORT.md (28 November 2025, 600,000 messages each) in tests/moonshot/out/real/ (ignored by git).
#   real_windows.sh build <Nasdaq daily file, plain or gzip, may be cut off after 09:50>     rebuild them, in parallel (model only)
#   real_windows.sh run                                                                      wire-to-wire simulation, one window at a time
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
real=$here/out/real
export PYTHONDONTWRITEBYTECODE=1
case "${1:-}" in
build)
    file=${2:?the Nasdaq daily file}
    mkdir -p "$real"
    pids=()
    for t in 0930 0935 0940 0945; do
        for list in cap:AAPL,MSFT,NVDA,TSLA,AMZN,META,GOOGL,AVGO low:INTC,F,SOFI,T,PFE,NVDA,PLTR,AAPL; do
            name=${list%%:*}$t
            python3 "$root/scripts/replay_itch_pcap.py" itch "$file" --start "${t:0:2}:${t:2:2}:00" --count 600000 --watch "${list#*:}" \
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
*)  sed -n '2,4p' "$0"; exit 2 ;;
esac
