#!/usr/bin/env python3
"""One pull request comment with every stack's Terraform plan.

Called by .github/workflows/infra.yml in two steps:
  plan_comment.py save   in each stack's job, after `terraform plan`: writes
                         the redacted plan to $OUT_DIR/<stack>.json (kept as
                         that job's artifact)
  plan_comment.py post   once all stacks are done: posts (or updates) one
                         comment with a summary table and each stack's plan,
                         collapsed. Stacks with no saved plan (they failed
                         before planning) show as failed. Older one-comment-
                         per-stack comments are removed.
GitHub masks secrets in logs, but NOT in comments, so everything the log step
masks is redacted when saving, plus anything that looks like an account ID or
an email.

Env for save: STACK, PLAN_FILE, PLAN_OUTCOME, OUT_DIR, and the mask sources
AWS_ACCOUNT_ID, LOG_MASKS, MASKS_FILE (every stack's tfvars values, from the
tfvars step).
Env for post: STACKS (JSON list), PLANS_DIR, PR_NUMBER, GITHUB_TOKEN,
GITHUB_REPOSITORY, RUN_URL, SHA.
"""
import json
import os
import re
import sys
import urllib.request

MAX_PLANS = 55_000     # all plans together; GitHub's comment limit is 65,536
MAX_CHANGES = 40
MARKER = "<!-- terraform-plan -->"
OLD_MARKER = "<!-- terraform-plan:"   # one comment per stack, before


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


def save():
    stack = os.environ["STACK"]
    try:
        plan = open(os.environ["PLAN_FILE"]).read()
    except FileNotFoundError:
        plan = "(no plan output)"
    plan = redact(plan)
    summary, errors, changes = summarize(plan)
    out_dir = os.environ["OUT_DIR"]
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, f"{stack}.json"), "w") as f:
        json.dump({"stack": stack, "ok": os.environ.get("PLAN_OUTCOME") == "success",
                   "summary": summary, "errors": errors, "changes": changes,
                   "plan": plan}, f)
    print(f"saved {stack}: {summary or 'no summary'}")


def load(stacks, plans_dir):
    results = []
    for stack in stacks:
        path = os.path.join(plans_dir, f"{stack}.json")
        if os.path.exists(path):
            with open(path) as f:
                results.append(json.load(f))
        else:
            results.append({"stack": stack, "ok": False, "summary": None,
                            "errors": ["Failed before the plan; see the run."],
                            "changes": [], "plan": ""})
    return results


def body(results):
    ok = all(r["ok"] for r in results)
    out = [MARKER, f"### {'✅' if ok else '❌'} Terraform plan", "",
           "| Stack | Result |", "|---|---|"]
    for r in results:
        result = r["summary"] or "No plan summary (see the run)"
        out.append(f"| {'✅' if r['ok'] else '❌'} `{r['stack']}` | {result} |")
    budget = MAX_PLANS // max(len(results), 1)
    for r in results:
        out += ["", f"<details><summary><code>{r['stack']}</code></summary>", ""]
        if r["errors"]:
            out += ["**Errors:**"] + [f"- {e}" for e in r["errors"][:10]] + [""]
        if r["changes"]:
            out.append("Changes (imports not listed):")
            out += [f"- `{c}`" for c in r["changes"][:MAX_CHANGES]]
            if len(r["changes"]) > MAX_CHANGES:
                out.append(f"- …and {len(r['changes']) - MAX_CHANGES} more")
            out.append("")
        if r["plan"]:
            plan = r["plan"]
            if len(plan) > budget:
                plan = plan[:budget] + "\n\n… (cut; the full plan is in the run log)"
            out += ["````text", plan, "````"]
        out += ["</details>"]
    sha = os.environ.get("SHA", "")[:7]
    out += ["", f"<sub>Commit {sha} · [run]({os.environ.get('RUN_URL', '')}) · "
            "account ID, emails and secret values replaced with ***</sub>"]
    return "\n".join(out)


def bot_comments(pr):
    page = 1
    while True:
        comments = api("GET", f"/issues/{pr}/comments?per_page=100&page={page}")
        if not comments:
            return
        for c in comments:
            if c["user"]["type"] == "Bot":
                yield c
        page += 1


def post():
    pr = os.environ["PR_NUMBER"]
    results = load(json.loads(os.environ["STACKS"]), os.environ["PLANS_DIR"])
    text = body(results)

    existing, old = None, []
    for c in bot_comments(pr):
        if c["body"].startswith(MARKER) and existing is None:
            existing = c
        elif c["body"].startswith(OLD_MARKER):
            old.append(c)

    if existing:
        api("PATCH", f"/issues/comments/{existing['id']}", {"body": text})
        print(f"updated comment {existing['id']}")
    else:
        made = api("POST", f"/issues/{pr}/comments", {"body": text})
        print(f"posted comment {made['id']}")
    for c in old:
        api("DELETE", f"/issues/comments/{c['id']}")
        print(f"removed the older {c['body'][len(OLD_MARKER):].split(' ')[0]} comment {c['id']}")


if __name__ == "__main__":
    {"save": save, "post": post}[sys.argv[1]]()
