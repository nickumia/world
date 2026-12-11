output "state_bucket" {
  value = aws_s3_bucket.state.bucket
}

output "roles" {
  description = "CI builds these ARNs from the AWS_ACCOUNT_ID secret; listed here to check."
  value = {
    plan   = aws_iam_role.plan.name
    apply  = aws_iam_role.apply.name
    deploy = aws_iam_role.deploy.name
  }
}
