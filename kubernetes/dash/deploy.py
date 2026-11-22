"""Deploy Dash with kubectl; read AWS infrastructure settings from Terraform outputs."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

import boto3
import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BASE = Path(__file__).resolve().parent / "base"
GENERATED = PROJECT_ROOT / "tmp" / "dash"


def run(*command, capture=False):
    return subprocess.run(
        list(map(str, command)), cwd=PROJECT_ROOT, check=True, text=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def infrastructure():
    outputs = json.loads(run("terraform", "-chdir=terraform/eks", "output", "-json", capture=True))
    return {name: output["value"] for name, output in outputs.items()}


def check_handoff():
    state = PROJECT_ROOT / "terraform/dash/terraform.tfstate"
    if state.exists() and any(r["mode"] == "managed" for r in json.loads(state.read_text())["resources"]):
        raise ValueError("First complete the one-time handoff in terraform/dash/README.md.")


def latest_image(settings):
    client = boto3.client("ecr", region_name=settings["aws_region"])
    images = [image for page in client.get_paginator("describe_images").paginate(
        repositoryName=settings["project_name"], filter={"tagStatus": "TAGGED"},
    ) for image in page["imageDetails"]]
    digest = max(images, key=lambda image: image["imagePushedAt"])["imageDigest"]
    return (f'{settings["aws_account_id"]}.dkr.ecr.{settings["aws_region"]}.amazonaws.com/'
            f'{settings["project_name"]}@{digest}')


def overlay(phase, settings, image, snapshot_id=None):
    """Write a Kustomize overlay. No AWS or Kubernetes changes happen here."""
    directory = GENERATED / phase
    directory.mkdir(parents=True, exist_ok=True)
    config = {
        "apiVersion": "kustomize.config.k8s.io/v1beta1", "kind": "Kustomization",
        "resources": [os.path.relpath(BASE / phase, directory)],
        "namespace": settings["namespace"],
    }
    patches = []
    if phase == "storage":
        volume_name = f'{settings["project_name"]}-storage'
        size = f'{settings["storage_size_gib"]}Gi'
        patches = [
            {"apiVersion": "v1", "kind": "PersistentVolume", "metadata": {"name": "commod-storage"},
             "spec": {"capacity": {"storage": size},
                      "claimRef": {"namespace": settings["namespace"]},
                      "csi": {"volumeHandle": settings["storage_volume_id"]},
                      "nodeAffinity": {"required": {"nodeSelectorTerms": [{"matchExpressions": [{
                          "key": "topology.kubernetes.io/zone", "operator": "In",
                          "values": [settings["storage_zone"]],
                      }]}]}}}},
            {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": "storage"},
             "spec": {"volumeName": volume_name, "resources": {"requests": {"storage": size}}}},
        ]
        # Names are also used by IAM Pod Identity associations defined in Terraform.
        config["patches"] = [
            {"target": {"kind": "PersistentVolume", "name": "commod-storage"},
             "patch": json.dumps([{"op": "replace", "path": "/metadata/name", "value": volume_name}])},
            {"target": {"kind": "ServiceAccount", "name": "commod-storage-seed"},
             "patch": json.dumps([{"op": "replace", "path": "/metadata/name", "value": settings["seed_service_account"]}])},
        ]
    else:
        name, digest = image.split("@")
        config["images"] = [{"name": "commod", "newName": name, "digest": digest}]
        bucket = settings["backtest_storage_root"].removeprefix("s3://")
        if phase == "seed":
            patches = [{
                "apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": "storage-seed"},
                "spec": {"template": {"spec": {
                    "serviceAccountName": settings["seed_service_account"],
                    "initContainers": [{"name": "read-eia-key", "env": [
                        {"name": "EIA_SECRET_ARN", "value": settings["eia_api_key_secret_arn"]},
                        {"name": "AWS_REGION", "value": settings["aws_region"]},
                    ]}],
                    "containers": [{"name": "scrape", "env": [{"name": "SNAPSHOT_BUCKET", "value": bucket}]}],
                }}},
            }]
        else:
            patches = [{
                "apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "dash"},
                "spec": {"template": {"spec": {
                    "initContainers": [{"name": "read-database-snapshot", "env": [
                        {"name": "SNAPSHOT_BUCKET", "value": bucket},
                        {"name": "SNAPSHOT_KEY", "value": f"dash/database/{snapshot_id}.db"},
                    ]}],
                    "containers": [{"name": "dash", "env": [
                        {"name": "BACKTEST_STORAGE_ROOT", "value": settings["backtest_storage_root"]},
                    ]}],
                }}},
            }, {
                "apiVersion": "v1", "kind": "Service", "metadata": {"name": "dash"},
                "spec": {"ports": [{"port": 8050, "nodePort": settings["dash_node_port"]}]},
            }]
    config.setdefault("patches", [])[:0] = [{"patch": yaml.safe_dump(patch)} for patch in patches]
    (directory / "kustomization.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
    return directory


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", help="ECR image URI pinned with @sha256:...; default: newest published image")
    parser.add_argument("--refresh-data", action="store_true", help="Run a new seed Job before updating Dash")
    parser.add_argument("--render-only", action="store_true", help="Render YAML without changing the cluster or kubeconfig")
    parser.add_argument("--snapshot-id", help="Existing seed Job UID, required with --render-only")
    args = parser.parse_args(argv)
    if args.render_only and (not args.snapshot_id or args.refresh_data):
        parser.error("--render-only requires --snapshot-id and cannot use --refresh-data")
    if not args.render_only:
        check_handoff()
    settings = infrastructure()
    image = args.image or latest_image(settings)
    if not re.fullmatch(r"[^@\s]+@sha256:[0-9a-f]{64}", image):
        parser.error("--image must be a registry image pinned with @sha256:<64 hexadecimal characters>")
    print(f"Image: {image}", flush=True)
    namespace = settings["namespace"]
    context = (f'arn:aws:eks:{settings["aws_region"]}:{settings["aws_account_id"]}:'
               f'cluster/{settings["cluster_name"]}')

    def kubectl(*arguments, capture=False):
        return run("kubectl", "--context", context, "--namespace", namespace, *arguments, capture=capture)

    def render(phase, snapshot_id=None):
        directory = overlay(phase, settings, image, snapshot_id)
        manifest = GENERATED / f"{phase}.yaml"
        manifest.write_text(run("kubectl", "kustomize", directory, capture=True))
        return manifest

    storage = render("storage")
    seed = render("seed")
    if args.render_only:
        render("dash", args.snapshot_id)
        print(f"Rendered YAML: {GENERATED}")
        return 0

    run("aws", "eks", "update-kubeconfig", "--name", settings["cluster_name"], "--region", settings["aws_region"])
    kubectl("apply", "-f", storage)
    if args.refresh_data:
        kubectl("delete", "job/storage-seed", "--ignore-not-found", "--cascade=foreground", "--wait=true")
    job = kubectl("get", "job/storage-seed", "--ignore-not-found", "-o", "json", capture=True)
    if not job.strip():
        kubectl("apply", "-f", seed)
    # Reuse an existing Job and its snapshot for ordinary image releases.
    kubectl("wait", "--for=condition=complete", "--timeout=20m", "job/storage-seed")
    job = json.loads(kubectl("get", "job/storage-seed", "-o", "json", capture=True))
    manifest = render("dash", job["metadata"]["uid"])
    kubectl("apply", "-f", manifest)
    kubectl("rollout", "status", "deployment/dash", "--timeout=10m")
    print(f'Dash: http://{settings["dash_hostname"]}:8050')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
