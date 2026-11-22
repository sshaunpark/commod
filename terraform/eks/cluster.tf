resource "aws_cloudwatch_log_group" "eks" {
  name              = "/aws/eks/${var.project_name}/cluster"
  retention_in_days = 7
}

resource "aws_eks_cluster" "commod" {
  name     = var.project_name
  role_arn = aws_iam_role.cluster.arn
  version  = var.kubernetes_version

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = false
  }

  upgrade_policy {
    support_type = "STANDARD"
  }

  vpc_config {
    subnet_ids              = aws_subnet.public[*].id
    endpoint_private_access = true
    endpoint_public_access  = true
    public_access_cidrs     = [var.admin_cidr]
  }

  enabled_cluster_log_types = ["api", "audit", "authenticator"]
  depends_on = [
    aws_iam_role_policy_attachment.cluster,
    aws_cloudwatch_log_group.eks,
    aws_route_table_association.public,
  ]
}

resource "aws_eks_access_entry" "admin" {
  cluster_name  = aws_eks_cluster.commod.name
  principal_arn = data.aws_iam_user.admin.arn
  type          = "STANDARD"
}

resource "aws_eks_access_policy_association" "admin" {
  cluster_name  = aws_eks_cluster.commod.name
  principal_arn = aws_eks_access_entry.admin.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"

  access_scope {
    type = "cluster"
  }
}

resource "aws_launch_template" "node" {
  name_prefix = "${var.project_name}-eks-"

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = 20
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  tag_specifications {
    resource_type = "instance"
    tags          = { Name = "${var.project_name}-eks-worker" }
  }
}

resource "aws_eks_node_group" "commod" {
  cluster_name    = aws_eks_cluster.commod.name
  node_group_name = "${var.project_name}-worker"
  node_role_arn   = aws_iam_role.node.arn
  # Keep replacement workers in the same zone as the SQLite disk.
  subnet_ids     = [aws_subnet.public[0].id]
  instance_types = ["t3.medium"]
  ami_type       = "AL2023_x86_64_STANDARD"
  capacity_type  = "ON_DEMAND"

  launch_template {
    id      = aws_launch_template.node.id
    version = aws_launch_template.node.latest_version
  }

  scaling_config {
    desired_size = 3
    min_size     = 3
    max_size     = 3
  }

  update_config {
    max_unavailable = 1
  }

  depends_on = [aws_iam_role_policy_attachment.node, aws_eks_addon.network]
}

data "aws_eks_addon_version" "addon" {
  for_each = toset([
    "vpc-cni", "kube-proxy", "coredns", "eks-pod-identity-agent", "aws-ebs-csi-driver",
  ])
  addon_name         = each.value
  kubernetes_version = var.kubernetes_version
  most_recent        = true
}

resource "aws_eks_addon" "network" {
  for_each                    = toset(["vpc-cni", "kube-proxy"])
  cluster_name                = aws_eks_cluster.commod.name
  addon_name                  = each.value
  addon_version               = data.aws_eks_addon_version.addon[each.value].version
  resolve_conflicts_on_create = "OVERWRITE"
}

resource "aws_eks_addon" "dns" {
  cluster_name                = aws_eks_cluster.commod.name
  addon_name                  = "coredns"
  addon_version               = data.aws_eks_addon_version.addon["coredns"].version
  resolve_conflicts_on_create = "OVERWRITE"
  depends_on                  = [aws_eks_node_group.commod]
}

resource "aws_eks_addon" "pod_identity" {
  cluster_name  = aws_eks_cluster.commod.name
  addon_name    = "eks-pod-identity-agent"
  addon_version = data.aws_eks_addon_version.addon["eks-pod-identity-agent"].version
  depends_on    = [aws_eks_node_group.commod]
}

resource "aws_eks_addon" "ebs" {
  cluster_name  = aws_eks_cluster.commod.name
  addon_name    = "aws-ebs-csi-driver"
  addon_version = data.aws_eks_addon_version.addon["aws-ebs-csi-driver"].version

  pod_identity_association {
    role_arn        = aws_iam_role.pod["ebs"].arn
    service_account = "ebs-csi-controller-sa"
  }

  depends_on = [aws_eks_addon.pod_identity, aws_iam_role_policy_attachment.ebs]
}

resource "aws_eks_pod_identity_association" "seed" {
  cluster_name    = aws_eks_cluster.commod.name
  namespace       = local.namespace
  service_account = local.seed_service_account
  role_arn        = aws_iam_role.pod["seed"].arn
  depends_on      = [aws_eks_addon.pod_identity, aws_iam_role_policy.seed]
}

resource "aws_eks_pod_identity_association" "dash" {
  cluster_name    = aws_eks_cluster.commod.name
  namespace       = local.namespace
  service_account = "dash"
  role_arn        = aws_iam_role.pod["dash"].arn
  depends_on      = [aws_eks_addon.pod_identity, aws_iam_role_policy.dash]
}
