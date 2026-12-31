"""Read-only skill-mining helper over execution archive metadata (Step B).

Extracts recurring multi-step tool sequences from owner-verified execution archive
metadata rows without exposing raw tool bodies or automatically creating skills.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from typing import Any, Iterable, Mapping

MAX_MINED_PATTERNS = 50
MIN_NGRAM = 2
MAX_NGRAM = 4


def mine_tool_patterns(
    rows: Iterable[Mapping[str, Any]],
    *,
    min_support: int = 3,
    max_ngram: int = MAX_NGRAM,
    max_patterns: int = MAX_MINED_PATTERNS,
) -> list[dict[str, Any]]:
    """Group execution metadata rows by (capsule_id, operation_id) and mine recurring tool sequences."""
    if type(min_support) is not int or not 2 <= min_support <= 50:
        raise ValueError("min_support must be an integer between 2 and 50")
    if type(max_ngram) is not int or not MIN_NGRAM <= max_ngram <= MAX_NGRAM:
        raise ValueError("max_ngram must be between 2 and 4")
    if type(max_patterns) is not int or not 1 <= max_patterns <= MAX_MINED_PATTERNS:
        raise ValueError("max_patterns must be between 1 and 50")

    grouped: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        tool_id = row.get("tool_id")
        if not isinstance(tool_id, str) or not tool_id:
            continue
        if str(row.get("status") or "") == "prepared":
            continue
        key = (str(row["capsule_id"]), str(row["operation_id"]))
        grouped[key].append(row)

    # Track distinct operations, success count, and bounded example metadata per tool n-gram.
    pattern_ops: dict[tuple[str, ...], set[str]] = defaultdict(set)
    pattern_total: dict[tuple[str, ...], int] = defaultdict(int)
    pattern_success: dict[tuple[str, ...], int] = defaultdict(int)
    pattern_examples: dict[tuple[str, ...], list[str]] = defaultdict(list)

    for (_capsule_id, operation_id), op_rows in sorted(grouped.items()):
        ordered = sorted(op_rows, key=lambda r: (str(r["stream_id"]), int(r["sequence"])))
        tools = [str(r["tool_id"]) for r in ordered]
        n = len(tools)
        for length in range(MIN_NGRAM, min(max_ngram, n) + 1):
            seen_in_op: set[tuple[str, ...]] = set()
            for idx in range(0, n - length + 1):
                seq = tuple(tools[idx : idx + length])
                window = ordered[idx : idx + length]
                all_ok = all(str(r.get("status")) == "succeeded" for r in window)
                pattern_total[seq] += 1
                if all_ok:
                    pattern_success[seq] += 1
                if seq not in seen_in_op:
                    seen_in_op.add(seq)
                    pattern_ops[seq].add(operation_id)
                if len(pattern_examples[seq]) < 3:
                    rid = str(window[0]["record_id"])
                    if rid not in pattern_examples[seq]:
                        pattern_examples[seq].append(rid)

    results: list[dict[str, Any]] = []
    for seq, ops in pattern_ops.items():
        support = len(ops)
        if support < min_support:
            continue
        total = max(1, pattern_total[seq])
        success_rate = round(pattern_success[seq] / total, 4)
        canonical = json.dumps(list(seq), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        pattern_id = "pat-" + hashlib.sha256(canonical).hexdigest()[:24]
        results.append(
            {
                "pattern_id": pattern_id,
                "tool_sequence": list(seq),
                "support": support,
                "occurrences": total,
                "success_rate": success_rate,
                "example_record_ids": pattern_examples[seq][:3],
                "operation_ids": sorted(ops)[:5],
            }
        )

    results.sort(key=lambda item: (-item["support"], -item["success_rate"], item["pattern_id"]))
    return results[:max_patterns]
