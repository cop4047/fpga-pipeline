#!/bin/sh
# Downloads the 10G MAC/PCS used by the wire-to-wire simulation: alexforencich/verilog-ethernet (MIT), one fixed commit,
# every file checked against mac.sha256.  Nothing of it is stored in this repository.
#   fetch_mac.sh <target folder>
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=$1
commit=77320a9471d19c7dd383914bc049e02d9f4f1ffb
[ -d "$out" ] && (cd "$out" && sha256sum -c --quiet "$here/mac.sha256" 2>/dev/null) && exit 0
mkdir -p "$out"
for f in $(cut -c67- "$here/mac.sha256"); do
    curl -sfL "https://raw.githubusercontent.com/alexforencich/verilog-ethernet/$commit/rtl/$f" -o "$out/$f"
done
cd "$out" && sha256sum -c --quiet "$here/mac.sha256"
