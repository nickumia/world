# Who may use the tools beyond the owners (OWNER_EMAILS, from
# var.allowed_emails). One item per invited person, keyed by lowercased
# email; see PEOPLE.md and manage_users.py.
#   { email, name, role: "member", tools: ["nutrition"], sub (set on first
#     sign-in), disabled (optional), last_used_at }
# The lambda only reads items (and lists them, for checklist sharing), binds
# `sub` and saves `last_used_at`; invites are added by hand. Two kinds of item
# aren't invites and give no access: an owner's, with only last_used_at, and
# one per tool ("tool:nutrition") with its call counts for /requests.
resource "aws_dynamodb_table" "users" {
  name         = "life-tracker-users"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "email"

  attribute {
    name = "email"
    type = "S"
  }

  # false = the AWS-owned key (free), not "unencrypted".
  server_side_encryption {
    enabled = false
  }

  point_in_time_recovery {
    enabled = true
  }

  # Everyone's invites live here: AWS refuses to delete the table while this
  # is on, and Terraform refuses to plan a delete or a replacement. Turn both
  # off in a PR of their own if the table ever really has to go.
  deletion_protection_enabled = true

  lifecycle {
    prevent_destroy = true
  }

  tags = {
    Environment = var.environment
    Project     = "Life Tracker MVP"
  }
}

resource "aws_iam_role_policy" "life_tracker_users" {
  name = "life_tracker_users"
  role = aws_iam_role.life_tracker_lambda_role.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        # Scan: the checklist lists who else uses it, to share items with.
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Scan"]
        Resource = aws_dynamodb_table.users.arn
      },
    ]
  })
}
