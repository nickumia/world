#!/usr/bin/env python3
"""Decide which parts of CI a run needs (.github/workflows/ci.yml).

This is the one list of which files belong to which part. It writes these
outputs to $GITHUB_OUTPUT:
  checks       true: lint and type-check (ruff, ESLint, tsc)
  tests        JSON list of infra stacks whose unit tests should run
  site         true: build the site (and deploy it, on main)
  screenshots  true: retake the guide screenshots
  videos       true: rebuild the guide videos
  stacks       JSON list of Terraform stacks to plan (pull request) or
               apply (main)

Pull requests build the guide videos only when a video's own files change
or the pull request has the "videos" label; a change to a tool page alone
retakes the screenshots. On main, a tool page change rebuilds the videos
too, so the live ones keep up.

Env: EVENT (github.event_name), REF, BASE and HEAD (the commits to compare;
BASE is empty or all zeros when unknown), LABELS (JSON list of the pull
request's labels), and for manual runs INPUT_SITE, INPUT_GUIDES,
INPUT_INFRA ("true"/"false").
"""
import json
import os
import re
import subprocess
from pathlib import Path

# The tools' own pages: a change here shows up in their screenshots.
TOOL_PAGES = [
    "web/tracker/**",
    "web/pages/talk.astro",
    "web/pages/checklist.html.ts",
    "web/pages/talks.html.ts",
    "web/data/tools.ts",
    "tailwind.tools.config.cjs",
]
SCREENSHOTS = TOOL_PAGES + [
    # The local preview the screenshots are taken from.
    "infra/lifegrowth/lambda_function.py",
    "infra/email-query/email_query.py",
    "scripts/dev-api.py",
    "scripts/screenshots.mjs",
    "scripts/screenshots/**",
    "scripts/upload-guide-files.sh",
    ".github/workflows/guides.yml",
]
# A video's own files: these rebuild the videos on pull requests too.
VIDEO_OWN = [
    "scripts/videos.mjs",
    "scripts/videos/**",
    "scripts/screenshots.mjs",
    "scripts/screenshots/**",
    "scripts/upload-guide-files.sh",
    ".github/workflows/guides.yml",
]
CHECKS = [
    "web/**",
    "infra/**/*.py",
    "scripts/**/*.py",
    ".github/scripts/**",
    ".github/lint/**",
    ".github/workflows/checks.yml",
]
# Changing CI itself runs every part but Terraform (whose own files below
# say when it runs, so a CI change never queues applies).
CI = [
    ".github/workflows/ci.yml",
    ".github/actions/**",
    ".github/scripts/changes.py",
]
INFRA_ALL = [".github/workflows/infra.yml", ".github/scripts/plan_comment.py"]

ZERO = "0" * 40


def pattern(glob):
    """A glob as a regex: ** spans folders, * stays within one."""
    out = ""
    for part in re.split(r"(\*\*/|\*\*|\*)", glob):
        if part == "**/":
            out += "(?:.*/)?"
        elif part == "**":
            out += ".*"
        elif part == "*":
            out += "[^/]*"
        else:
            out += re.escape(part)
    return re.compile(out + r"\Z")


def touches(files, globs):
    regexes = [pattern(g) for g in globs]
    return any(r.match(f) for f in files for r in regexes)


def all_stacks():
    """Every folder under infra/ with a versions.tf, except bootstrap
    (CI's own roles, applied by hand)."""
    return sorted(p.parent.name for p in Path("infra").glob("*/versions.tf")
                  if p.parent.name != "bootstrap")


def has_tests(stack):
    return any(Path("infra", stack).glob("test_*.py"))


def changed_files(event, base, head):
    """Files changed by this push or pull request, or None if unknown."""
    if not base or base == ZERO or not head:
        return None
    # A pull request: what the branch changed since it left its base.
    spec = f"{base}...{head}" if event == "pull_request" else f"{base}..{head}"
    run = subprocess.run(["git", "diff", "--name-only", spec],
                         capture_output=True, text=True)
    if run.returncode != 0:
        return None
    return [f for f in run.stdout.splitlines() if f]


def decide(env):
    event, ref = env.get("EVENT", ""), env.get("REF", "")
    on_main = ref == "refs/heads/main"
    stacks = all_stacks()

    if event == "workflow_dispatch":
        site = env.get("INPUT_SITE") == "true"
        guides = env.get("INPUT_GUIDES") == "true"
        infra = env.get("INPUT_INFRA") == "true" and on_main
        return {
            "checks": True,
            "tests": [s for s in stacks if has_tests(s)],
            "site": site,
            "screenshots": guides,
            "videos": guides,
            "stacks": stacks if infra else [],
        }

    files = changed_files(event, env.get("BASE", ""), env.get("HEAD", ""))
    if files is None:        # a new branch, or history we can't see
        files = ["**everything**"]
    everything = files == ["**everything**"]
    ci = everything or touches(files, CI)

    def hit(globs):
        return everything or ci or touches(files, globs)

    infra_all = everything or touches(files, INFRA_ALL)
    changed_stacks = [s for s in stacks
                      if infra_all or touches(files, [f"infra/{s}/**"])]
    test_all = ci or touches(files, [".github/workflows/checks.yml"])
    tests = [s for s in stacks if has_tests(s) and (test_all or s in changed_stacks)]

    if event == "pull_request":
        labels = json.loads(env.get("LABELS") or "[]") or []
        videos = "videos" in labels or hit(VIDEO_OWN)
    else:
        videos = hit(VIDEO_OWN + TOOL_PAGES)

    return {
        "checks": hit(CHECKS),
        "tests": tests,
        "site": True,          # every pull request builds it; main deploys it
        "screenshots": hit(SCREENSHOTS),
        "videos": videos,
        # Pull requests plan; main applies. Other branches do neither (the
        # AWS roles only trust pull requests and main).
        "stacks": changed_stacks if (event == "pull_request" or on_main) else [],
    }


def main():
    out = decide(os.environ)
    lines = [f"{k}={json.dumps(v)}" for k, v in out.items()]
    print("\n".join(lines))
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
