data "aws_availability_zones" "available" {
  state = "available"

  filter {
    name   = "zone-type"
    values = ["availability-zone"]
  }
}

locals {
  zones = slice(sort(data.aws_availability_zones.available.names), 0, 2)
}

resource "aws_vpc" "commod" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "${var.project_name}-eks" }
}

resource "aws_internet_gateway" "commod" {
  vpc_id = aws_vpc.commod.id
  tags   = { Name = "${var.project_name}-eks" }
}

# Public subnets give the worker outbound access without a NAT gateway.
# No SSH or public application port is opened on the worker.
resource "aws_subnet" "public" {
  count                   = 2
  vpc_id                  = aws_vpc.commod.id
  cidr_block              = cidrsubnet(aws_vpc.commod.cidr_block, 8, count.index)
  availability_zone       = local.zones[count.index]
  map_public_ip_on_launch = true
  tags                    = { Name = "${var.project_name}-eks-${local.zones[count.index]}" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.commod.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.commod.id
  }

  tags = { Name = "${var.project_name}-eks-public" }
}

resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}
