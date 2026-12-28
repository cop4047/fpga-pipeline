#!/usr/bin/env python3
"""What is left of the comparison in ../stall in a copy without git history, as a double-blind review needs it?   (docs/research/GAPS.md, gap 9)

  anon.py ROOT NAMES      NAMES: regular expression for what gives the author away
Exports HEAD to a new temporary folder, which is left there, and tries to write each book from it.
"""
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile

root, names = sys.argv[1], re.compile(sys.argv[2].encode())
out = tempfile.mkdtemp(prefix="anon_")
tar = subprocess.run(["git", "-c", "safe.directory=*", "-C", root, "archive", "HEAD"], check=True, capture_output=True).stdout
with tarfile.open(fileobj=io.BytesIO(tar)) as t:
    t.extractall(out, filter="data")

named = []
for d, _, files in os.walk(out):
    for f in files:
        with open(os.path.join(d, f), "rb") as fh:
            if names.search(fh.read()):
                named.append(os.path.relpath(os.path.join(d, f), out))
print(f"{len(named)} files name the author, outside syn/runs: {', '.join(f for f in named if not f.startswith('syn/runs')) or 'none'}")

env = dict(os.environ, GIT_CEILING_DIRECTORIES=os.path.dirname(out))        # do not find a repository above the copy
for b in ("before", "after", "after-both", "today", "today-both"):
    p = subprocess.run([sys.executable, "-B", os.path.join(out, "tests", "stall", "books.py"), b, os.path.join(out, "books", b)], capture_output=True, env=env)
    print(f"{b:11} {'can be written' if p.returncode == 0 else 'CANNOT be written: it is read from the git history'}")
