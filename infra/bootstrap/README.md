# bootstrap

The state bucket (`setsuna-terraform-state`), GitHub's OIDC provider, and the
three roles CI assumes (#179):

| Role | Who can assume it | Can do |
|---|---|---|
| `setsuna-terraform-plan` | pull requests in this repo | read settings, read state; no data, no secrets but `/setsuna/generated/` |
| `setsuna-terraform-apply` | jobs in the `production` environment (`main` only, after approval) | admin, except changing this stack or creating access keys |
| `setsuna-site-deploy` | `main` only | upload to the site bucket, plus `nutrition_knowledge.json` |

CI never applies this stack (infra.yml skips it), so it can't widen its own
access. Apply it by hand, with admin credentials, whenever it changes:

```bash
AWS_PROFILE=<admin profile> infra/bootstrap/bootstrap.sh
```

## Approval before applies

The apply role trusts only jobs in the GitHub environment `production`
(`var.apply_environment`), not every push to `main`. The environment's rules
live in GitHub, not here: Settings → Environments → `production`.

- **Required reviewers:** the people who may approve an apply. With one
  reviewer, leave "Prevent self-review" off so they can approve their own runs.
- **Deployment branches and tags:** selected branches, `main` only. This is
  what keeps another branch's workflow out of the environment.
- **Allow administrators to bypass configured protection rules:** on, so an
  admin can still start a waiting apply without the usual review.

Setting it up, in this order (each step fails safe: until all three are done,
applies stop at sign-in instead of running unreviewed):

1. Create the `production` environment with the rules above.
2. Merge the pull request that adds it. Its push starts an apply of every
   stack, which waits for approval; leave it waiting.
3. `AWS_PROFILE=<admin profile> infra/bootstrap/bootstrap.sh` to switch the
   apply role's trust to the environment (CI can't: the apply role is denied
   changes to its own trust). Then approve the waiting run; every plan should
   be **No changes**.

## One-time move from Terraform Cloud (December 2026)

1. `AWS_PROFILE=<admin> infra/bootstrap/bootstrap.sh`: creates the bucket and
   roles (first run uses local state, then moves it into the bucket).
2. GitHub → Settings → Secrets → Actions: add `TFVARS_LIFEGROWTH`,
   `TFVARS_EMAIL_QUERY`, `TFVARS_LOTTERY`, `TFVARS_SITE` (see
   [../README.md](../README.md#variables)), with the values from each Terraform
   Cloud workspace's Variables page.
3. Terraform Cloud was down for days, so instead of copying its states
   (`migrate-state.sh`, which needs it reachable), each stack got an
   `imports.tf` and a `.first-apply` marker: the first CI run builds a fresh
   S3 state by importing what exists. Expected first plans (checked locally):

   | Stack | Import | Add | Change | Destroy | Why the add/change |
   |---|---|---|---|---|---|
   | lifegrowth | 53 | 3 | 5 | 1 | members table + policy (#185, never applied); lambda env + python3.15; API redeploy (replaces the deployment); tags |
   | email-query | 14 | 1 | 1 | 0 | new ticket secret (not imported: its ID is the secret) and the lambda env using it |
   | lottery | 16 | 3 | 2 | 0 | MAIL FROM MX/SPF + DMARC records and lambda env (#180, never applied) |
   | site | 19 | 1 | 6 | 0 | certificate validation (can't be imported, changes nothing); Terraform-only flags |

   Anything else in the PR's plans: stop and look before merging.
4. Merge. Applies run, and the site deploys with `setsuna-site-deploy`.
5. Follow-up PR: delete each stack's `imports.tf` and `.first-apply`. Its
   plans should say **No changes**.
6. Clean up, once all of that has run green:
   - GitHub secrets: delete `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
     `TF_API_TOKEN`.
   - IAM: deactivate the access keys those secrets and Terraform Cloud's
     "AWS Credentials" variable set used (check "last used" first); delete
     them a week later.
   - Terraform Cloud, if it ever comes back: delete the variable set, then the
     four workspaces.
