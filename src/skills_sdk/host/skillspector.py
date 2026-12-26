"""Run the pinned NVIDIA SkillSpector static profile on a captured plugin."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
from collections import deque
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from uuid import uuid4

from skills_sdk.host._plugin_snapshot import plugin_snapshot
from skills_sdk.models.plugin import PluginPackageValidation
from skills_sdk.validation.plugin_package import validate_plugin_package

MAX_SCANS = 2
_MAX_REPORT = 2 * 1024 * 1024


class ScannerProfileError(ValueError):
    """The operator must correct the pinned image or offline database."""


@dataclass(frozen=True, slots=True)
class SkillSpector:
    """Trusted local v2.14.0 image with offline OSV data baked into the image."""

    image: str
    database_expires: datetime

    def check(self) -> None:
        """Never pull a tag or fall back to an online database."""
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", self.image):
            raise ScannerProfileError("skillspector_image_unpinned")
        if self.database_expires <= datetime.now(UTC):
            raise ScannerProfileError("skillspector_database_stale")


@dataclass(frozen=True, slots=True)
class Scan:
    """Keep raw reports and source snippets out of the handoff."""

    child: str
    report_sha256: str
    score: int
    issues: int
    observed_at: datetime


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate scanner field")
    return result


def _invalid_number(value: str) -> None:
    raise ValueError("non-finite scanner number")


def _metadata(metadata: dict[str, object]) -> None:
    if metadata["skillspector_version"] != "2.14.0" or metadata["llm_requested"] is not False:
        raise ValueError("unexpected scanner profile")


def _complete(complete: object, success: object, count: object, suppressed: object) -> None:
    if not all(item is True for item in (success, complete)):
        raise ValueError("incomplete inspection")
    if (type(count), count, suppressed) != (int, 0, []):
        raise ValueError("suppressed observations")


def _report(raw: bytes, child: str, started: datetime) -> Scan:
    if len(raw) > _MAX_REPORT:
        raise ValueError("oversized scanner report")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_number)
    _metadata(data["metadata"])
    _complete(
        data["analysis_completeness"]["is_complete"],
        data["execution_successful"],
        data["suppressed_count"],
        data["suppressed"],
    )
    observed = _observation(data["skill"], child, started)
    return _findings(data, child, observed, hashlib.sha256(raw).hexdigest())


def _observation(skill: dict[str, str], child: str, started: datetime) -> datetime:
    if skill["name"] != Path(child).name:
        raise ValueError("wrong child")
    observed = datetime.fromisoformat(skill["scanned_at"])
    if not started <= observed <= datetime.now(UTC):
        raise ValueError("stale scanner report")
    return observed


def _findings(data: dict[str, object], child: str, observed: datetime, digest: str) -> Scan:
    issues, risk = data["issues"], data["risk_assessment"]
    if not isinstance(issues, list) or not isinstance(risk, dict):
        raise ValueError("invalid scanner result")
    score = risk["score"]
    if type(score) is not int or not 0 <= score <= 100:
        raise ValueError("invalid scanner score")
    return Scan(child, digest, score, len(issues), observed)


_ISOLATION = (
    "--rm",
    "--pull=never",
    "--network=none",
    "--read-only",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--pids-limit=64",
    "--memory=1g",
    "--cpus=1",
    "--tmpfs=/tmp:rw,noexec,nosuid,size=64m",
    "--ulimit",
    f"fsize={_MAX_REPORT}",
)
_OPTIONS = (
    "scan",
    "/scan",
    "--no-llm",
    "--fail-on-incomplete",
    "--fail-on-findings",
    "--format",
    "json",
    "--output",
    "/reports/scan.json",
)


def _command(profile: SkillSpector, source: Path, output: Path) -> list[str]:
    if "," in str(source) or "," in str(output):
        raise ValueError("invalid mount")
    mounts = [
        "--mount",
        f"type=bind,src={source},dst=/scan,readonly",
        "--mount",
        f"type=bind,src={output},dst=/reports",
    ]
    environment = ["--env", "SKILLSPECTOR_OSV_DB_PATH=/opt/osv-db"]
    user = ["--user", f"{os.getuid()}:{os.getgid()}"]
    return ["docker", "run", *_ISOLATION, *user, *mounts, *environment, profile.image, *_OPTIONS]


def _read(path: Path) -> bytes:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("invalid report")
        return stream.read(_MAX_REPORT + 1)


def _wait(client: subprocess.Popen[bytes], stop: Event) -> int:
    deadline = monotonic() + 60
    while (exit_code := client.poll()) is None:
        if stop.wait(0.1):
            raise InterruptedError
        if monotonic() >= deadline:
            raise TimeoutError
    if exit_code not in (0, 1):
        raise subprocess.CalledProcessError(exit_code, "docker")
    return exit_code


@dataclass(slots=True)
class _ContainerSlot:
    """A failed removal keeps this slot bound to the same container."""

    pending: str | None = None

    def recover(self) -> None:
        if self.pending is not None:
            _remove_container(self.pending)
            self.pending = None


class _ScanCapacity:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        """Forked children own neither the parent's locks nor its containers."""
        self._slots = deque(_ContainerSlot() for _ in range(MAX_SCANS))

    @contextmanager
    def claim(self) -> Generator[_ContainerSlot]:
        """Reserve each slot at most once, even if another caller returns one during cleanup."""
        with ExitStack() as held:
            yield _available_slot(self._slots, held)


def _available_slot(slots: deque[_ContainerSlot], held: ExitStack) -> _ContainerSlot:
    failure: Exception = ValueError("scanner capacity exceeded")
    for _ in range(MAX_SCANS):
        try:
            slot = slots.popleft()
        except IndexError:
            break
        held.callback(_return_slot, slots, slot)
        try:
            slot.recover()
            return slot
        except (OSError, subprocess.SubprocessError) as error:
            failure = error
    raise failure


def _return_slot(slots: deque[_ContainerSlot], slot: _ContainerSlot) -> None:
    """Use free capacity before retrying removal of a retained container."""
    if slot.pending is None:
        slots.appendleft(slot)
    else:
        slots.append(slot)


_CAPACITY = _ScanCapacity()
if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_CAPACITY.reset)


def _execute[T](command: list[str], stop: Event, read_result: Callable[[int], T]) -> T:
    if stop.is_set():
        raise InterruptedError
    with _CAPACITY.claim() as slot:
        if stop.is_set():
            raise InterruptedError
        name = f"sdk-scan-{uuid4().hex}"
        command = [*command[:2], "--name", name, *command[2:]]
        null = subprocess.DEVNULL
        with subprocess.Popen(command, stdin=null, stdout=null, stderr=null) as client:
            slot.pending = name
            return _read_scan(client, slot, stop, read_result)


def _read_scan[T](
    client: subprocess.Popen[bytes], slot: _ContainerSlot, stop: Event, read_result: Callable[[int], T]
) -> T:
    try:
        result = read_result(_wait(client, stop))
        slot.pending = None
        return result
    finally:
        if slot.pending is not None:
            _remove(client, slot)


def _remove(client: subprocess.Popen[bytes], slot: _ContainerSlot) -> None:
    try:
        client.kill()
        client.wait(timeout=5)
    finally:
        slot.recover()


def _remove_container(name: str) -> None:
    result = subprocess.run(
        ["docker", "rm", "--force", name],
        check=False,
        timeout=10,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    missing = f"Error response from daemon: No such container: {name}".encode()
    if result.stderr.strip() != missing:
        result.check_returncode()


def _scan_result(path: Path, child: str, started: datetime, exit_code: int) -> Scan:
    scan = _report(_read(path), child, started)
    if exit_code == 1 and not scan.issues and scan.score <= 50:
        raise ValueError("scanner failure without findings")
    return scan


def _scan(profile: SkillSpector, root: Path, child: str, stop: Event) -> Scan:
    profile.check()
    with TemporaryDirectory() as directory:
        output = Path(directory).resolve()
        started = datetime.now(UTC)
        return _execute(
            _command(profile, root / child, output),
            stop,
            lambda exit_code: _scan_result(output / "scan.json", child, started, exit_code),
        )


def _verified_snapshot(snapshot: Path, proof: PluginPackageValidation) -> None:
    if not proof.candidate or proof.status != "pass" or not proof.skills:
        raise ValueError("missing scanner candidate")
    fresh = validate_plugin_package(snapshot, source_revision=proof.candidate.source_revision, policy=proof.policy)
    if fresh != proof:
        raise ValueError("scanner snapshot mismatch")


def scan_children(
    root: Path, proof: PluginPackageValidation, profile: SkillSpector, *, stop: Event | None = None
) -> tuple[Scan, ...]:
    """Run once per expected child, withholding coverage on source drift."""
    proof = PluginPackageValidation.model_validate(proof)
    cancel = stop or Event()
    with plugin_snapshot(root, expected_files=proof.files) as copy:
        _verified_snapshot(copy.root, proof)
        return tuple(_scan(profile, copy.root, skill.path, cancel) for skill in proof.skills)
