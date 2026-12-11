#!/usr/bin/env python3
"""Post (or update) one pull request comment with a stack's Terraform plan.

Called by .github/workflows/infra.yml after `terraform plan`. GitHub masks
secrets in logs, but NOT in comments, so everything the log step masks is
redacted here too, plus anything that looks like an account ID or an email.

Env: STACK, PLAN_FILE, PLAN_OUTCOME, PR_NUMBER, GITHUB_TOKEN,
GITHUB_REPOSITORY, RUN_URL, SHA, and the mask sources AWS_ACCOUNT_ID,
LOG_MASKS, MASKS_FILE (every stack's tfvars values, from the tfvars step).
"""
import json
import os
import re
import urllib.request

MAX_PLAN = 55_000      # GitHub's comment limit is 65,536 characters
MAX_CHANGES = 40


def masks():
    values = [os.environ.get("AWS_ACCOUNT_ID", "")]
    values += os.environ.get("LOG_MASKS", "").splitlines()
    path = os.environ.get("MASKS_FILE", "")   # every stack's tfvars values, one per line
    if path and os.path.exists(path):
        values += open(path).read().splitlines()
    values = {v.strip() for v in values if v.strip()}
    return sorted(values, key=len, reverse=True)   # longest first


def redact(text):
    for value in masks():
        text = text.replace(value, "***")
    text = re.sub(r"(?<!\d)\d{12}(?!\d)", "***", text)                  # account IDs
    text = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "***@***", text)       # emails
    return text


def summarize(plan):
    lines = plan.splitlines()
    summary = next((l for l in lines if l.startswith(("Plan:", "No changes."))), None)
    errors = [l.strip("│ ").strip() for l in lines if "Error:" in l]
    changes = [l.strip()[2:] for l in lines
               if re.match(r"^  # \S+ (will be|must be|has moved)", l)
               and not l.rstrip().endswith("will be imported")]
    return summary, errors, changes


def body(stack, plan, outcome):
    marker = f"<!-- terraform-plan:{stack} -->"
    summary, errors, changes = summarize(plan)
    ok = outcome == "success"
    out = [marker, f"### {'✅' if ok else '❌'} Terraform plan: `{stack}`", ""]
    # Always visible: the summary line, and errors (a failed plan has no summary).
    out.append(f"**{summary}**" if summary else "**No plan summary** (see errors / the run log)")
    if errors:
        out += ["", "**Errors:**"] + [f"- {e}" for e in errors[:10]]
    # Everything else is collapsed.
    out += ["", "<details><summary>Show plan</summary>", ""]
    if changes:
        out.append("Changes (imports not listed):")
        out += [f"- `{c}`" for c in changes[:MAX_CHANGES]]
        if len(changes) > MAX_CHANGES:
            out.append(f"- …and {len(changes) - MAX_CHANGES} more")
        out.append("")
    full = plan if len(plan) <= MAX_PLAN else plan[:MAX_PLAN] + "\n\n… (cut; the full plan is in the run log)"
    out += ["````text", full, "````", "</details>", ""]
    sha = os.environ.get("SHA", "")[:7]
    out.append(f"<sub>Commit {sha} · [run]({os.environ.get('RUN_URL', '')}) · "
               "account ID, emails and secret values replaced with ***</sub>")
    return marker, "\n".join(out)


def api(method, path, data=None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}",
        method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read() or "null")


def main():
    stack = os.environ["STACK"]
    pr = os.environ["PR_NUMBER"]
    try:
        plan = open(os.environ["PLAN_FILE"]).read()
    except FileNotFoundError:
        plan = "(no plan output)"
    marker, text = body(stack, redact(plan), os.environ.get("PLAN_OUTCOME", ""))

    existing = None
    page = 1
    while existing is None:
        comments = api("GET", f"/issues/{pr}/comments?per_page=100&page={page}")
        if not comments:
            break
        existing = next((c for c in comments
                         if c["user"]["type"] == "Bot" and c["body"].startswith(marker)), None)
        page += 1

    if existing:
        api("PATCH", f"/issues/comments/{existing['id']}", {"body": text})
        print(f"updated comment {existing['id']}")
    else:
        made = api("POST", f"/issues/{pr}/comments", {"body": text})
        print(f"posted comment {made['id']}")


if __name__ == "__main__":
    main()
