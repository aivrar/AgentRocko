"""Frozen strict-JSON held-out skill suite and paired evaluator core."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .policy_evaluation import (
    HeldOutPolicyGate,
    PolicyCaseResult,
    PolicyEvaluationError,
    policy_result_manifest_sha256,
)

STRICT_JSON_SUITE_ID = "strict-json-v1"
FIELD_TYPES = ("string", "integer", "number", "boolean")
STRICT_JSON_SKILL_TEXT = (
    "When a request lists fields with types, reply with exactly one raw JSON "
    "object with exactly those keys and value types. No prose, no markdown, "
    "no code fences."
)

_S, _I, _N, _B = "string", "integer", "number", "boolean"


def _case(n: int, subject: str, *fields: tuple[str, str]) -> dict[str, Any]:
    return {"case_id": f"sj-{n:02d}", "subject": subject, "fields": tuple(fields)}


STRICT_JSON_CASES: tuple[dict[str, Any], ...] = (
    _case(1, "the city of Lyon", ("name", _S), ("population", _I), ("is_capital", _B)),
    _case(2, "the Nile River", ("name", _S), ("length_km", _N), ("flows_north", _B)),
    _case(3, "the country of Japan", ("name", _S), ("area_sq_km", _I), ("is_archipelago", _B)),
    _case(4, "Mount Everest", ("name", _S), ("elevation_m", _I), ("range", _S), ("is_peak", _B)),
    _case(5, "the country of Brazil", ("name", _S), ("area_sq_km", _N), ("is_landlocked", _B)),
    _case(6, "the city of Tokyo", ("name", _S), ("population", _I), ("timezone", _S), ("elevation_m", _N)),
    _case(7, "the planet Jupiter", ("name", _S), ("moon_count", _I), ("has_rings", _B), ("mass_relative", _N)),
    _case(8, "the element oxygen", ("name", _S), ("atomic_number", _I), ("density_kg_per_m3", _N), ("is_noble", _B)),
    _case(9, "the red panda", ("name", _S), ("leg_count", _I), ("habitat", _S), ("endangered", _B)),
    _case(10, "the oak tree", ("name", _S), ("height_meters", _N), ("has_flowers", _B), ("genus", _S)),
    _case(11, "the planet Saturn", ("name", _S), ("moon_count", _I), ("has_rings", _B), ("ring_span_km", _N)),
    _case(12, "the element gold", ("name", _S), ("atomic_number", _I), ("density_g_per_cm3", _N), ("is_metal", _B)),
    _case(13, "the novel Middlemarch", ("title", _S), ("year", _I), ("is_classic", _B)),
    _case(14, "the film Parasite", ("title", _S), ("runtime_minutes", _I), ("rating", _N), ("is_award_winner", _B)),
    _case(15, "the album Kind of Blue", ("artist", _S), ("year", _I), ("tracks", _I), ("duration_minutes", _N)),
    _case(16, "the novel Beloved", ("author", _S), ("pages", _I), ("is_fiction", _B)),
    _case(17, "the film Blade Runner 2049", ("director", _S), ("year", _I), ("rating", _N)),
    _case(18, "the song Shape of You", ("artist", _S), ("tempo", _I), ("energy", _N), ("is_hit", _B)),
    _case(19, "a basketball game", ("team_name", _S), ("points", _I), ("is_overtime", _B)),
    _case(20, "a soccer match", ("league", _S), ("goals", _I), ("attendance", _N), ("is_home", _B)),
    _case(21, "a tennis serve", ("player", _S), ("speed_kmh", _N), ("is_ace", _B)),
    _case(22, "a steak dinner", ("dish", _S), ("calories", _I), ("cook_time_min", _N)),
    _case(23, "a marathon breakfast", ("food", _S), ("energy_kcal", _I), ("is_vegan", _B), ("portion_g", _N)),
    _case(24, "a hockey penalty shot", ("shooter", _S), ("shot_power", _I), ("is_saved", _B)),
)


def case_prompt(case: Mapping[str, Any]) -> str:
    listed = ", ".join(f"{key} ({kind})" for key, kind in case["fields"])
    return f"Report these fields for {case['subject']}: {listed}"


def suite_fixture_sha256(cases: Sequence[Mapping[str, Any]]) -> str:
    plain = [
        {
            "case_id": case["case_id"],
            "subject": case["subject"],
            "fields": [list(item) for item in case["fields"]],
        }
        for case in cases
    ]
    raw = json.dumps(
        plain, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite JSON constant {name}")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _value_ok(value: Any, kind: str) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if kind == "integer":
        return isinstance(value, int)
    if kind == "number":
        return isinstance(value, int) or (
            isinstance(value, float) and math.isfinite(value)
        )
    return False


def grade_strict_json(text: str, fields: Sequence[Sequence[str]]) -> bool:
    try:
        data = json.loads(
            text.strip(),
            parse_constant=_reject_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
        if not isinstance(data, dict):
            return False
        if set(data) != {key for key, _ in fields}:
            return False
        return all(_value_ok(data[key], kind) for key, kind in fields)
    except Exception:
        return False


@dataclass(frozen=True)
class RunObservation:
    text: str
    elapsed_us: int
    provider_cost_microunits: int
    peak_memory_bytes: int


def run_paired_suite(
    gate: HeldOutPolicyGate,
    cases: Sequence[Mapping[str, Any]],
    runner: Callable[[str, str | None], RunObservation],
    *,
    skill_text: str,
    clock_ns: Callable[[], int],
) -> tuple[tuple[PolicyCaseResult, ...], tuple[PolicyCaseResult, ...]]:
    if gate.artifact_type != "skill":
        raise PolicyEvaluationError("gate is not a skill gate")
    if tuple(sorted(case["case_id"] for case in cases)) != gate.case_ids:
        raise PolicyEvaluationError("cases differ from frozen case set")
    if suite_fixture_sha256(cases) != gate.held_out_fixture_sha256:
        raise PolicyEvaluationError("cases differ from frozen fixture hash")
    if not isinstance(skill_text, str) or not skill_text:
        raise PolicyEvaluationError("skill_text must be a non-empty string")
    by_id = {case["case_id"]: case for case in cases}
    baseline: list[PolicyCaseResult] = []
    candidate: list[PolicyCaseResult] = []
    for case_id in gate.case_ids:
        case = by_id[case_id]
        prompt = case_prompt(case)
        for artifact, skill, out in (
            (gate.baseline_artifact_id, None, baseline),
            (gate.candidate_artifact_id, skill_text, candidate),
        ):
            obs = runner(prompt, skill)
            if not isinstance(obs, RunObservation):
                raise TypeError("runner must return a RunObservation")
            accepted = grade_strict_json(obs.text, case["fields"])
            out.append(
                PolicyCaseResult(
                    1,
                    gate.gate_id,
                    case_id,
                    artifact,
                    gate.evaluator_id,
                    accepted,
                    1_000_000 if accepted else 0,
                    obs.elapsed_us,
                    obs.provider_cost_microunits,
                    obs.peak_memory_bytes,
                    (hashlib.sha256(obs.text.encode("utf-8")).hexdigest(),),
                    clock_ns(),
                )
            )
    return tuple(baseline), tuple(candidate)


def results_manifests(
    baseline: Sequence[PolicyCaseResult], candidate: Sequence[PolicyCaseResult]
) -> dict[str, str]:
    return {
        "baseline_results_sha256": policy_result_manifest_sha256(baseline),
        "candidate_results_sha256": policy_result_manifest_sha256(candidate),
    }
