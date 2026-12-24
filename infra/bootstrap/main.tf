# Terraform state bucket, GitHub Actions OIDC, and the three roles CI assumes
# instead of static keys (#179):
#   setsuna-terraform-plan   pull requests: read-only plans
#   setsuna-terraform-apply  main only, after approval: applies
#   setsuna-site-deploy      main only: upload the built site
# GitHub tokens last an hour and nothing has to be stored or rotated.

locals {
  oidc_host = "token.actions.githubusercontent.com"
  oidc_arn  = var.github_oidc_provider_arn != "" ? var.github_oidc_provider_arn : aws_iam_openid_connect_provider.github[0].arn

  state_arn = aws_s3_bucket.state.arn
  sub_main  = "repo:${var.github_repo}:ref:refs/heads/main"
  sub_pr    = "repo:${var.github_repo}:pull_request"
  # A job that names a GitHub environment gets this subject instead of the
  # branch one. The environment holds the approval rule and is limited to
  # main (both set in GitHub, see README.md), so the apply role needs a
  # person's approval on top of a push to main.
  sub_apply = "repo:${var.github_repo}:environment:${var.apply_environment}"
}

# ------------------------------------------------------------------ state

resource "aws_s3_bucket" "state" {
  bucket = var.state_bucket

  lifecycle {
    prevent_destroy = true
  }
}

# Every write keeps the previous state as an old version: that's the backup.
resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256" # free; state holds secrets, so never unencrypted
    }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

# State files are a few hundred KB; a year of old versions costs pennies.
resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    id     = "old-state-versions"
    status = "Enabled"
    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 365
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.state]
}

resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "TLSOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [local.state_arn, "${local.state_arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })

  depends_on = [aws_s3_bucket_public_access_block.state]
}

# ------------------------------------------------------------------ OIDC

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.github_oidc_provider_arn == "" ? 1 : 0
  url            = "https://${local.oidc_host}"
  client_id_list = ["sts.amazonaws.com"]
}

# Trust GitHub tokens from this repo whose subject is exactly `sub`.
data "aws_iam_policy_document" "trust" {
  for_each = {
    plan   = local.sub_pr
    apply  = local.sub_apply
    deploy = local.sub_main
  }

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.oidc_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:sub"
      values   = [each.value]
    }
  }
}

# ------------------------------------------------------------------ plan role
# Pull requests (same-repo branches only: GitHub gives fork PRs no OIDC token).
# Reads every resource's settings, but no data: no S3 objects outside the
# state bucket, no DynamoDB items, no logs, no secrets but the ones Terraform
# makes (/setsuna/generated/, already in the state). No stack
# manages S3 objects or DynamoDB items, so plans never need those.
# Plans run with -lock=false, so it never writes to the state bucket.

resource "aws_iam_role" "plan" {
  name                 = "setsuna-terraform-plan"
  description          = "GitHub Actions: Terraform plans on pull requests (${var.github_repo})"
  assume_role_policy   = data.aws_iam_policy_document.trust["plan"].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "plan_readonly" {
  role       = aws_iam_role.plan.name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "plan_no_data" {
  name = "no-data-reads"
  role = aws_iam_role.plan.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid         = "NoObjectsButState"
        Effect      = "Deny"
        Action      = ["s3:GetObject", "s3:GetObjectVersion"]
        NotResource = ["${local.state_arn}/*"]
      },
      {
        Sid    = "NoData"
        Effect = "Deny"
        Action = [
          "dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan",
          "dynamodb:GetRecords", "dynamodb:PartiQLSelect",
          "secretsmanager:GetSecretValue",
          "logs:GetLogEvents", "logs:FilterLogEvents", "logs:StartQuery", "logs:GetQueryResults",
        ]
        Resource = "*"
      },
      {
        # Except the secrets Terraform itself makes: a plan has to read those
        # back, and they're already in the state this role reads.
        Sid         = "NoParametersButGenerated"
        Effect      = "Deny"
        Action      = ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"]
        NotResource = ["arn:aws:ssm:*:*:parameter/setsuna/generated/*"]
      },
    ]
  })
}

# ------------------------------------------------------------------ apply role
# Pushes to main (and manual runs on main), once someone approves the run in
# the apply environment (infra.yml's apply jobs name it). The stacks create
# IAM roles, Lambdas, API Gateway, DNS, CloudFront, SES..., so this is admin, minus
# a guard so an apply can't loosen this bootstrap (its roles, the OIDC
# provider, the state bucket's settings and old versions) or mint static keys.

resource "aws_iam_role" "apply" {
  name                 = "setsuna-terraform-apply"
  description          = "GitHub Actions: Terraform applies from main (${var.github_repo})"
  assume_role_policy   = data.aws_iam_policy_document.trust["apply"].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "apply_admin" {
  role       = aws_iam_role.apply.name
  policy_arn = "arn:aws:iam::aws:policy/AdministratorAccess"
}

resource "aws_iam_role_policy" "apply_guard" {
  name = "protect-bootstrap"
  role = aws_iam_role.apply.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "BootstrapRoles"
        Effect = "Deny"
        Action = [
          "iam:UpdateAssumeRolePolicy", "iam:UpdateRole", "iam:DeleteRole",
          "iam:PutRolePolicy", "iam:DeleteRolePolicy",
          "iam:AttachRolePolicy", "iam:DetachRolePolicy",
          "iam:PutRolePermissionsBoundary", "iam:DeleteRolePermissionsBoundary",
        ]
        # Exactly these three: other setsuna-* roles belong to the stacks.
        Resource = [aws_iam_role.plan.arn, aws_iam_role.apply.arn, aws_iam_role.deploy.arn]
      },
      {
        Sid    = "OIDCProvider"
        Effect = "Deny"
        Action = [
          "iam:DeleteOpenIDConnectProvider", "iam:UpdateOpenIDConnectProviderThumbprint",
          "iam:AddClientIDToOpenIDConnectProvider", "iam:RemoveClientIDFromOpenIDConnectProvider",
        ]
        Resource = "*"
      },
      {
        Sid      = "NoStaticKeys"
        Effect   = "Deny"
        Action   = ["iam:CreateAccessKey", "iam:CreateLoginProfile"]
        Resource = "*"
      },
      {
        Sid    = "StateBucketSettings"
        Effect = "Deny"
        Action = [
          "s3:DeleteBucket", "s3:PutBucketPolicy", "s3:DeleteBucketPolicy",
          "s3:PutBucketVersioning", "s3:PutLifecycleConfiguration",
          "s3:PutBucketPublicAccessBlock", "s3:PutEncryptionConfiguration",
        ]
        Resource = local.state_arn
      },
      {
        Sid      = "StateHistory"
        Effect   = "Deny"
        Action   = ["s3:DeleteObjectVersion"]
        Resource = "${local.state_arn}/*"
      },
      {
        Sid      = "BootstrapState"
        Effect   = "Deny"
        Action   = ["s3:PutObject", "s3:DeleteObject"]
        Resource = "${local.state_arn}/bootstrap.tfstate*"
      },
    ]
  })
}

# ------------------------------------------------------------------ site deploy
# CI's site part (site.yml) on main: upload dist/ (scripts/deploy.sh never deletes)
# and the one knowledge file in the private bucket.

resource "aws_iam_role" "deploy" {
  name                 = "setsuna-site-deploy"
  description          = "GitHub Actions: site upload from main (${var.github_repo})"
  assume_role_policy   = data.aws_iam_policy_document.trust["deploy"].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "deploy" {
  name = "site-upload"
  role = aws_iam_role.deploy.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ListSite"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = "arn:aws:s3:::${var.site_bucket}"
      },
      {
        Sid      = "UploadSite"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = "arn:aws:s3:::${var.site_bucket}/*"
      },
      {
        Sid      = "UploadKnowledge"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = "arn:aws:s3:::${var.data_bucket}/nutrition_knowledge.json"
      },
    ]
  })
}
