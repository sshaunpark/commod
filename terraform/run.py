"""Run project Terraform plans and applies using the local EIA credential."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess

from dotenv import dotenv_values


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "apply"))
    parser.add_argument("terraform_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    executable = shutil.which("terraform")
    if executable is None:
        local = Path.home() / ".local/bin/terraform"
        if local.is_file():
            executable = str(local)
    if executable is None:
        parser.error("Terraform must be installed and available on PATH or in ~/.local/bin.")

    try:
        values = dotenv_values(PROJECT_ROOT / ".env", interpolate=False)
    except OSError:
        parser.error("Could not read the repository's local .env file.")
    key = values.get("EIA_API_KEY")
    if not isinstance(key, str) or not key.strip() or key == "REPLACE_WITH_API_KEY":
        parser.error("Set EIA_API_KEY in the repository's local .env file.")

    environment = os.environ.copy()
    environment["TF_VAR_eia_api_key"] = key
    command = [
        executable, "-chdir=terraform/app", args.command, *args.terraform_args,
    ]
    return subprocess.run(command, cwd=PROJECT_ROOT, env=environment).returncode


if __name__ == "__main__":
    raise SystemExit(main())
