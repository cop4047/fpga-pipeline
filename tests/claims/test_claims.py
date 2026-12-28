"""Does README.md say what the logs, reports and tests say?   python3 -m pytest -q -rx tests/claims      (no simulator, a few seconds)

docs/CLAIMS.md is the list: one row per claim, with the words of the README, where the evidence is, and a verdict.  Here it is checked that
  * every quoted sentence is still in the README, and no number in its text is without a row (the block written by scripts/evidence.py has its own check),
  * the files and tests named as evidence exist,
  * the numbers that have a raw source in git are the ones in that source.
What needs a simulator or Nasdaq's file is not repeated here; docs/CLAIMS.md gives the command.

test_bug_*   strict xfail, a finding of docs/AUDIT.md: green while the bug is there, red once it is fixed, so that the marker gets removed
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
VERDICTS = {"log", "test", "rerun", "code", "text only", "wrong"}
sys.dont_write_bytecode = True


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


def squeeze(s):
    return " ".join(s.split())


def readme():
    """The README without the generated block, in one line."""
    t = read("README.md")
    a, b = t.index("<!-- evidence:begin"), t.index("<!-- evidence:end -->")
    return squeeze(re.sub(r"^\d+\. ", "", t[:a] + t[b:], flags=re.M))     # without the numbers of list items


def rows():
    """(number, quotes, evidence, verdict) of each row in docs/CLAIMS.md.  Quotes stand between « and »."""
    out = []
    for line in read("docs", "CLAIMS.md").splitlines():
        if re.match(r"\| \d+ \|", line):
            n, claim, evidence, verdict = [c.strip() for c in re.split(r"(?<!\\)\|", line)[1:-1]]
            out.append((int(n), [squeeze(q.replace("\\|", "|")) for q in re.findall("«(.*?)»", claim)], evidence, verdict.replace("*", "")))
    return out


def need(pattern, text):
    m = re.search(pattern, text, re.M)
    if not m:
        raise RuntimeError(f"not found, this test looks in the wrong place: {pattern}")
    return m


def git(*args):
    """git on this checkout.  Inside WSL the .git file of a worktree holds a Windows path, which git cannot follow by itself."""
    g = os.path.join(ROOT, ".git")
    if os.path.isfile(g):
        g = open(g, encoding="utf-8").read().split("gitdir:")[1].strip()
        if os.name != "nt" and re.match(r"[A-Za-z]:", g):
            g = f"/mnt/{g[0].lower()}{g[2:]}"
    p = subprocess.run(["git", f"--git-dir={os.path.join(ROOT, g)}", *args], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr)
    return p.stdout.strip()


def bug(number, reason):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=f"BUG, docs/AUDIT.md, finding {number}: {reason}")


# ------------------------------------------------------------------ the list itself
def test_every_quote_is_in_the_readme():
    r, text = rows(), readme()
    assert len(r) > 40 and [n for n, *_ in r] == list(range(1, len(r) + 1))
    assert not [n for n, q, _, _ in r if not q]
    assert not [(n, q) for n, qs, _, _ in r for q in qs if q not in text], "the README has changed: trace the new sentence and correct the row"


def test_no_number_without_a_trace():
    text = readme()
    for _, quotes, _, _ in rows():
        for q in quotes:
            text = text.replace(q, " ~ ")
    text = re.sub(r"\]\([^)]*\)", "]", text)                         # where a link leads
    text = re.sub(r"ITCH 5\.0|OUCH 4\.2|IPv4|MoldUDP64|C\+\+20|[Pp]ython3?|10G\b|10 Gb/s|64[- ]bit\b|64 b/clk|\bU50\b|\w*[A-Za-z_]\w*\.(?:py|tcl|sh|md)\b|`[^`]*`|\bp50\b|\bp99(?:\.9)?\b", " ", text)       # names
    left = [text[max(0, m.start() - 60):m.end() + 40] for m in re.finditer(r"(?<![A-Za-z_])\d[\d.,]*", text)]
    assert not left, "numbers in the README without a row in docs/CLAIMS.md:\n" + "\n".join(left)


def test_the_evidence_exists():
    tests = {t for f in git("ls-files", "tb", "tb_itch", "tests", "model").splitlines() if f.endswith(".py") for t in re.findall(r"def (test_\w+)", read(f))}
    missing = []
    for n, _, evidence, verdict in rows():
        assert verdict in VERDICTS, (n, verdict)
        found = len(re.findall(r"\bR\d\b", evidence))                # a run described below the table
        for f in re.findall(r"\b(?:docs|syn|rtl|tb|tb_itch|tests|model|scripts|baseline|formal)/[\w./-]*\w", evidence):
            found += 1
            if not os.path.exists(os.path.join(ROOT, f)):
                missing.append((n, f))
        for t in re.findall(r"\btest_\w+\b(?!\.py)", evidence):
            found += 1
            if t not in tests:
                missing.append((n, t))
        assert found or verdict in ("text only", "wrong"), f"row {n} names no evidence"
    assert not missing


# ------------------------------------------------------------------ numbers with a raw source in git
def test_sizes():
    top, book, hist = read("rtl", "mdp_itch_top.sv"), read("rtl", "mdp_itch_book.sv"), read("rtl", "mdp_lat_hist.sv")
    par = lambda name, t=top: int(need(rf"parameter int {name}\s*=\s*(\d+)", t)[1])
    assert (2 ** par("SYM_W"), 2 ** par("LVL_W"), 2 ** (par("ORD_AW") + par("WAY_W"))) == (8, 64, 16384)
    assert (2 ** par("SYM_W", book), 2 ** par("LVL_W", book), 2 ** (par("ORD_AW", book) + par("WAY_W", book))) == (8, 64, 16384)
    assert (2 ** par("MSGQ_AW"), 2 ** par("ORDQ_AW")) == (128, 128)
    assert 4 * 2 ** 10 == 4096 and "SYM_W=2 ORD_AW=10" in readme()   # sets of four: the "4 symbols, 4,096 orders" of the other size
    assert need(r"(\d+)-bin latency histogram", hist)[1] == "64"


def test_latency():
    r = json.loads(read("tb_itch", "results_pipeline.json"))
    lat, sig = r["latency"], r["latency_signal"]
    assert lat["alone"] == {"A": 4, "F": 4, "U": 5}                  # a replace takes 1 cycle more
    assert {v["alone"] for v in sig.values()} == {4}                 # with the microprice signal and all limits on
    burst = max(b["wire_to_book"]["max"] for b in r["line_rate_burst"].values() if b["wire_to_book"])
    assert 1100 < burst * 6.4 <= 1200                                # "up to about 1.2 us"
    two = r["latency_hw_async_core4000ps"]["alone"]
    assert two["best_ns"] > 2 * r["latency_hw"]["alone"]["worst_ns"]                                # the faster book clock makes it slower


def test_19_bytes_for_each_waiting_frame():
    frame = 14 + 20 + 8 + 49                                         # Ethernet, IPv4, UDP, Enter Order
    wire = 7 + 1 + frame + 4 + 12                                    # preamble, start, checksum, gap
    assert (frame, wire, wire / 8 - 12) == (91, 115, 2.375) and wire - 12 * 8 == 19


def test_timing_in_the_text():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import evidence as E
    slack = lambda run, clk="clk": E.timing(run)[0][clk][0]
    assert slack("25-parallel-compare") == 0.070
    said = need(r"it meets 156\.25 MHz with (\S+) ns\. At 200, 222 and 250 MHz the slack is (\S+), (\S+) and (\S+) ns\. With two receive lines it is (\S+) ns at 156\.25 MHz"
                r"(?: \(\*\*missed\*\* at (\S+) of (\S+) endpoints\))?, with two clocks (\S+) ns for the book's clock at 250 MHz( \(\*\*missed\*\*\))?\.", readme())
    assert [float(said[i]) for i in (1, 2, 3, 4)] == [slack(E.ONE)] + [E.sweep(E.ONE, p) for p in ("5.0", "4.5", "4.0")] and slack(E.ONE) >= 0
    lines, failing, ends = E.timing(E.LINES)
    worst = min(w for w, _ in lines.values())
    assert float(said[5]) == worst and (worst < 0) == bool(said[6]) and (worst >= 0 or (int(said[6]), int(said[7].replace(",", ""))) == (failing, ends))
    assert float(said[8]) == slack(E.TWO, "clk_core") and (slack(E.TWO, "clk_core") < 0) == bool(said[9])
    assert [E.sweep("23-late-selects", "4.0"), E.sweep("22-order-queue-128", "4.0")] == [-0.093, -0.238]       # new RTL, old flow; old RTL, old flow
    assert slack("29-postroute-from-26", "clk_core") == 0.001
    assert slack("26-two-clock-default", "clk_core") < 0 and slack("27-two-clock-high", "clk_core") < 0        # the others miss
    for run in (E.ONE, E.ONE_HIGH, E.LINES, E.TWO, E.TWO_POST):
        assert E.area(run)[3] == "0"                                 # no DSP


def test_placement_noise():
    """The same netlist, the same core clock, only the network clock's target differs: run 02."""
    w = [float(need(r"^clk_core\s+(-?\d+\.\d+)", read("syn", "runs", "02-bram-order-table", "timing_summary.rpt"))[1])]
    w += [float(read("syn", "runs", "02-bram-order-table", f"sweep_{p}.csv").split(",")[3]) for p in ("3.5", "4.0", "4.5", "5.0")]
    assert sorted(w) == [-0.691, -0.362, -0.335, -0.215, -0.145]     # 0.55 ns from end to end


def test_every_crossing_is_bounded():
    t = read("syn", "runs", "29-postroute-from-26", "clock_interaction.rpt")
    for a, b in (("clk", "clk_core"), ("clk_core", "clk")):
        assert re.search(rf"^{a}\s+{b}\s+rise - rise\s+\d+\.\d+\s+0\.00\s+0\s.*Max Delay Datapath Only", t, re.M)


def test_the_timing_log_has_its_reports():
    log = read("docs", "TIMING_LOG.md")
    runs = [[c.strip() for c in line.split("|")[1:-1]] for line in log.splitlines() if re.match(r"\| \d\d-", line)]
    assert len(runs) >= 31
    for name, _, _, *slacks in (r[:7] for r in runs):
        folder = os.path.join(ROOT, "syn", "runs", name.split()[0])
        assert os.path.isfile(os.path.join(folder, "timing_summary.rpt")), name
        for period, s in zip(("5.0", "4.5", "4.0", "3.5"), slacks):
            f = os.path.join(folder, f"sweep_{period}.csv")
            m = re.fullmatch(r"([+-]\d\.\d{3})", s.replace("*", ""))
            if m and os.path.exists(f):
                assert float(m[1]) == float(open(f).read().split(",")[3]), (name, period)
            elif m:
                assert name.startswith("25-") and period == "4.0", (name, period)                   # the high-effort run has it in its timing summary


def test_commands_and_files_exist():
    text, make, itch = read("README.md"), read("Makefile"), read("baseline", "Makefile")
    code = "\n".join(re.findall(r"```bash\n(.*?)```", text, re.S))
    targets = set()
    for line in code.splitlines():
        line = line.split("#")[0]
        for part in line.split("&&"):
            m = re.match(r"\s*make (.*)", part)
            for t in m[1].split() if m else ():
                if "=" not in t:
                    targets.add(t)
                    assert re.search(rf"^[^\n#:=]*\b{re.escape(t)}\b[^\n:=]*:(?!=)", itch if "baseline" in line else make, re.M), f"no target {t}"
    assert len(targets) > 15
    tree = need(r"## Repository\s+```([\s\S]*?)```", text)[1]
    modules = set(re.findall(r"\bmdp_\w+\b(?!\.py)", tree))
    assert modules == {f[:-3] for f in os.listdir(os.path.join(ROOT, "rtl")) if f.endswith(".sv")}
    for f in ("model/itch50.py", "model/itch_replay.py", "model/mdp_model.py", "tb_itch/mutation_test.py", "tb_itch/replay/replay.cpp", "scripts/replay_itch_pcap.py",
              "scripts/regress.sh", "scripts/evidence.py", "syn/build.tcl", "syn/run_sweep_par.bat", "formal/README.md"):
        assert os.path.exists(os.path.join(ROOT, f))
        assert os.path.basename(f) in text
    for link in re.findall(r"\]\(([^)#]+)[^)]*\)", text):
        assert os.path.exists(os.path.join(ROOT, link)), link


# ------------------------------------------------------------------ the results are of today's RTL (docs/AUDIT.md, finding 13)
def rtl_of(commit):
    return git("rev-parse", f"{commit}:rtl")


def test_the_regression_is_of_todays_rtl():
    log = read("docs", "regression.txt")
    assert rtl_of(need(r"^tree ([0-9a-f]{40})$", log)[1]) == rtl_of("HEAD") == need(r"^rtl ([0-9a-f]{40})$", log)[1]


def test_the_vivado_runs_are_of_todays_rtl():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import evidence as E
    if "Today's RTL has only been built with the default flow" not in readme() or E.ONE in E.OLD:
        raise RuntimeError("the README no longer says so")
    for run in (E.ONE, E.LINES, E.TWO):
        m = need(r"^git commit: (\w+)\s+\(rtl: (.*)\)", read("syn", "runs", run, "info.txt"))
        assert m[2] == "clean" and rtl_of(m[1]) == rtl_of("HEAD"), run


def test_evidence_check_sees_a_changed_rtl(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import evidence as E
    for d in ("docs", "scripts", "rtl", "tb_itch", *(f"syn/runs/{r}" for r in (E.ONE, E.ONE_HIGH, E.LINES, E.TWO, E.TWO_POST))):
        shutil.copytree(os.path.join(ROOT, d), tmp_path / d, ignore=shutil.ignore_patterns("sim_build*", "__pycache__", "img"))
    shutil.copy(os.path.join(ROOT, "README.md"), tmp_path)
    check = lambda: subprocess.run([sys.executable, "-B", str(tmp_path / "scripts" / "evidence.py"), "--check"], capture_output=True, text=True)
    first = check()
    assert not first.returncode, first.stdout + first.stderr
    book = tmp_path / "rtl" / "mdp_itch_book.sv"
    text = book.read_text(encoding="utf-8")
    book.write_text(text.replace("en_q      <= cfg_en;", "en_q      <= 1'b0;"), encoding="utf-8")       # a design that never sends an order
    if book.read_text(encoding="utf-8") == text:
        raise RuntimeError("nothing was changed")
    assert check().returncode


# ------------------------------------------------------------------ open bugs
def raw(pattern, *where):
    """Files in HEAD, neither prose nor source, with a line that matches the pattern."""
    p = subprocess.run(["git", f"--git-dir={git('rev-parse', '--absolute-git-dir')}", "grep", "-lE", "-e", pattern, "HEAD", "--", *where], capture_output=True, text=True)
    if p.returncode > 1:
        raise RuntimeError(p.stderr)
    return {f[5:] for f in p.stdout.split("\n") if f.endswith((".txt", ".json", ".csv", ".rpt", ".log")) and "vectors" not in f}


@bug(14, "the C++ times have no log")
def test_bug_the_cpp_times_have_a_log():
    row = need(r"^\| Order, C\+\+ on one laptop core \[measured\] \| 214 x 10 \| (\d+) \| ([\d,]+) to ([\d,]+) \|", read("README.md"))
    if not raw(r"\b10106 ns", "docs"):                               # the last order of the burst of 213, a number that has its log
        raise RuntimeError("the search finds nothing")
    low, high = (raw(rf"(^|[^0-9.]){row[i].replace(',', '')}([^0-9]|$)", "docs", "baseline", "tb_itch", "tests") for i in (2, 3))
    assert low and high


@bug(14, "the ITCH-lite timing has no report")
def test_bug_the_itch_lite_slack_has_a_report():
    if "250 MHz missed (-1.036 ns)" not in readme():
        raise RuntimeError("the README no longer says so")
    if not raw(r"-0\.759", "syn/runs"):                              # 250 MHz in run 33
        raise RuntimeError("the search finds nothing")
    assert raw(r"-1\.036", "syn") - raw("mdp_itch_top", "syn")
