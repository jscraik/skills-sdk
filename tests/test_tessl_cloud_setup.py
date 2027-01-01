"""Exercise Tessl worker preparation and project routing with isolated fixtures."""

import base64
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import check_tessl_loop_project as preflight

HOOK = Path(__file__).resolve().parents[1] / ".tessl/cloud-launch-setup.sh"


def _executable(directory: Path, name: str, body: str) -> None:
    path = directory / name
    path.write_text("#!/bin/bash\nset -eu\n" + body, encoding="utf-8")
    path.chmod(0o755)


_TAR_STUB = """printf 'extract\n' >> "$PROOF_LOG"
while [[ "$1" != -C ]]; do shift; done
shift
mkdir -p "$1/mise/bin"
cat > "$1/mise/bin/mise" <<'MISE'
#!/bin/bash
set -eu
[[ -z "${GH_TOKEN+x}" && -z "${GITHUB_TOKEN+x}" && -z "${GITHUB_PERSONAL_ACCESS_TOKEN+x}" ]]
[[ -z "${SDK_TESSL_SIGNING_KEY_B64+x}" ]]
[[ "$MISE_TRUSTED_CONFIG_PATHS" == "$PWD/.mise.toml" ]]
[[ "$MISE_CEILING_PATHS" == "$(cd "$PWD/.." && pwd -P)" ]]
[[ "$MISE_CONFIG_DIR" == "$FIXTURE_TMP"/scratch.*/config ]]
[[ "$MISE_SYSTEM_CONFIG_DIR" == "$FIXTURE_TMP"/scratch.*/system-config ]]
[[ "$MISE_GLOBAL_CONFIG_FILE" == "$FIXTURE_TMP"/scratch.*/global.toml ]]
[[ "$MISE_SYSTEM_CONFIG_FILE" == "$FIXTURE_TMP"/scratch.*/system.toml ]]
[[ -f "$MISE_GLOBAL_CONFIG_FILE" && ! -s "$MISE_GLOBAL_CONFIG_FILE" ]]
[[ -f "$MISE_SYSTEM_CONFIG_FILE" && ! -s "$MISE_SYSTEM_CONFIG_FILE" ]]
mkdir -p "${MISE_STATE_DIR:-$HOME/.local/state/mise}/trusted-configs"
printf 'trust\n' > "${MISE_STATE_DIR:-$HOME/.local/state/mise}/trusted-configs/preparation"
printf '%s\n' "$*" >> "$PROOF_LOG"
[[ "${FAIL_SYNC:-0}" != 1 || "$*" != 'exec -- uv sync --frozen --extra images' ]]
MISE
chmod 755 "$1/mise/bin/mise"
"""


def _prepare_checkout(checkout: Path, home: Path, tools: Path) -> None:
    for directory in (checkout / "scripts", home, tools):
        directory.mkdir(parents=True)
    (checkout / ".mise.toml").write_text('[tools]\npython = "3.12"\n', encoding="utf-8")
    (checkout / "uv.lock").write_text("synthetic lock\n", encoding="utf-8")
    (checkout / "scripts/circleci-mise-bootstrap.sh").write_text(
        'printf "bootstrap\\n" >> "$PROOF_LOG"\nexit "${BOOTSTRAP_EXIT:-0}"\n', encoding="utf-8"
    )
    (checkout / ".tessl").mkdir()
    (checkout / "scripts/publisher-preflight.sh").write_text(
        'printf "publisher-preflight\\n" >> "$PROOF_LOG"\nexit "${PR_CREATE_EXIT:-0}"\n', encoding="utf-8"
    )


def _link_tools(directory: Path, names: tuple[str, ...]) -> None:
    for name in names:
        target = shutil.which(name)
        assert target is not None
        (directory / name).symlink_to(target)


def _prepare_tools(tools: Path) -> None:
    _link_tools(tools, ("bash", "mkdir", "install", "rm", "cat", "chmod"))
    _executable(tools, "uname", 'case "$1" in -s) echo "${FIXTURE_OS:-Linux}";; -m) echo x86_64;; esac\n')
    _executable(tools, "mktemp", f'exec "{shutil.which("mktemp")}" -d "$FIXTURE_TMP/scratch.XXXXXXXX"\n')
    _executable(tools, "tar", _TAR_STUB)


@pytest.fixture
def worker(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    checkout, home, tools = (tmp_path / name for name in ("checkout", "home", "tools"))
    _prepare_checkout(checkout, home, tools)
    _prepare_tools(tools)
    environment = {
        "HOME": str(home),
        "PATH": str(tools),
        "FIXTURE_TMP": str(tmp_path),
        "PROOF_LOG": str(tmp_path / "commands"),
        "GH_TOKEN": "synthetic-sentinel",
        "GITHUB_TOKEN": "synthetic-sentinel",
        "GITHUB_PERSONAL_ACCESS_TOKEN": "synthetic-sentinel",
    }
    return checkout, home, environment


def _run(worker: tuple[Path, Path, dict[str, str]]) -> subprocess.CompletedProcess[str]:
    checkout, _, environment = worker
    return subprocess.run(
        ["/bin/bash", str(HOOK)], cwd=checkout, env=environment, capture_output=True, text=True, check=False
    )


def test_repeated_setup_preserves_inputs_and_scopes_environment(worker: tuple[Path, Path, dict[str, str]]) -> None:
    checkout, home, environment = worker
    original_environment = environment.copy()
    _write_existing_settings(home)
    lock_before = (checkout / "uv.lock").read_bytes()
    for _ in range(2):
        result = _run(worker)
        assert result.returncode == 0, result.stderr
        assert "validation has not run" in result.stdout
    assert environment == original_environment
    assert (checkout / "uv.lock").read_bytes() == lock_before
    _assert_existing_settings(home)
    _assert_repeated_setup_commands(environment)


def _write_existing_settings(home: Path) -> None:
    (home / "existing-setting").write_bytes(b"preserve existing settings")
    caller_state = home / ".local/state/mise"
    caller_state.mkdir(parents=True)
    (caller_state / "existing-trust").write_bytes(b"caller-owned trust")


def _assert_existing_settings(home: Path) -> None:
    assert (home / "existing-setting").read_bytes() == b"preserve existing settings"
    assert (home / ".local/bin/mise").is_file()
    assert not (home / ".config").exists()
    trust = home / ".local/state/mise/existing-trust"
    assert list(trust.parent.iterdir()) == [trust]
    assert trust.read_bytes() == b"caller-owned trust"


def _assert_repeated_setup_commands(environment: dict[str, str]) -> None:
    expected = [
        "bootstrap",
        "extract",
        "install python uv ruff vale",
        "exec -- uv sync --frozen --extra images",
        "exec -- python --version",
        "exec -- uv --version",
    ]
    assert Path(environment["PROOF_LOG"]).read_text(encoding="utf-8").splitlines() == expected * 2
    assert not list(Path(environment["FIXTURE_TMP"]).glob("scratch.*"))


def test_unsupported_platform_stops_before_bootstrap(worker: tuple[Path, Path, dict[str, str]]) -> None:
    worker[2]["FIXTURE_OS"] = "Darwin"
    result = _run(worker)
    assert result.returncode != 0
    assert "requires Linux x86_64" in result.stderr
    assert not Path(worker[2]["PROOF_LOG"]).exists()


@pytest.mark.parametrize("missing", [".mise.toml", "uv.lock", "scripts/circleci-mise-bootstrap.sh"])
def test_missing_input_stops_before_bootstrap(worker: tuple[Path, Path, dict[str, str]], missing: str) -> None:
    (worker[0] / missing).unlink()
    assert _run(worker).returncode != 0
    assert not Path(worker[2]["PROOF_LOG"]).exists()


def test_failed_bootstrap_stops_before_install(worker: tuple[Path, Path, dict[str, str]]) -> None:
    worker[2]["BOOTSTRAP_EXIT"] = "7"
    assert _run(worker).returncode == 7
    assert Path(worker[2]["PROOF_LOG"]).read_text(encoding="utf-8") == "bootstrap\n"
    assert not (worker[1] / ".local").exists()


def test_failed_sync_stops_and_cleans_scratch(worker: tuple[Path, Path, dict[str, str]]) -> None:
    worker[2]["FAIL_SYNC"] = "1"
    result = _run(worker)
    assert result.returncode != 0
    assert "completed" not in result.stdout
    commands = Path(worker[2]["PROOF_LOG"]).read_text(encoding="utf-8")
    assert "exec -- python --version" not in commands
    assert not (worker[1] / ".local/state/mise").exists()
    assert not list(Path(worker[2]["FIXTURE_TMP"]).glob("scratch.*"))


def test_setup_excludes_parent_and_worker_configs(worker: tuple[Path, Path, dict[str, str]]) -> None:
    checkout, home, environment = worker
    parent_config = checkout.parent / ".mise.toml"
    global_config = home / ".config/mise/config.toml"
    system_config = checkout.parent / "system/config.toml"
    for path in (parent_config, global_config, system_config):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("invalid unrelated configuration", encoding="utf-8")
    environment["MISE_GLOBAL_CONFIG_FILE"] = str(global_config)
    environment["MISE_SYSTEM_CONFIG_FILE"] = str(system_config)
    result = _run(worker)
    assert result.returncode == 0, result.stderr
    for path in (parent_config, global_config, system_config):
        assert path.read_text(encoding="utf-8") == "invalid unrelated configuration"


_GIT_SIGNER_STUB = """case "$1" in
config)
  [[ "$*" == 'config --bool --get commit.gpgsign' ]]
  [[ "$FIXTURE_SIGNER" != missing ]]
  printf 'true\n'
  ;;
hash-object)
  [[ "$GIT_OBJECT_DIRECTORY" == "$FIXTURE_TMP"/scratch.*/signing-objects ]]
  [[ -d "$GIT_OBJECT_DIRECTORY" ]]
  printf 'fixture-tree\n'
  ;;
commit-tree)
  [[ "$GIT_OBJECT_DIRECTORY" == "$FIXTURE_TMP"/scratch.*/signing-objects ]]
  [[ "$*" == 'commit-tree -S fixture-tree' ]]
  IFS= read -r message
  [[ "$message" == 'SDK Tessl signing preflight' ]]
  printf 'signed-probe\n' >> "$PROOF_LOG"
  [[ "$FIXTURE_SIGNER" == working ]]
  ;;
*) exit 90 ;;
esac
"""


@pytest.mark.parametrize("mode", ["missing", "unavailable", "working"])
def test_signed_pr_worker_checks_native_signing_before_bootstrap(
    worker: tuple[Path, Path, dict[str, str]], mode: str
) -> None:
    checkout, _, environment = worker
    environment["SDK_TESSL_REQUIRE_SIGNED_PR"] = "1"
    environment["FIXTURE_SIGNER"] = mode
    _executable(checkout.parent / "tools", "git", _GIT_SIGNER_STUB)
    result = _run(worker)
    _assert_native_signing(result, Path(environment["PROOF_LOG"]), mode)
    assert not list(checkout.parent.glob("scratch.*"))


def _assert_native_signing(result: subprocess.CompletedProcess[str], commands: Path, mode: str) -> None:
    if mode == "working":
        assert result.returncode == 0, result.stderr
        assert commands.read_text(encoding="utf-8").splitlines()[:3] == [
            "signed-probe",
            "publisher-preflight",
            "bootstrap",
        ]
        return
    assert result.returncode == 1
    assert "requires a working native Git signer" in result.stderr
    completed = commands.read_text(encoding="utf-8").splitlines() if commands.exists() else []
    assert not {"publisher-preflight", "bootstrap"}.intersection(completed)


def test_failed_publisher_preflight_stops_signed_worker(worker: tuple[Path, Path, dict[str, str]]) -> None:
    checkout, _, environment = worker
    environment.update(SDK_TESSL_REQUIRE_SIGNED_PR="1", FIXTURE_SIGNER="working", PR_CREATE_EXIT="8")
    _executable(checkout.parent / "tools", "git", _GIT_SIGNER_STUB)
    result = _run(worker)
    assert result.returncode == 8, result.stderr
    commands = Path(environment["PROOF_LOG"]).read_text(encoding="utf-8").splitlines()
    assert commands == ["signed-probe", "publisher-preflight"]
    assert not list(checkout.parent.glob("scratch.*"))


@pytest.mark.parametrize("failure", [None, "signing", "sync"])
def test_worker_provisions_dedicated_ssh_signer_without_leaking_into_checkout(
    worker: tuple[Path, Path, dict[str, str]], failure: str | None
) -> None:
    checkout, _, environment = worker
    key = _prepare_ssh_signer(checkout, environment)
    config = checkout / ".git/config"
    original_config = config.read_bytes()
    _set_signer_environment(environment, key, failure)
    result = _run(worker)
    if failure:
        _assert_signing_retry(worker, result, original_config, failure)
    else:
        _assert_dedicated_signer(checkout, key, environment, result)


def _prepare_ssh_signer(checkout: Path, environment: dict[str, str]) -> Path:
    _link_tools(checkout.parent / "tools", ("git", "ssh-keygen", "base64"))
    environment["GIT_CONFIG_NOSYSTEM"] = "1"
    environment["GIT_CONFIG_GLOBAL"] = "/dev/null"
    key = checkout.parent / "fixture-key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], env=environment, check=True)
    subprocess.run(["git", "init", "-q"], cwd=checkout, env=environment, check=True)
    _configure_original_signer(checkout, key, environment)
    return key


def _configure_original_signer(checkout: Path, key: Path, environment: dict[str, str]) -> None:
    settings = {
        "user.name": "Original signer",
        "user.email": "original@example.test",
        "user.signingkey": str(key),
        "gpg.format": "ssh",
        "gpg.ssh.program": "ssh-keygen",
        "commit.gpgsign": "true",
    }
    for setting, value in settings.items():
        subprocess.run(["git", "config", "--local", setting, value], cwd=checkout, env=environment, check=True)


def _set_signer_environment(environment: dict[str, str], key: Path, failure: str | None) -> None:
    if failure == "sync":
        environment["FAIL_SYNC"] = "1"
    environment["SDK_TESSL_REQUIRE_SIGNED_PR"] = "1"
    key_bytes = b"invalid synthetic key" if failure == "signing" else key.read_bytes()
    environment["SDK_TESSL_SIGNING_KEY_B64"] = base64.b64encode(key_bytes).decode("ascii")
    environment["SDK_TESSL_SIGNING_NAME"] = "Fixture signer"
    environment["SDK_TESSL_SIGNING_EMAIL"] = "fixture@example.test"


def _assert_signing_retry(
    worker: tuple[Path, Path, dict[str, str]], result: subprocess.CompletedProcess[str], original: bytes, failure: str
) -> None:
    checkout, _, environment = worker
    config = checkout / ".git/config"
    assert result.returncode == 1, result.stderr
    assert Path(environment["PROOF_LOG"]).exists() == (failure == "sync")
    assert not list(checkout.parent.glob("scratch.*"))
    assert config.read_bytes() == original
    environment.pop("SDK_TESSL_SIGNING_KEY_B64")
    environment.pop("FAIL_SYNC", None)
    retry = _run(worker)
    assert retry.returncode == 0, retry.stderr
    assert config.read_bytes() == original


def _assert_dedicated_signer(
    checkout: Path, key: Path, environment: dict[str, str], result: subprocess.CompletedProcess[str]
) -> None:
    assert result.returncode == 0, result.stderr
    configured_key = Path(
        subprocess.check_output(
            ["git", "config", "--get", "user.signingkey"], cwd=checkout, env=environment, text=True
        ).strip()
    )
    assert not configured_key.is_relative_to(checkout)
    assert configured_key != key
    assert configured_key.read_bytes() == key.read_bytes()
    assert configured_key.stat().st_mode & 0o777 == 0o600
    assert sorted(path.name for path in (checkout / ".git/objects").iterdir()) == ["info", "pack"]
    assert environment["SDK_TESSL_SIGNING_KEY_B64"] not in result.stdout + result.stderr


def test_supplied_signer_requires_explicit_signed_delivery_mode(worker: tuple[Path, Path, dict[str, str]]) -> None:
    worker[2]["SDK_TESSL_SIGNING_KEY_B64"] = "synthetic-sentinel"
    result = _run(worker)

    assert result.returncode == 1
    assert "and 1 when supplying a key" in result.stderr
    assert "synthetic-sentinel" not in result.stdout + result.stderr
    assert not Path(worker[2]["PROOF_LOG"]).exists()


@pytest.mark.parametrize("nested", [True, False])
@pytest.mark.parametrize(
    ("project_ids", "exit_code"),
    [
        (("lab-workspace", "lab-project"), 0),
        (("personal-workspace", "personal-project"), 1),
        (("lab-workspace", "unrelated-project"), 1),
        (("", ""), 1),
    ],
)
def test_tessl_loop_checks_committed_project_identity(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    project_ids: tuple[str, str],
    exit_code: int,
    nested: bool,
) -> None:
    _stub_loop_commands(monkeypatch, _loop_command_responses(project_ids, nested))
    monkeypatch.setattr(preflight.sys, "argv", ["check-tessl-loop", "--revision", "origin/main", "--loop", "intake"])
    assert preflight.main() == exit_code
    _assert_loop_diagnostics(capsys, exit_code)


def _stub_loop_commands(monkeypatch: pytest.MonkeyPatch, responses: dict[tuple[str, ...], str]) -> None:
    def read_command(command: tuple[str, ...] | list[str], *, text: bool) -> str:
        assert text
        return responses[tuple(command)]

    monkeypatch.setattr(preflight.subprocess, "check_output", read_command)


def _loop_command_responses(project_ids: tuple[str, str], nested: bool) -> dict[tuple[str, ...], str]:
    workspace_id, project_id = project_ids
    loop = (
        {"workspace": {"id": workspace_id}, "project": {"id": project_id}}
        if nested
        else {"workspaceId": workspace_id, "projectId": project_id}
    )
    return {
        ("git", "rev-parse", "--verify", "--end-of-options", "origin/main^{commit}"): "0" * 40,
        ("git", "show", f"{'0' * 40}:tessl.json"): json.dumps({"name": "skills-sdk-lab/skills-sdk"}),
        ("tessl", "project", "list", "--workspace", "skills-sdk-lab", "--json"): json.dumps(
            {"projects": [{"name": "skills-sdk", "workspaceId": "lab-workspace", "id": "lab-project"}]}
        ),
        ("tessl", "loop", "view", "intake", "--json"): json.dumps({"data": {"attributes": loop}}),
    }


def _assert_loop_diagnostics(capsys: pytest.CaptureFixture[str], exit_code: int) -> None:
    captured = capsys.readouterr()
    if exit_code:
        assert "expected ('lab-workspace', 'lab-project') for skills-sdk-lab/skills-sdk" in captured.err
    else:
        assert "matches skills-sdk-lab/skills-sdk" in captured.out
