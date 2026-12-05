"""Settings of an eval run: which model client, which model, and the limits both arms share.

Everything that changes the agent's behaviour is either in this file (fixed limits) or in one of
the environment variables below, which ``kasauti.yaml`` lists under ``fingerprint_env`` so they
key the output cache. The API key is read from ``ANTHROPIC_API_KEY`` only, by the client, and is
never stored, logged or put in a run file.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ACME = REPO / "fixtures" / "acme"
COMPANY = "Acme Traders"
FINANCIAL_YEAR = "2025-26"

ENV_CLIENT = "MUNIM_EVAL_CLIENT"  # "anthropic" (the default) or "scripted:<path to a script file>"
ENV_MODEL = "MUNIM_EVAL_MODEL"
ENV_EFFORT = "MUNIM_EVAL_EFFORT"
ENV_CONFIRMED = "MUNIM_EVAL_CONFIRMED"  # set to "1" by `python -m evals.run --yes` only
ENV_API_KEY = "ANTHROPIC_API_KEY"

DEFAULT_CLIENT = "anthropic"
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_EFFORT = "high"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
SCRIPTED_PREFIX = "scripted:"


@dataclass(frozen=True)
class Limits:
    """The same for every arm, so no arm can spend more than another is allowed to."""

    max_turns: int = 10  # model calls per case
    max_output_tokens: int = 8000  # per model call, thinking included
    max_tool_calls: int = 16  # per case; further calls get an error result and do not run
    max_tool_result_chars: int = 24000  # a longer tool result is cut, and the cut is recorded
    # Input tokens per case, all model calls together. A call that could take the case over it is
    # not sent; the case ends with status "budget". A call's size is projected as the measured
    # input of the call before it, plus that call's output tokens, plus one token per character of
    # the tool results added since; the first call is projected at one token per character.
    max_input_tokens_per_case: int = 250_000
    max_reply_chars_in_trace: int = 8000
    api_max_retries: int = 2  # the SDK's own retries of 408, 409, 429, 5xx and connection errors
    api_timeout_s: float = 600.0  # per request


LIMITS = Limits()


@dataclass(frozen=True)
class RunSettings:
    client: str
    model: str
    effort: str

    @property
    def scripted_path(self) -> Path | None:
        if not self.client.startswith(SCRIPTED_PREFIX):
            return None
        return Path(self.client[len(SCRIPTED_PREFIX) :])


def settings_from(env: Mapping[str, str] | None = None) -> RunSettings:
    """The run settings from the environment. Raises ValueError for a value it cannot use."""
    source = os.environ if env is None else env
    client = source.get(ENV_CLIENT, "").strip() or DEFAULT_CLIENT
    if client != DEFAULT_CLIENT and not client.startswith(SCRIPTED_PREFIX):
        raise ValueError(f"{ENV_CLIENT} must be 'anthropic' or 'scripted:<file>'")
    effort = source.get(ENV_EFFORT, "").strip() or DEFAULT_EFFORT
    if effort not in EFFORTS:
        raise ValueError(f"{ENV_EFFORT} must be one of {', '.join(EFFORTS)}")
    model = source.get(ENV_MODEL, "").strip() or DEFAULT_MODEL
    return RunSettings(client=client, model=model, effort=effort)


@dataclass(frozen=True)
class TokenBound:
    input_tokens: int
    output_tokens: int

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


def token_bound(limits: Limits = LIMITS) -> TokenBound:
    """An upper bound on the tokens one case can use, from the limits alone.

    Input is held under ``max_input_tokens_per_case`` by the agent loop (see ``Limits``),
    assuming at most one token per character of new text, and leaving out only the fixed framing
    the API adds to the first call. Output is at most ``max_output_tokens`` per model call.
    """
    return TokenBound(
        input_tokens=limits.max_input_tokens_per_case,
        output_tokens=limits.max_turns * limits.max_output_tokens,
    )
