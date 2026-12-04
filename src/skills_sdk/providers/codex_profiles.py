"""Explicit offline Codex-profile adapters; no home discovery or provider calls.

Construct the profile identity before freezing a matched plan. Its adapter digest
binds profile, dependencies and caller defaults, so changed inputs require a new
plan and downstream calibration. The model revision is caller-supplied evidence,
not a verified external model revision. Drivers remain separately supplied.
"""

from skills_sdk.providers._codex_profile_adapter import (
    _CodexProfiledCompleteAdapter as CodexProfiledCompleteAdapter,
)
from skills_sdk.providers._codex_profile_adapter import (
    _CodexProfiledJudgeAdapter as CodexProfiledJudgeAdapter,
)
from skills_sdk.providers._codex_profile_adapter import (
    _CodexProfiledStreamingAdapter as CodexProfiledStreamingAdapter,
)
from skills_sdk.providers._codex_profile_binding import (
    _CodexProfileSource as CodexProfileSource,
)
from skills_sdk.providers._codex_profile_compilation import describe_codex_profile
from skills_sdk.providers._codex_profile_invocation import (
    _CodexProfileInvocation as CodexProfileInvocation,
)
from skills_sdk.providers._codex_profile_invocation import (
    _compile_codex_profile as compile_codex_profile,
)

__all__ = [
    "CodexProfileInvocation",
    "CodexProfileSource",
    "CodexProfiledCompleteAdapter",
    "CodexProfiledJudgeAdapter",
    "CodexProfiledStreamingAdapter",
    "compile_codex_profile",
    "describe_codex_profile",
]
