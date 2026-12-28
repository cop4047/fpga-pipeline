"""The read port of the order table with two clocks (open_tb.sv): docs/AUDIT.md, finding 28.  Open bugs are strict xfails: green while they are there, red once they are fixed."""
import os
import re
import subprocess

import pytest


@pytest.fixture(scope="module")
def r():
    text = subprocess.run(["vvp", "build/open.vvp"], capture_output=True, text=True, cwd=os.path.dirname(os.path.abspath(__file__)), timeout=900).stdout
    got = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", re.search(r"RESULT .*", text).group())}
    print(got)
    if not (got["reads"] == 10000 and got["open_other"] == 0):                    # 8,000 messages, 2,000 of them replaces, which read twice; not an assert: xfail would hide it
        pytest.exit(f"the bench is wrong: {got}", 2)
    return got


@pytest.mark.xfail(strict=True, reason="finding 28", raises=AssertionError)
def test_port_is_only_enabled_for_a_message(r):
    assert r["open"] == 0, r


def test_the_address_does_not_move_while_the_port_is_open(r):
    assert r["moves"] > 50 and r["leaks"] == 0, r
