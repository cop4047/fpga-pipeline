"""Bugs in the repository itself that need no simulator to show:  python3 -m pytest tests/test_repo.py

Each open bug of docs/AUDIT.md is a strict xfail: the run stays green while the bug is there and turns red once it is fixed, so that the marker gets removed.
"""
import os
import re

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
LINE_RATE = 10.3125                                                 # Gb/s of 10GBASE-R


def gtx_max(part):
    """Highest GTX line rate of a Kintex-7 in Gb/s: AMD DS182 v2.16, table 56, speed grades at 1.0 V."""
    package, grade = re.fullmatch(r"xc7k\d+t(f[a-z]+\d+)-([123])", part).groups()
    if package.startswith("ff"):
        return {"3": 12.5, "2": 10.3125, "1": 8.0}[grade]
    return 10.3125 if package == "fbg484" and grade != "1" else 6.6


def test_gtx_max():
    assert gtx_max("xc7k325tffg900-2") == gtx_max("xc7k70tfbg484-2") == 10.3125 and gtx_max("xc7k70tfbg484-1") == 6.6


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="BUG: the part of all timing results cannot carry 10GBASE-R")
def test_target_part_can_carry_10g():
    parts = set()
    for f in ("Makefile", "syn/build.tcl", "syn/sweep.tcl"):
        parts |= set(re.findall(r"xc7k\w+-\d", open(os.path.join(ROOT, f), encoding="utf-8").read()))
    if not parts:
        raise RuntimeError("no Kintex-7 part found: this test looks in the wrong place")
    slow = {p: gtx_max(p) for p in parts if gtx_max(p) < LINE_RATE}
    assert not slow, f"maximum line rate in Gb/s: {slow}, needed: {LINE_RATE}"


def git_index():
    """The index of this checkout, read without git: inside WSL git cannot follow the Windows path in the .git file of a worktree."""
    g = os.path.join(ROOT, ".git")
    if os.path.isfile(g):
        g = open(g, encoding="utf-8").read().split("gitdir:")[1].strip()
        if os.name != "nt" and re.match(r"[A-Za-z]:", g):
            g = f"/mnt/{g[0].lower()}{g[2:]}"
        g = os.path.join(ROOT, g)
    return open(os.path.join(g, "index"), "rb").read()


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="BUG: `make ptp-sim` runs an old design in a fresh checkout")
def test_no_compiled_simulation_in_git():
    index = git_index()
    if b"rtl/mdp_itch_top.sv" not in index:
        raise RuntimeError("this is not the index of the repository")
    tracked = sorted(set(re.findall(rb"tb_itch/sim_build\w*/sim\.vvp", index)))
    assert not tracked, f"make takes these for up to date, because git writes them after rtl/: {tracked}"
