resource "aws_ebs_volume" "storage" {
  availability_zone = local.zones[0]
  size              = var.storage_size_gib
  type              = "gp3"
  encrypted         = true
  tags = {
    Name                      = "${var.project_name}-storage"
    "ebs.csi.aws.com/cluster" = "true"
  }

  lifecycle {
    prevent_destroy = true
  }
}
