# Terraform owns the ALB and registers the managed node group's machines.
# NodePort forwards only to a local, ready Dash pod; failed targets are removed
# from routing by the ALB's independent HTTP health checks.
resource "aws_security_group" "dash_lb" {
  name_prefix = "${var.project_name}-dash-lb-"
  vpc_id      = aws_vpc.commod.id
}

resource "aws_vpc_security_group_ingress_rule" "dash_lb" {
  security_group_id = aws_security_group.dash_lb.id
  cidr_ipv4         = var.admin_cidr
  ip_protocol       = "tcp"
  from_port         = 8050
  to_port           = 8050
}

resource "aws_vpc_security_group_egress_rule" "dash_lb" {
  security_group_id            = aws_security_group.dash_lb.id
  referenced_security_group_id = aws_eks_cluster.commod.vpc_config[0].cluster_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = local.dash_node_port
  to_port                      = local.dash_node_port
}

resource "aws_vpc_security_group_ingress_rule" "dash_nodes" {
  security_group_id            = aws_eks_cluster.commod.vpc_config[0].cluster_security_group_id
  referenced_security_group_id = aws_security_group.dash_lb.id
  ip_protocol                  = "tcp"
  from_port                    = local.dash_node_port
  to_port                      = local.dash_node_port
}

resource "aws_lb" "dash" {
  name               = "${var.project_name}-dash"
  load_balancer_type = "application"
  internal           = false
  subnets            = aws_subnet.public[*].id
  security_groups    = [aws_security_group.dash_lb.id]
  idle_timeout       = 120
}

resource "aws_lb_target_group" "dash" {
  name        = "${var.project_name}-dash"
  vpc_id      = aws_vpc.commod.id
  target_type = "instance"
  protocol    = "HTTP"
  port        = local.dash_node_port

  health_check {
    protocol            = "HTTP"
    path                = "/_dash-layout"
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 2
  }
}

resource "aws_autoscaling_attachment" "dash" {
  autoscaling_group_name = aws_eks_node_group.commod.resources[0].autoscaling_groups[0].name
  lb_target_group_arn    = aws_lb_target_group.dash.arn
}

resource "aws_lb_listener" "dash" {
  load_balancer_arn = aws_lb.dash.arn
  port              = 8050
  protocol          = "HTTP"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.dash.arn
  }
}
