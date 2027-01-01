# infra/

Each folder with a `versions.tf` is a Terraform stack, with its own state file
in the private S3 bucket `setsuna-terraform-state` (us-east-1):

| Stack | State key | What |
|---|---|---|
| `lifegrowth/` | `lifegrowth.tfstate` | shared tools lambda (checklist, nutrition, fitness, energy, tracker) + API Gateway |
| `passaround/` | `email-query.tfstate` (its name before the rename) | talk email lists (Passaround) |
| `lottery/` | `lottery.tfstate` | daily numbers email |
| `site/` | `site.tfstate` | domains, certificate, CloudFront, and mail: hello@setsunaya.com forwarding and sending as the domain (see [site/MAIL.md](site/MAIL.md); its own `mail` stack until December 2026) |
| `billing/` | `billing.tfstate` | open signup for the tools, Stripe products/prices/webhook, owner admin page (see [billing/README.md](billing/README.md)) |
| `bootstrap/` | `bootstrap.tfstate` | the state bucket and CI's AWS roles. **Applied by hand only**, see [bootstrap/README.md](bootstrap/README.md) |

**Secrets** are SSM SecureStrings, read by the lambdas when they start, never
lambda settings. Ones made by hand (Stripe's key, the session secret) stay out
of Terraform. Ones Terraform makes go under `/setsuna/generated/`, the only
folder CI's plan role may read (`bootstrap/main.tf`).

## How it runs

`.github/workflows/infra.yml` runs Terraform inside GitHub Actions, per changed
stack, as part of the CI run (`ci.yml`; `.github/scripts/changes.py` picks the
stacks). Nothing stores AWS keys: each job gets a one-hour role session through
GitHub's OIDC token (#179).

- **Pull request:** `terraform plan` as `setsuna-terraform-plan`. That role can
  read every resource's settings but no data (no S3 objects except state, no
  DynamoDB items, no logs). Plans don't lock.
  The plans are also posted as one pull request comment (a table of every
  stack's result, each plan collapsed under it, updated on every push), with
  the account ID, emails and secret values replaced by `***`
  (`.github/scripts/plan_comment.py`).
- **Push to `main`** (or a manual run on `main`): `terraform apply` as
  `setsuna-terraform-apply` (admin, but it can't change the bootstrap roles,
  the state bucket's settings or old versions, or create access keys).
  Applies run in the `production` environment and wait until a reviewer
  approves the run (the run's page → **Review deployments**), and only after
  the stacks' unit tests (`checks.yml`) pass. Only jobs in
  that environment can assume the apply role, so a push to `main` on its own
  can't change AWS. Approve after reading the stack's plan on the pull request.
- Locking is S3's own lock file (`use_lockfile`), so two applies of one stack
  can't overlap; infra.yml also queues applies per stack.
- The job stops if the stack's state isn't in the bucket, so a missing state
  can never turn into "create everything again". A brand-new stack has to
  opt out once (below).

The account ID only reaches the workflow through the `AWS_ACCOUNT_ID` secret,
which is masked in the (public) logs.

## Variables

A stack's Terraform variables live in one repository secret,
`TFVARS_<STACK>` (upper case, `-` becomes `_`), holding what would be its
`terraform.tfvars`:

| Secret | Variables |
|---|---|
| `TFVARS_LIFEGROWTH` | `google_client_id`, `allowed_emails` |
| `TFVARS_PASSAROUND` (or its old name, `TFVARS_EMAIL_QUERY`) | `google_client_id`, `allowed_emails` |
| `TFVARS_LOTTERY` | `recipients`, optional `reply_to` |
| `TFVARS_BILLING` | `google_client_id`, `allowed_emails`, optional `stripe_mode` |
| `TFVARS_SITE` | `forward_to`, optional `aliases`, `dmarc_rua` (mail, from the old `TFVARS_MAIL`). Keep its older lines too: its zone and distribution IDs are masked in every stack's log (lottery looks the zone up); Terraform only warns that they're unused |

Each stack with variables has a `terraform.tfvars.example` to fill in and paste as the secret. For example:

```hcl
google_client_id = "1234-abc.apps.googleusercontent.com"
allowed_emails   = ["you@example.com"]
```

CI writes it to `ci.auto.tfvars` and masks every quoted value in the logs.
Values that could show up any other way still go in `LOG_MASKS`.

## Alerts

`lifegrowth/alerts.tf` emails `alert_email` (default hello@setsunaya.com):

- **Errors:** the tools and talks lambdas crashing or timing out (1 in 5
  minutes), or their APIs answering 5xx (3 in 5 minutes). Sent through the
  `setsuna-alerts` topic, again when things are back to normal. After the
  first apply, AWS emails a confirmation link for the topic: click it once.
- **Cost (#242):** the `setsuna-monthly` budget, `monthly_budget_usd`
  (default $20, room for the yearly domain renewal) for the whole account.
  An email when the month is forecast to pass it, when it has, and a "look
  now" one at three times it. It replaces the budget that was set up by hand
  in the console; delete that one once this is applied.

Change either in `TFVARS_LIFEGROWTH` (both are optional).

## Old states (backups)

The bucket is versioned: every apply keeps the state before it for a year.

```bash
aws s3api list-object-versions --bucket setsuna-terraform-state --prefix lifegrowth.tfstate \
  --query 'Versions[].[VersionId,LastModified,IsLatest]' --output table
aws s3api get-object --bucket setsuna-terraform-state --key lifegrowth.tfstate \
  --version-id <id> old.tfstate
```

To roll back, `terraform state push -force old.tfstate` from the stack folder
(with admin credentials), then check `terraform plan`.

## Running it locally

Only when CI can't. Needs Terraform 1.17.x and AWS credentials that can read
the bucket:

```bash
cd infra/lifegrowth
cp /somewhere/private/lifegrowth.tfvars terraform.tfvars   # gitignored
terraform init
terraform plan
```

If only Lambda code changed, `scripts/deploy-lambda.sh <stack>` is quicker.

## Pinned versions

CI only runs outside code at exact versions, checked where possible by checksum,
so a hijacked release can't slip in:

- **GitHub Actions:** by commit, with the version in a comment
  (`uses: actions/checkout@<commit> # v7.0.1`). To update one, change both.
- **Terraform providers:** each stack's `.terraform.lock.hcl`. CI's `init`
  refuses anything else. To update: `terraform init -upgrade` in the stack's
  folder, then commit the lock file.
- **Python packages:** each `requirements.lock`, made from the
  `requirements.txt` next to it. To update: `scripts/lock.sh`.

Nothing updates these by itself, so look now and then, and when Snyk or
GitHub reports a problem in one.

## Adding a stack

1. `infra/<name>/versions.tf` with the same `backend "s3"` block and
   `key = "<name>.tfstate"`.
2. If it has required variables, add the `TFVARS_<NAME>` secret and a line
   for it in infra.yml's tfvars step.
3. Run `terraform init -backend=false` there and commit the
   `.terraform.lock.hcl` it writes.
4. Add an empty `infra/<name>/.first-apply` file so CI lets it start without a
   state. Delete it in a follow-up once the first apply has run.
