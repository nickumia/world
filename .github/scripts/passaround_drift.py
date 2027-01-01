#!/usr/bin/env python3
"""Checks that Passaround's copy of the tools' sign-in code still matches
this site's (.github/workflows/passaround-drift.yml).

Passaround (github.com/nickumia/passaround) runs /talks with its own copy of
the 30-day session and the call counting, set by infra/passaround to this
site's session. infra/lifegrowth/lambda_function.py is the original. This
compares the functions themselves (their code, not comments or spacing)
between it and the Passaround commit that package.json pins.

Prints what differs. Writes drift=true/false and the pinned ref to
$GITHUB_OUTPUT when it's set. Exits 0 either way; the workflow decides.
"""
import ast
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

FUNCS = ["session_secret", "is_session_token", "verify_session", "session_to_send",
         "with_session", "record_call"]
ORIGINAL = Path("infra/lifegrowth/lambda_function.py")
RAW = "https://raw.githubusercontent.com/nickumia/passaround/{ref}/api/passaround.py"


def functions(source):
    tree = ast.parse(source)
    return {n.name: ast.dump(n, include_attributes=False)
            for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in FUNCS}


def pinned_ref():
    spec = json.loads(Path("package.json").read_text())["dependencies"]["passaround"]
    m = re.search(r"#(.+)$", spec)
    if not m:
        sys.exit(f"package.json pins passaround as {spec!r}, with no ref after #")
    return m.group(1)


def main():
    ref = pinned_ref()
    with urllib.request.urlopen(RAW.format(ref=ref), timeout=30) as res:
        theirs = functions(res.read().decode())
    ours = functions(ORIGINAL.read_text())
    differ = [f for f in FUNCS if ours.get(f) != theirs.get(f)]
    for f in FUNCS:
        print(f"{f}: {'differs' if f in differ else 'same'}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as fh:
            fh.write(f"drift={'true' if differ else 'false'}\nref={ref}\nfuncs={' '.join(differ)}\n")


if __name__ == "__main__":
    main()
