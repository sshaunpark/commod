"""Plan or apply an EKS shutdown while retaining the application data disk."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def managed_resources(stack):
    path = PROJECT_ROOT / "terraform" / stack / "terraform.tfstate"
    if not path.exists():
        if stack == "dash":
            return []
        raise ValueError("The original terraform/eks/terraform.tfstate is required.")
    return [resource for resource in json.loads(path.read_text()).get("resources", [])
            if resource["mode"] == "managed"]


def check_plan(plan, stack):
    """Reject creates, updates, disk deletion, or operations outside this stack."""
    for resource in plan.get("resource_changes", []):
        if resource["mode"] != "managed":
            continue
        actions = resource["change"]["actions"]
        if actions == ["no-op"]:
            continue
        prefix = "kubernetes_" if stack == "dash" else "aws_"
        if (actions != ["delete"] or resource["type"] == "aws_ebs_volume"
                or not resource["type"].startswith(prefix)):
            raise ValueError(f"Refusing unexpected shutdown action: {resource['address']} {actions}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "apply"))
    args = parser.parse_args(argv)
    executable = shutil.which("terraform")
    if executable is None:
        local = Path.home() / ".local/bin/terraform"
        executable = str(local) if local.is_file() else None
    if executable is None:
        parser.error("Terraform must be installed on PATH or in ~/.local/bin.")

    environment = os.environ.copy()
    directory = PROJECT_ROOT / "tmp" / "terraform-shutdown"
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / "pending.json"

    def run(stack, *arguments, capture=False):
        return subprocess.run(
            [executable, f"-chdir=terraform/{stack}", *map(str, arguments)],
            cwd=PROJECT_ROOT, env=environment, check=True, text=True,
            stdout=subprocess.PIPE if capture else None,
        )

    def verify(stack):
        result = run(stack, "show", "-json", directory / f"{stack}.tfplan", capture=True)
        check_plan(json.loads(result.stdout), stack)

    try:
        if args.command == "apply":
            if not manifest.exists():
                raise ValueError("Run shutdown.py plan successfully before applying.")
            stacks = json.loads(manifest.read_text())
            if stacks not in ([], ["dash"], ["eks"], ["dash", "eks"]):
                raise ValueError("Invalid shutdown plan list; generate fresh plans.")
            for stack in ("dash", "eks"):
                if stack not in stacks and any(resource["type"] != "aws_ebs_volume"
                                                for resource in managed_resources(stack)):
                    raise ValueError("Deployment state changed; generate fresh shutdown plans.")
            for stack in stacks:
                verify(stack)
            for index, stack in enumerate(stacks):
                run(stack, "apply", "-input=false", directory / f"{stack}.tfplan")
                manifest.write_text(json.dumps(stacks[index + 1:]))
            print("Shutdown complete. The data disk, ECR repository, and API secret are retained.")
            return 0

        manifest.unlink(missing_ok=True)
        for stack in ("dash", "eks"):
            (directory / f"{stack}.tfplan").unlink(missing_ok=True)
        resources = {stack: managed_resources(stack) for stack in ("dash", "eks")}
        stacks = []
        for stack in ("dash", "eks"):
            targets = [resource for resource in resources[stack] if resource["type"] != "aws_ebs_volume"]
            if not targets:
                continue
            plan = directory / f"{stack}.tfplan"
            arguments = ["plan", "-destroy", "-input=false", f"-out={plan}"]
            if stack == "dash":
                source = PROJECT_ROOT / "terraform/dash/storage.tf"
                original = source.read_text()
                if original.count("prevent_destroy = true") != 2 or '"Retain"' not in original:
                    raise ValueError("The Kubernetes storage protections changed; review shutdown.py first.")
                try:
                    # Only Kubernetes metadata can be destroyed. Restore its
                    # source protections even if planning fails or is interrupted.
                    source.write_text(original.replace("prevent_destroy = true", "prevent_destroy = false"))
                    run(stack, *arguments)
                finally:
                    source.write_text(original)
            else:
                # A targeted destroy retains the independently managed disk.
                # admin_cidr is required by the configuration but unused here.
                cidr = "127.0.0.1/32"
                for resource in targets:
                    if resource["type"] == "aws_eks_cluster":
                        cidr = resource["instances"][0]["attributes"]["vpc_config"][0]["public_access_cidrs"][0]
                arguments.append(f"-var=admin_cidr={cidr}")
                arguments.extend(f"-target={resource['type']}.{resource['name']}" for resource in targets)
                run(stack, *arguments)
            verify(stack)
            stacks.append(stack)
        manifest.write_text(json.dumps(stacks))
        if stacks:
            print("Shutdown plans saved. Review the output, then run shutdown.py apply.")
        else:
            print("No cluster or Dash resources remain in local state; no shutdown is needed.")
        return 0
    except subprocess.CalledProcessError as error:
        return error.returncode
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
