#!/usr/bin/env python3
"""Decide which parts of CI a run needs (.github/workflows/ci.yml): the one
list of which files belong to which part. Writes to $GITHUB_OUTPUT: checks,
site, screenshots, videos (true/false), and tests and stacks (JSON lists of
infra stacks). Pull requests build the videos only when a video's own files
change or the "videos" label is on; main rebuilds them after a tool change.
Env: EVENT, REF, BASE, HEAD (commits to compare), LABELS (JSON).
"""
import json
import os
import re
import subprocess
from pathlib import Path

TOOL_PAGES = ["web/tracker/**", "web/pages/talk.astro", "web/pages/checklist.html.ts", "web/pages/fitness.html.ts",
              "web/pages/talks.html.ts", "web/data/tools.ts", "tailwind.tools.config.cjs"]
GUIDES = ["scripts/screenshots.mjs", "scripts/screenshots/**",
          "scripts/upload-guide-files.sh", ".github/workflows/guides.yml"]
VIDEO_OWN = GUIDES + ["scripts/videos.mjs", "scripts/videos/**"]
# Screenshots come from the local preview, so its servers count too.
# Passaround (page and lambda) comes from its package: a new pin changes the lock.
SCREENSHOTS = TOOL_PAGES + GUIDES + ["infra/lifegrowth/lambda_function.py",
                                     "package-lock.json", "scripts/dev-api.py"]
CHECKS = ["web/**", "infra/**/*.py", "scripts/**/*.py", ".github/scripts/**",
          ".github/lint/**", ".github/workflows/checks.yml"]
# A change to CI itself runs every part but Terraform, so it never queues applies.
CI = [".github/workflows/ci.yml", ".github/actions/**", ".github/scripts/changes.py"]
INFRA_ALL = [".github/workflows/infra.yml", ".github/scripts/plan_comment.py"]


def regex(glob):
    """** spans folders, * stays within one."""
    parts = re.split(r"(\*\*/|\*\*|\*)", glob)
    sub = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    return re.compile("".join(sub.get(p, re.escape(p)) for p in parts) + r"\Z")


def touches(files, globs):
    return files is None or any(regex(g).match(f) for g in globs for f in files)


def changed_files(event, base, head):
    """None when unknown (a new branch, a manual run): count as everything."""
    if not base or set(base) == {"0"} or not head:
        return None
    spec = f"{base}...{head}" if event == "pull_request" else f"{base}..{head}"
    run = subprocess.run(["git", "diff", "--name-only", spec], capture_output=True, text=True)
    return run.stdout.split() if run.returncode == 0 else None


def decide(env):
    event = env.get("EVENT", "")
    pr, main = event == "pull_request", env.get("REF") == "refs/heads/main"
    files = None if event == "workflow_dispatch" else changed_files(
        event, env.get("BASE", ""), env.get("HEAD", ""))
    ci = touches(files, CI)
    stacks = sorted(p.parent.name for p in Path("infra").glob("*/versions.tf")
                    if p.parent.name != "bootstrap")   # bootstrap is applied by hand
    infra_all = touches(files, INFRA_ALL)
    changed = [s for s in stacks if infra_all or touches(files, [f"infra/{s}/**"])]
    tests_all = ci or touches(files, [".github/workflows/checks.yml"])
    if pr:
        videos = "videos" in (json.loads(env.get("LABELS") or "[]") or []) or ci \
            or touches(files, VIDEO_OWN)
    else:
        videos = ci or touches(files, VIDEO_OWN + TOOL_PAGES)
    if event == "workflow_dispatch":   # a manual run: checks and the site only
        return {"checks": True, "site": True, "screenshots": False, "videos": False,
                "tests": [s for s in stacks if any(Path("infra", s).glob("test_*.py"))],
                "stacks": []}
    return {
        "checks": ci or touches(files, CHECKS),
        "site": True,   # every pull request builds it; main deploys it
        "screenshots": ci or touches(files, SCREENSHOTS),
        "videos": videos,
        "tests": [s for s in stacks if any(Path("infra", s).glob("test_*.py"))
                  and (tests_all or s in changed)],
        # The AWS roles only trust pull requests and main.
        "stacks": changed if (pr or main) else [],
    }


if __name__ == "__main__":
    lines = [f"{k}={json.dumps(v)}" for k, v in decide(os.environ).items()]
    print("\n".join(lines))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write("\n".join(lines) + "\n")
