resource "aws_s3_bucket" "backtests" {
  bucket        = "${var.project_name}-${var.aws_account_id}-${var.aws_region}-backtests"
  force_destroy = false
}

resource "aws_s3_bucket_public_access_block" "backtests" {
  bucket = aws_s3_bucket.backtests.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "backtests" {
  bucket = aws_s3_bucket.backtests.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_versioning" "backtests" {
  bucket = aws_s3_bucket.backtests.id

  versioning_configuration {
    status = "Enabled"
  }
}
