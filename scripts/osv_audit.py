"""Produce or verify a revision-bound OSV audit for the SDK lockfile."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import tomllib
from collections import Counter
from datetime import UTC, datetime, timedelta
from email.parser import Parser
from email.utils import parsedate_to_datetime
from pathlib import Path

OSV_VERSION = "2.7.1"
DATABASE = "https://osv-vulnerabilities.storage.googleapis.com/PyPI/all.zip"
MAX_AGE = timedelta(hours=24)
ASSETS = {
    ("Linux", "x86_64"): ("linux_amd64", "fb7dab19a8bd9bbe5c3189f09d4b7ee1820c9553a23bac202648a56efd2f6ee8"),
    ("Linux", "aarch64"): ("linux_arm64", "983d22fbad9724514e3fcc6acc83b5fa64c5ffa6b0d9f510028f22c1b223ff81"),
    ("Darwin", "x86_64"): ("darwin_amd64", "b8420d5485ba792626315f1bf9a5a2046e971d38eea75bf9090c38852dbc3b1b"),
    ("Darwin", "arm64"): ("darwin_arm64", "b22c02877a811c8f78956e8643efa554932b7378f590d13f8e97d4e9448a29f3"),
}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(*args: str) -> str:
    return subprocess.check_output(("git", *args), text=True).strip()


def identity(lock: Path) -> dict[str, str]:
    revision = git("rev-parse", "--verify", "HEAD")
    candidate = os.environ.get("CIRCLE_SHA1", revision)
    if candidate != revision and candidate != git("rev-parse", "--verify", "HEAD^2"):
        raise ValueError("PR head does not match the prepared revision")
    if git("hash-object", str(lock)) != git("rev-parse", "HEAD:uv.lock"):
        raise ValueError("uv.lock does not match the prepared revision")
    return {"candidate": candidate, "revision": revision, "lock_sha256": digest(lock)}


def download(url: str, path: Path) -> str:
    protocols = ("--proto", "=https", "--proto-redir", "=https")
    limits = ("--connect-timeout", "30", "--max-time", "300")
    command = ("curl", "-q", "-fsSL", *protocols, *limits, "--dump-header", "-", "--output", str(path), url)
    result = subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True, timeout=310)
    headers = result.stdout.strip().split("\n\n")[-1].partition("\n")[2]
    return Parser().parsestr(headers).get("Last-Modified", "")


def timestamp(value: str) -> datetime:
    parsed = parsedate_to_datetime(value)
    if parsed.tzinfo is None:
        raise ValueError("advisory timestamp has no timezone")
    return parsed


def require_fresh(updated: datetime, scanned: datetime, now: datetime) -> None:
    if not updated <= scanned <= now:
        raise ValueError("OSV evidence has invalid timestamps")
    if now - updated > MAX_AGE:
        raise ValueError("OSV advisory evidence is stale")


def scanner(directory: Path) -> Path:
    asset, expected = ASSETS[platform.system(), platform.machine()]
    binary = directory / "osv-scanner"
    url = f"https://github.com/google/osv-scanner/releases/download/v{OSV_VERSION}/osv-scanner_{asset}"
    download(url, binary)
    if digest(binary) != expected:
        raise ValueError("OSV-Scanner checksum mismatch")
    binary.chmod(0o700)
    return binary


def expected_inventory(lock: Path) -> tuple[Counter[tuple[str, str]], set[tuple[str, str]]]:
    packages = tomllib.loads(lock.read_text())["package"]
    registry: Counter[tuple[str, str]] = Counter()
    local: set[tuple[str, str]] = set()
    for package in packages:
        key = package["name"], package["version"]
        if package["source"] == {"registry": "https://pypi.org/simple"}:
            registry[key] += 1
        elif package["source"] in ({"editable": "."}, {"virtual": "."}):
            local.add(key)
        else:
            raise ValueError(f"unsupported locked source for {key[0]}")
    return registry, local


def package_key(row: dict) -> tuple[str, str]:
    package = row["package"]
    if package["ecosystem"] != "PyPI":
        raise ValueError("unexpected scanner ecosystem")
    return package["name"], package["version"]


def scan_rows(report: Path) -> list[dict]:
    [result] = json.loads(report.read_text())["results"]
    source = result["source"]
    if source["type"] != "lockfile" or Path(source["path"]).name != "uv.lock":
        raise ValueError("expected a single uv.lock scanner result")
    return list(result["packages"])


def verify_inventory(lock: Path, report: Path) -> int:
    expected, local = expected_inventory(lock)
    rows = scan_rows(report)
    observed = Counter(map(package_key, rows))
    for key in local:
        observed.pop(key, None)
    if not expected or expected != observed:
        raise ValueError("OSV report does not cover the complete locked PyPI inventory")
    require_no_findings(rows)
    return sum(expected.values())


def require_no_findings(rows: list[dict]) -> None:
    if any(row.get("vulnerabilities") or row.get("groups") for row in rows):
        raise ValueError("OSV report contains dependency advisories")


def scan_command(binary: Path, lock: Path, report: Path, config: Path) -> tuple[str, ...]:
    return (
        str(binary),
        "scan",
        "source",
        "--offline",
        "--all-packages",
        "--format=json",
        f"--config={config}",
        f"--lockfile={lock}",
        f"--output-file={report}",
    )


def run_scan(binary: Path, lock: Path, report: Path, directory: Path) -> None:
    config = directory / "osv-scanner.toml"
    config.touch()
    env = os.environ | {"OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY": str(directory)}
    subprocess.run(scan_command(binary, lock, report, config), check=True, env=env, timeout=60)


def scan_metadata(database: Path, report: Path, updated: datetime) -> dict[str, str | int]:
    return {
        "schema": 1,
        "scanner": OSV_VERSION,
        "database": DATABASE,
        "database_sha256": digest(database),
        "database_updated": updated.isoformat(),
        "scanned": datetime.now(UTC).isoformat(),
        "report_sha256": digest(report),
    }


def collect(lock: Path, evidence: Path, directory: Path) -> None:
    database = directory / "osv-scalibr" / "PyPI" / "all.zip"
    database.parent.mkdir(parents=True)
    binary = scanner(directory)
    updated = timestamp(download(DATABASE, database))
    now = datetime.now(UTC)
    require_fresh(updated, now, now)
    report = evidence / "report.json"
    run_scan(binary, lock, report, directory)
    metadata = scan_metadata(database, report, updated)
    (evidence / "receipt.json").write_text(json.dumps(identity(lock) | metadata) + "\n")


def verify(lock: Path, evidence: Path) -> int:
    receipt = json.loads((evidence / "receipt.json").read_text())
    expected = identity(lock) | {"schema": 1, "scanner": OSV_VERSION, "database": DATABASE}
    if not all(receipt.get(key) == value for key, value in expected.items()):
        raise ValueError("OSV receipt does not match the candidate or audit contract")
    now = datetime.now(UTC)
    require_fresh(datetime.fromisoformat(receipt["database_updated"]), datetime.fromisoformat(receipt["scanned"]), now)
    report = evidence / "report.json"
    if receipt["report_sha256"] != digest(report) or len(bytes.fromhex(receipt["database_sha256"])) != 32:
        raise ValueError("OSV receipt has incomplete digest evidence")
    return verify_inventory(lock, report)


def execute(action: str, evidence: Path) -> None:
    lock = Path("uv.lock").resolve()
    if action == "scan":
        evidence.mkdir(parents=True, exist_ok=False)
        with tempfile.TemporaryDirectory(prefix="skills-sdk-osv-") as directory:
            collect(lock, evidence, Path(directory))
    coverage = verify(lock, evidence)
    print(f"OSV audit verified for {coverage} locked PyPI packages")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("scan", "verify"))
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    try:
        execute(args.action, args.evidence.resolve())
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError) as error:
        print(f"OSV audit blocked: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
