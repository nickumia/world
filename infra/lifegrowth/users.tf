# Who may use the tools beyond the owners (OWNER_EMAILS, from
# var.allowed_emails). One item per invited person, keyed by lowercased
# email; see README_TRACKER.md ("Adding a person") and manage_users.py.
#   { email, name, role: "member", tools: ["nutrition"], sub (set on first
#     sign-in), disabled (optional) }
# The lambda only reads items (and lists them, for checklist sharing) and
# binds `sub`; invites are added by hand.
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
