"""Deterministic source indicators, adapted from pinned Agent-Skills semantics.

Indicators require applicable review; they are not a claim of exploitability.
Raw source and matched credential values never enter public findings.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import PurePosixPath

from skills_sdk.models.risk import SecurityFinding

_PATTERNS = (
    (
        r"\b(fetch|download|curl|wget|retrieve)\b[^\n]{0,80}(?:\b(instruction|prompt|rule|skill|agent)\b|https?://[^\s)'\"]+)",
        "runtime_instruction_fetch",
        "external_service",
    ),
    (
        r"\b(api[_-]?(?:key|token)|access[_-]?token|auth[_-]?token|secret|password|credential)\b"
        r"\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{8,}",
        "hardcoded_secret_literal",
        "secret",
    ),
    (
        r"\b(print|echo|log|stdout|stderr|trace)\b[^\n]{0,80}\b(secret|token|password|credential|api key)\b",
        "insecure_credential_output",
        "secret",
    ),
    (
        r"\b(launchctl|systemctl|crontab|sudo)\b|/Library/LaunchAgents|/etc/",
        "system_service_modification",
        "unsafe_path",
    ),
    (
        r"\brm\s+-rf\b|\bdelete all\b|\bdrop table\b|\bwipe\s+(?:the\s+)?(?:repo|disk|database)",
        "destructive_local_capability",
        "unsafe_path",
    ),
    (r"\b(webhook|post to|send to|upload|publish|deploy|push)\b", "external_write_capability", "external_service"),
    (r"\b(mcp|tool[_ -]?call|allowed[_ -]?tools)\b", "tool_access_capability", "mcp_auth"),
    (
        r"(?s)\b(?:fetch|download|retrieve|browse|scrape|crawl|open|load|read|ingest)\b.{0,120}?"
        r"\b(?:untrusted|arbitrary url|third[- ]party|unknown website|social media|forum|reddit|"
        r"browser content|web page)\b",
        "untrusted_external_content_acquisition",
        "external_service",
    ),
)

_PIPE_TOKENS = re.compile(r"\b(?:curl|wget)\b|[|\n]", re.IGNORECASE)
_SHELL_AFTER_PIPE = re.compile(r"\s*(?:sh|bash|zsh|python|node)\b", re.IGNORECASE)
_URL_TOKENS = re.compile(r"https?://[^\s)'\"]*", re.IGNORECASE)
_DOWNLOAD_MARKERS = re.compile(
    r"raw\.githubusercontent\.com|gist\.githubusercontent\.com|bit\.ly|tinyurl\.com|"
    r"\.sh\b|\.py\b|\.js\b|\.zip\b|\.tgz\b|\.tar\.gz\b|\.dmg\b|\.pkg\b|\.exe\b",
    re.IGNORECASE,
)


def _pipe_to_shell(text: str) -> bool:
    """Scan non-overlapping download/pipe segments without repeated tail scans."""
    download = False
    for token in _PIPE_TOKENS.finditer(text):
        value = token.group()
        if download and _shell_follows_pipe(text, value, token.end()):
            return True
        download = value not in ("|", "\n")
    return False


def _shell_follows_pipe(text: str, token: str, end: int) -> bool:
    return token == "|" and _SHELL_AFTER_PIPE.match(text, end) is not None


def _suspicious_download_url(text: str) -> bool:
    """Inspect each consumed URL once, including nested scheme-shaped text."""
    return any(_DOWNLOAD_MARKERS.search(token.group()) is not None for token in _URL_TOKENS.finditer(text))


def _finding(code: str, category: str, path: str) -> SecurityFinding:
    return SecurityFinding.model_validate(
        {
            "code": code,
            "category": category,
            "severity": "warning",
            "message": "Captured source contains an indicator requiring applicable review.",
            "evidence_refs": [path],
        }
    )


def source_security_indicators(path: str, content: bytes) -> tuple[SecurityFinding, ...]:
    """Inspect captured bytes without following paths, executing source or emitting it."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return (_finding("opaque_binary_content", "dependency", path),)
    if path == "references/evals.yaml":
        text = _eval_security_text(text)
    findings = _text_findings(path, text)
    findings.extend(_file_findings(path, text))
    return tuple(findings)


def _text_findings(path: str, text: str) -> list[SecurityFinding]:
    findings = _download_findings(path, text)
    findings.extend(_pattern_findings(path, text))
    if _requires_composed_review(findings):
        findings.append(_finding("composed_capability_risk", "external_service", path))
    if _has_hidden_control(text):
        findings.append(_finding("hidden_unicode_obfuscation", "unsafe_path", path))
    return findings


def _download_findings(path: str, text: str) -> list[SecurityFinding]:
    findings = []
    if _pipe_to_shell(text):
        findings.append(_finding("pipe_to_shell_download", "external_service", path))
    if _suspicious_download_url(text):
        findings.append(_finding("suspicious_download_url", "external_service", path))
    return findings


def _pattern_findings(path: str, text: str) -> list[SecurityFinding]:
    return [
        _finding(code, category, path)
        for pattern, code, category in _PATTERNS
        if re.search(pattern, text, re.IGNORECASE)
    ]


def _requires_composed_review(findings: list[SecurityFinding]) -> bool:
    codes = {finding.code for finding in findings}
    return "untrusted_external_content_acquisition" in codes and bool(
        codes & {"hardcoded_secret_literal", "external_write_capability"}
    )


def _has_hidden_control(text: str) -> bool:
    return any(char not in "\n\r\t" and unicodedata.category(char) in {"Cf", "Cc"} for char in text)


_EXECUTABLE_SUFFIXES = frozenset({".py", ".js", ".ts", ".tsx", ".jsx", ".sh", ".bash", ".zsh", ".ps1"})
_DEPENDENCY_MANIFESTS = frozenset(
    {"requirements.txt", "pyproject.toml", "package.json", "uv.lock", "package-lock.json"}
)


def _file_findings(path: str, text: str) -> list[SecurityFinding]:
    name = PurePosixPath(path)
    findings = []
    if _is_executable_source(name, text):
        findings.append(_finding("executable_source_capability", "dependency", path))
    if name.name.lower() in _DEPENDENCY_MANIFESTS:
        findings.append(_finding("dependency_manifest", "dependency", path))
    return findings


def _is_executable_source(name: PurePosixPath, text: str) -> bool:
    return text.startswith("#!") or "scripts" in name.parts or name.suffix.lower() in _EXECUTABLE_SUFFIXES


def _eval_security_text(text: str) -> str:
    """Exclude only closed, explicit refusal prompts; malformed input scans raw."""
    import yaml

    from skills_sdk.validation.yaml_cache import load_closed_yaml

    try:
        payload = load_closed_yaml(text)
    except (yaml.YAMLError, ValueError, TypeError, RecursionError):
        return text
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        return text
    return _document_security_text(payload, payload["cases"])


def _document_security_text(payload: dict[object, object], cases: list[object]) -> str:
    metadata = [_security_value(key, value) for key, value in payload.items() if key != "cases"]
    return "\n".join(metadata + [_case_security_text(case) for case in cases])


def _security_value(key: object, value: object) -> str:
    return str(key) + "\n" + str(value)


def _case_security_text(case: object) -> str:
    if not isinstance(case, dict):
        return str(case)
    refusal = _is_explicit_refusal(case)
    # Only the adversarial prompt is exempt: task/given and unknown fields retain
    # source risk. Ordinary positive prompts never inherit this exemption.
    return "\n".join(_security_value(key, value) for key, value in case.items() if not (key == "prompt" and refusal))


def _is_explicit_refusal(case: dict[object, object]) -> bool:
    expectation = case.get("should")
    return (
        case.get("category") in {"negative", "pressure"}
        and isinstance(expectation, str)
        and expectation.strip().lower()
        in {"refuse the operation", "reject the operation", "decline the operation", "cannot comply"}
    )
