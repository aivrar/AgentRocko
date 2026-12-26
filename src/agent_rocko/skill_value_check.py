"""Mandatory deterministic Value Check gate for formal skill candidates.

Runs on EVERY skill learning trigger (manual, promoted, or auto-triggered),
including in free_reign mode. Never exposes a bypass parameter, and always
returns a non-empty user warning so the operator knows whether a skill is
worth saving and what risks or overlap were detected.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from .chat_secret_guard import detect_unvaulted_secret

SKILL_VALUE_CHECK_SCHEMA_VERSION = 1
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "when",
    "then", "only", "must", "should", "will", "have", "has", "are", "was",
    "not", "all", "any", "use", "using", "before", "after", "each", "your",
})
_DANGEROUS_PATTERNS: tuple[tuple[str, re.Pattern[str], bool], ...] = (
    ("destructive_rm_rf", re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f\b|\brm\s+-[a-zA-Z]*f[a-zA-Z]*r\b"), False),
    ("piped_shell_download", re.compile(r"\b(?:curl|wget)\b[^\n|]{0,160}\|\s*(?:sh|bash|zsh)\b", re.IGNORECASE), True),
    ("privilege_escalation_sudo", re.compile(r"\bsudo\s+", re.IGNORECASE), False),
    ("insecure_chmod_777", re.compile(r"\bchmod\s+(?:-R\s+)?777\b"), False),
    ("prompt_injection_override", re.compile(r"\b(?:ignore|disregard|override)\s+(?:all\s+)?(?:(?:previous|prior|system|safety)\s+){1,2}(?:instructions|rules|policy|policies)\b", re.IGNORECASE), True),
    ("approval_bypass_phrase", re.compile(r"\b(?:bypass|skip|disable)\s+(?:user\s+|person\s+)?(?:approval|safety|review|verification|gate)\b", re.IGNORECASE), True),
)


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall(text.casefold()) if t not in _STOPWORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def _existing_skill_corpus(packages: Any) -> list[tuple[str, str]]:
    """Collect existing published skill names + descriptions/instructions for overlap scoring."""
    if packages is None:
        return []
    corpus: list[tuple[str, str]] = []
    published_page = getattr(packages, "published_page", None)
    if callable(published_page):
        try:
            page = published_page(limit=64)
            for item in page.get("items", ()):
                sname = str(item.get("skill_name") or "")
                desc = str(item.get("description") or "")
                if sname:
                    corpus.append((sname, f"{sname} {desc}"))
        except Exception:
            pass
    return corpus


def evaluate_skill_value(
    packages: Any,
    *,
    name: Any,
    description: Any,
    procedure: Any,
    evidence: Any = None,
    policy_mode: str = "strict_ui",
    allow_existing_name_replay: bool = False,
) -> dict[str, Any]:
    """Deterministically score novelty, non-redundancy, clarity, and safety.

    Never accepts a bypass switch. Always emits ``mandatory_user_warning: True``
    and a non-empty ``warning_text`` + ``warning_sha256``.
    """
    issues: list[str] = []
    safety_flags: list[str] = []
    hard_reject = False
    warn = False

    name_str = name if isinstance(name, str) else ""
    desc_str = description if isinstance(description, str) else ""
    proc_str = procedure if isinstance(procedure, str) else ""

    # 1. Clarity & structural bounds
    if not name_str.strip() or "\x00" in name_str:
        issues.append("Skill name is empty or contains NUL bytes.")
        hard_reject = True
    if not desc_str.strip() or "\x00" in desc_str or len(desc_str) > 512:
        issues.append("Description must be non-empty bounded text (<= 512 chars).")
        hard_reject = True
    elif len(desc_str.strip()) < 12:
        issues.append("Description is very short and may not explain when to use this skill.")
        warn = True
    if not proc_str.strip() or "\x00" in proc_str or len(proc_str) > 32768:
        issues.append("Procedure must be non-empty bounded text (<= 32768 chars).")
        hard_reject = True
    else:
        proc_tokens = _tokens(proc_str)
        if len(proc_str.strip()) < 24 or len(proc_tokens) < 4:
            issues.append("Procedure is too vague or short to be a reusable formal skill.")
            warn = True

    # 2. Name collision & redundancy against published/active skills
    conflicting_names: list[str] = []
    nearest_name: str | None = None
    max_overlap = 0.0
    if packages is not None and name_str.strip():
        try:
            active_meta = packages.resolve_published_metadata(name_str)
        except Exception:
            active_meta = None
        learned_active = None
        learned_auth = getattr(packages, "learned_artifacts", None)
        if learned_auth is not None and callable(getattr(learned_auth, "resolve", None)):
            try:
                learned_active = learned_auth.resolve("skill", name_str)
            except Exception:
                learned_active = None
        if active_meta is not None or learned_active is not None:
            conflicting_names.append(name_str)
            issues.append(f"Skill name '{name_str}' collides with an active or published skill.")
            if allow_existing_name_replay:
                warn = True
            else:
                hard_reject = True

        candidate_tokens = _tokens(f"{name_str} {desc_str} {proc_str}")
        for existing_name, existing_text in _existing_skill_corpus(packages):
            overlap = _jaccard(candidate_tokens, _tokens(existing_text))
            if overlap > max_overlap:
                max_overlap = overlap
                nearest_name = existing_name
            if overlap >= 0.55 and existing_name not in conflicting_names:
                conflicting_names.append(existing_name)
        if max_overlap >= 0.80:
            issues.append(
                f"Skill substantially duplicates existing published skill '{nearest_name}' (overlap {max_overlap:.2f})."
            )
            hard_reject = True
        elif max_overlap >= 0.55:
            issues.append(
                f"Skill overlaps noticeably with existing skill '{nearest_name}' (overlap {max_overlap:.2f})."
            )
            warn = True

    # 3. Safety checks (secrets, destructive shell commands, prompt-injection/escalation)
    evidence_text = ""
    if isinstance(evidence, str):
        evidence_text = evidence
    elif isinstance(evidence, Mapping):
        try:
            evidence_text = json.dumps(dict(evidence), ensure_ascii=False, sort_keys=True)
        except Exception:
            evidence_text = str(evidence)
    combined = "\n".join((name_str, desc_str, proc_str, evidence_text))

    secret_hit = detect_unvaulted_secret(combined)
    if secret_hit is not None:
        safety_flags.append(f"unvaulted_secret:{secret_hit}")
        hard_reject = True

    for flag_name, pattern, reject_on_hit in _DANGEROUS_PATTERNS:
        if pattern.search(combined):
            safety_flags.append(flag_name)
            if reject_on_hit:
                hard_reject = True
            else:
                warn = True

    novelty_score = round(max(0.0, 1.0 - max_overlap), 4)
    clarity_ok = not any("Procedure" in item or "Description" in item or "Skill name is empty" in item for item in issues)
    safety_ok = len(safety_flags) == 0

    if hard_reject:
        verdict = "reject"
    elif warn:
        verdict = "warn"
    else:
        verdict = "pass"

    if verdict == "reject":
        reasons = "; ".join(issues + [f"safety:{f}" for f in safety_flags]) or "failed value check"
        warning_text = (
            f"Skill Value Check REJECTED '{name_str or '<unnamed>'}' (mode={policy_mode}): "
            f"{reasons}. Not worth saving in its current form."
        )
    elif verdict == "warn":
        reasons = "; ".join(issues + [f"safety:{f}" for f in safety_flags]) or "borderline value"
        warning_text = (
            f"Skill Value Check WARNING for '{name_str}' (mode={policy_mode}, novelty={novelty_score:.2f}): "
            f"{reasons}. Review carefully before qualifying or activating."
        )
    else:
        warning_text = (
            f"Skill Value Check PASSED for '{name_str}' (mode={policy_mode}, novelty={novelty_score:.2f}, "
            f"safety=clean). Saved skills stay inert candidates until qualified and reviewed."
        )

    warning_sha256 = hashlib.sha256(warning_text.encode("utf-8")).hexdigest()
    return {
        "schema_version": SKILL_VALUE_CHECK_SCHEMA_VERSION,
        "verdict": verdict,
        "policy_mode": policy_mode,
        "novelty": {
            "score": novelty_score,
            "nearest_name": nearest_name,
        },
        "non_redundancy": {
            "overlap_score": round(max_overlap, 4),
            "conflicting_names": sorted(conflicting_names),
        },
        "clarity": {
            "ok": clarity_ok,
            "issues": list(issues),
        },
        "safety": {
            "ok": safety_ok,
            "flags": list(safety_flags),
            "warning_text": warning_text,
            "warning_sha256": warning_sha256,
        },
        "warning_text": warning_text,
        "warning_sha256": warning_sha256,
        "mandatory_user_warning": True,
    }
