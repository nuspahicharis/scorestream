resource "aws_ecr_repository" "app" {
  name                 = "${local.name}/betting"
  image_tag_mutability = "MUTABLE"
  force_delete         = true # demo only: lets destroy remove a repo that still has images

  image_scanning_configuration {
    scan_on_push = true
  }
}