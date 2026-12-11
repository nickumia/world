# bootstrap

The state bucket (`setsuna-terraform-state`), GitHub's OIDC provider, and the
three roles CI assumes (#179):

| Role | Who can assume it | Can do |
|---|---|---|
| `setsuna-terraform-plan` | pull requests in this repo | read settings, read state; no data |
| `setsuna-terraform-apply` | `main` only | admin, except changing this stack or creating access keys |
| `setsuna-site-deploy` | `main` only | upload to the site bucket, plus `nutrition_knowledge.json` |

CI never applies this stack (infra.yml skips it), so it can't widen its own
access. Apply it by hand, with admin credentials, whenever it changes:

```bash
AWS_PROFILE=<admin profile> infra/bootstrap/bootstrap.sh
```

## One-time move from Terraform Cloud (December 2026)

1. `AWS_PROFILE=<admin> infra/bootstrap/bootstrap.sh`: creates the bucket and
   roles (first run uses local state, then moves it into the bucket).
2. GitHub → Settings → Secrets → Actions: add `TFVARS_LIFEGROWTH`,
   `TFVARS_EMAIL_QUERY`, `TFVARS_LOTTERY`, `TFVARS_SITE` (see
   [../README.md](../README.md#variables)), with the values from each Terraform
   Cloud workspace's Variables page.
3. In Terraform Cloud, lock all four workspaces (Settings → Locking), so
   nothing applies there any more.
4. For each stack: `AWS_PROFILE=<admin> infra/bootstrap/migrate-state.sh <stack>`
   (`lifegrowth`, `email-query`, `lottery`, `site`). Copies are kept in
   `~/tfstate-backup-<date>/`.
5. Open the pull request. CI plans all four stacks with the new roles: each
   should say **No changes**. Anything else: stop and look before merging.
6. Merge. Applies run (no changes), and the site deploys with
   `setsuna-site-deploy`.
7. Clean up, once both have run green:
   - GitHub secrets: delete `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
     `TF_API_TOKEN`.
   - IAM: deactivate the access keys those secrets and Terraform Cloud's
     "AWS Credentials" variable set used (check "last used" first); delete
     them a week later.
   - Terraform Cloud: delete the variable set, then the four workspaces (the
     backups and the bucket's versions hold the history).
