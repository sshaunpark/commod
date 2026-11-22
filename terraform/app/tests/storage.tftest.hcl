mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
}

variables {
  eia_api_key = "terraform-test-placeholder"
}

run "private_backtest_storage" {
  command = plan

  assert {
    condition = (
      aws_s3_bucket_public_access_block.backtests.block_public_acls
      && aws_s3_bucket_public_access_block.backtests.block_public_policy
      && aws_s3_bucket_public_access_block.backtests.ignore_public_acls
      && aws_s3_bucket_public_access_block.backtests.restrict_public_buckets
    )
    error_message = "Backtest storage must block public access."
  }

  assert {
    condition     = aws_s3_bucket_versioning.backtests.versioning_configuration[0].status == "Enabled"
    error_message = "Backtest storage must retain object versions."
  }

  assert {
    condition     = !aws_s3_bucket.backtests.force_destroy
    error_message = "Destroy must not silently empty the artifact bucket."
  }
}
