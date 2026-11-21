resource "aws_secretsmanager_secret" "eia_api_key" {
  name                    = "${var.project_name}/eia/api_key"
  description             = "API key for EIA data ingestion."
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "eia_api_key" {
  secret_id                = aws_secretsmanager_secret.eia_api_key.id
  secret_string_wo         = var.eia_api_key
  secret_string_wo_version = var.eia_api_key_version
}
