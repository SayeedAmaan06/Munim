"""Per-arm and paired figures from a run summary, with Kasauti's statistics.

Denominators. Every case an arm ran stays in its denominator: an error, a timeout, a refusal,
a step-limit, token-budget or max-tokens stop counts as a failed case. Only a case not run in
any arm (it needs the private TDS engine and the engine is absent) is left out, and then from
both arms alike, so the arms always share the same case ids.

Units are cases: a case's value is its mean over trials. A pass-or-fail success rate gets
Kasauti's Wilson interval; the paired success difference gets Kasauti's paired Bayesian
comparison (``paired_binary``), or its sign-flip test with a t interval (``paired_graded``) when
several trials make the values fractional. Tool calls, tokens and wall time get the one-sample
Student-t interval of ``paired_graded``, which Kasauti documents as approximate for skewed data.
The minimum detectable difference comes from Kasauti's ``detectable_drop`` (exact paired
posterior, 80% power, two-sided 5%), which is symmetric in direction.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from kasauti.stats.intervals import wilson
from kasauti.stats.paired import paired_binary, paired_graded
from kasauti.stats.power import detectable_drop, observed_detectable_drop

Row = Mapping[str, Any]
Trial = Mapping[str, Any]
SEED = 0
POWER = 0.8
TWO_SIDED_5 = 0.975
ASSUMED_DISCORDANCE = (0.3, 0.5)
OUTCOMES = ("correct", "wrong", "no_answer_line", "step_limit", "budget", "refusal", "max_tokens", "error")
# Outcomes in which the agent reached an answer line it chose to give.
ANSWERED = ("correct", "wrong")


@dataclass(frozen=True)
class Estimate:
    mean: float
    low: float | None
    high: float | None
    n: int


def _finite(x: float) -> float | None:
    return x if math.isfinite(x) else None


def mean_interval(values: Sequence[float]) -> Estimate | None:
    if not values:
        return None
    stats = paired_graded(list(values), seed=SEED)
    return Estimate(stats.delta, _finite(stats.low), _finite(stats.high), len(values))


def rate_interval(values: Sequence[float]) -> Estimate | None:
    if values and all(v in (0.0, 1.0) for v in values):
        k = int(sum(values))
        low, high = wilson(k, len(values))
        return Estimate(k / len(values), low, high, len(values))
    return mean_interval(values)


def ran(row: Row) -> list[Trial]:
    """The trials that ran: every trial but those not run for want of the engine."""
    return [t for t in row["trials"] if t["outcome"] != "not_run"]


def per_unit(rows: Iterable[Row], measure: Callable[[Trial], float]) -> dict[str, float]:
    found = {}
    for row in rows:
        trials = ran(row)
        if trials:
            found[str(row["id"])] = sum(measure(t) for t in trials) / len(trials)
    return found


def correct(trial: Trial) -> float:
    return 1.0 if trial["outcome"] == "correct" else 0.0


def success(rows: Iterable[Row]) -> Estimate | None:
    return rate_interval(list(per_unit(rows, correct).values()))


def answered_success(rows: Iterable[Row]) -> Estimate | None:
    """Success among the trials that ended in an answer line, limits and errors left out."""
    values = [correct(t) for r in rows for t in ran(r) if t["outcome"] in ANSWERED]
    return rate_interval(values)


def outcome_counts(rows: Iterable[Row]) -> dict[str, int]:
    seen = Counter(str(t["outcome"]) for r in rows for t in r["trials"])
    return {name: seen.get(name, 0) for name in (*OUTCOMES, "not_run")}


def tokens_in(trial: Trial) -> int:
    return int(trial["input_tokens"]) + int(trial["cache_read_tokens"]) + int(trial["cache_write_tokens"])


QUANTITIES: dict[str, Callable[[Trial], float]] = {
    "tool calls run": lambda t: float(t["tool_calls"]),
    "tool calls refused": lambda t: float(t["tool_calls_refused"]),
    "tool result chars": lambda t: float(t["tool_result_chars"]),
    "model calls": lambda t: float(t["steps"]),
    "input tokens": lambda t: float(tokens_in(t)),
    "cached input tokens": lambda t: float(t["cache_read_tokens"]),
    "output tokens": lambda t: float(t["output_tokens"]),
    "wall seconds": lambda t: float(t["wall_ms"]) / 1000.0,
}


@dataclass(frozen=True)
class PairedSuccess:
    delta: float  # the observed mean difference
    estimate: float  # the posterior median (paired_binary) or mean (paired_graded) the interval is for
    low: float | None
    high: float | None
    p_worse: float
    n: int
    discordant: int


def paired_success(base: Sequence[Row], head: Sequence[Row]) -> PairedSuccess | None:
    """Head minus base success over the shared case ids (the same ids, by construction)."""
    b, h = per_unit(base, correct), per_unit(head, correct)
    shared = sorted(k for k in h if k in b)
    if not shared:
        return None
    pairs = [(b[k], h[k]) for k in shared]
    raw = sum(y - x for x, y in pairs) / len(pairs)
    discordant = sum(1 for x, y in pairs if x != y)
    if all(v in (0.0, 1.0) for pair in pairs for v in pair):
        n11 = sum(1 for x, y in pairs if x == y == 1.0)
        n10 = sum(1 for x, y in pairs if x == 1.0 and y == 0.0)
        n01 = sum(1 for x, y in pairs if x == 0.0 and y == 1.0)
        stats = paired_binary(n11, n10, n01, len(pairs) - n11 - n10 - n01, seed=SEED)
    else:
        stats = paired_graded([y - x for x, y in pairs], seed=SEED)
    return PairedSuccess(
        raw, stats.delta, _finite(stats.low), _finite(stats.high), stats.p_worse, len(pairs), discordant
    )


@dataclass(frozen=True)
class Detectable:
    n: int
    observed: float | None  # from the discordance this run saw
    assumed: dict[float, float | None]  # at assumed discordance rates


def detectable(n: int, discordant: int) -> Detectable:
    def at(rate: float) -> float | None:
        drop = detectable_drop(n, rate, power=POWER, seed=SEED, p_threshold=TWO_SIDED_5)
        return drop if math.isfinite(drop) else None

    observed = observed_detectable_drop(n, discordant, power=POWER, seed=SEED, p_threshold=TWO_SIDED_5)
    return Detectable(n=n, observed=observed, assumed={rate: at(rate) for rate in ASSUMED_DISCORDANCE})


def paired(base: Iterable[Row], head: Iterable[Row], measure: Callable[[Trial], float]) -> Estimate | None:
    b, h = per_unit(base, measure), per_unit(head, measure)
    shared = [k for k in h if k in b]
    if not shared:
        return None
    return mean_interval([h[k] - b[k] for k in shared])


def by_family(rows: Iterable[Row]) -> dict[str, list[Row]]:
    families: dict[str, list[Row]] = {}
    for row in rows:
        families.setdefault(str(row["family"]), []).append(row)
    return families


def tools_used(rows: Iterable[Row]) -> dict[str, int]:
    used: Counter[str] = Counter(name for row in rows for t in ran(row) for name in t["tools"])
    return dict(sorted(used.items(), key=lambda kv: (-kv[1], kv[0])))


def ran_ids(rows: Iterable[Row]) -> list[str]:
    return [str(r["id"]) for r in rows if ran(r)]
