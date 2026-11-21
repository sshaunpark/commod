"""Check credential handling when launching project Terraform commands."""

from types import SimpleNamespace

import pytest

from terraform import run as terraform


def test_dotenv_key_is_passed_only_in_child_environment(tmp_path, monkeypatch, capsys):
    key = "test-only-${literal}-credential"
    (tmp_path / ".env").write_text(f"EIA_API_KEY='{key}'\nUNRELATED=unused\n")
    monkeypatch.setattr(terraform, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(terraform.shutil, "which", lambda name: "/tools/terraform")
    monkeypatch.setenv("TF_VAR_eia_api_key", "stale-placeholder")
    monkeypatch.setenv("AWS_PROFILE", "commod")
    original_environment = terraform.os.environ.copy()

    def run(command, *, cwd, env):
        assert command == [
            "/tools/terraform", "-chdir=terraform/app", "plan",
            "-detailed-exitcode", "-out=/tmp/example.tfplan",
        ]
        assert key not in " ".join(command)
        assert cwd == tmp_path
        assert env["TF_VAR_eia_api_key"] == key
        assert env["AWS_PROFILE"] == "commod"
        assert "UNRELATED" not in env
        return SimpleNamespace(returncode=2)

    monkeypatch.setattr(terraform.subprocess, "run", run)
    assert terraform.main(["plan", "-detailed-exitcode", "-out=/tmp/example.tfplan"]) == 2
    assert terraform.os.environ == original_environment
    captured = capsys.readouterr()
    assert key not in captured.out + captured.err


@pytest.mark.parametrize("contents", [None, "", "EIA_API_KEY=\n", "EIA_API_KEY=REPLACE_WITH_API_KEY\n"])
def test_missing_or_placeholder_key_stops_before_terraform(tmp_path, monkeypatch, contents):
    if contents is not None:
        (tmp_path / ".env").write_text(contents)
    monkeypatch.setattr(terraform, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(terraform.shutil, "which", lambda name: "/tools/terraform")
    monkeypatch.setattr(terraform.subprocess, "run", lambda *args, **kwargs: pytest.fail("Do not launch Terraform without the key"))
    with pytest.raises(SystemExit) as error:
        terraform.main(["apply", "/tmp/example.tfplan"])
    assert error.value.code == 2


def test_apply_passes_the_saved_plan_and_propagates_failure(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("EIA_API_KEY=test-only-credential\n")
    monkeypatch.setattr(terraform, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(terraform.shutil, "which", lambda name: "/tools/terraform")

    def run(command, **kwargs):
        assert command[-2:] == ["apply", "/tmp/example.tfplan"]
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(terraform.subprocess, "run", run)
    assert terraform.main(["apply", "/tmp/example.tfplan"]) == 1
