"""Check the account wrapper's observations without granting review or contacting GitHub."""

import os
import subprocess
from pathlib import Path

import pytest
from test_validation_performance import ROOT, _fixture_environment, _git

SHARED = "a" * 40
CONDUCT = "https://github.com/jscraik/.github/blob/main/CODE_OF_CONDUCT.md"


def _account_fixture(root: Path, conduct: str) -> dict[str, str]:
    _git(root, "init", "-q")
    _git(root, "remote", "add", "origin", "https://github.com/jscraik/skills-sdk.git")
    gh = root / "gh"
    gh.write_text(f'#!/bin/sh\ncase "$2" in\n*/main) echo {SHARED} ;;\n*/profile) echo {conduct} ;;\nesac\n')
    gh.chmod(0o700)
    scripts = root / "scripts"
    scripts.mkdir()
    (scripts / "codestyle.py").write_text(PROBE)
    env = {k: v for k, v in _fixture_environment().items() if not k.startswith("CODESTYLE_")}
    return {**env, "PATH": f"{root}{os.pathsep}{env['PATH']}", "CODESTYLE_SKILL": str(root)}


PROBE = f"""import os, sys
assert os.environ["GITHUB_REPOSITORY"] == "jscraik/skills-sdk"
assert os.environ["CODESTYLE_GITHUB_ROOT"] == os.getcwd()
assert os.environ["CODESTYLE_GITHUB_DEFAULTS_SHA"] == "{SHARED}"
assert os.environ["CODESTYLE_SHARED_CODE_OF_CONDUCT"] == "{CONDUCT.replace("/main/", f"/{SHARED}/")}"
assert "CODESTYLE_GITHUB_REVIEW" not in os.environ
assert "CODESTYLE_GITHUB_OVERRIDES_SHA256" not in os.environ
assert sys.argv[2:] == ["--root", os.getcwd(), "--policy", ".codestyle-policy.json", "--require-community"]
print(sys.argv[1])
sys.exit(17)
"""


@pytest.mark.parametrize(
    "mode, conduct, status",
    [("audit", CONDUCT, 17), ("check", CONDUCT, 17), ("verify", CONDUCT, 2), ("check", "null", 2)],
)
def test_community_route(tmp_path: Path, mode: str, conduct: str, status: int) -> None:
    env = _account_fixture(tmp_path, conduct)
    command = ["bash", str(ROOT / "scripts/verify-community.sh"), mode]
    result = subprocess.run(command, cwd=tmp_path, env=env, text=True, capture_output=True, check=False)
    assert result.returncode == status, result.stderr
    assert result.stdout.strip() == (mode if status == 17 else "")
