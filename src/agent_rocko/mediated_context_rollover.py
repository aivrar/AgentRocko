"""Exact, content-addressed projections of completed tool results.

Only completed exchanges after the immutable base request can be replaced.
Every replacement retains its receipts and provides exact archived recall.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

from .harness_artifacts import ImmutableHarnessArtifact, MAX_HARNESS_ARTIFACT_BYTES
from .model_provider import MAX_MODEL_MESSAGES
from .context_workspace_file import workspace_file_observation


ROLLOVER_EVENT = "mediated_model_turn.context_rollover"
RESULT_OVERFLOW_EVENT = "mediated_model_turn.result_overflow"
POLICY_EVENT = "mediated_model_turn.context_policy"
READ_TOOL_ID = "context.read_tool_result"
READ_TOOL_NAME = "context_read_tool_result"
MEDIA_TYPE = "application/vnd.agent-rocko.context-rollover+json"
MEDIA_TYPE_V2 = "application/vnd.agent-rocko.context-rollover.v2+json"
MEDIA_TYPE_V3 = "application/vnd.agent-rocko.context-rollover.v3+json"
MEDIA_TYPE_V4 = "application/vnd.agent-rocko.context-rollover.v4+json"
MEDIA_TYPE_V5 = "application/vnd.agent-rocko.context-rollover.v5+json"
MEDIA_TYPE_V6 = "application/vnd.agent-rocko.context-rollover.v6+json"
MEDIA_TYPE_V7 = "application/vnd.agent-rocko.context-rollover.v7+json"
MEDIA_TYPE_V8 = "application/vnd.agent-rocko.context-rollover.v8+json"
MEDIA_TYPE_V9 = "application/vnd.agent-rocko.context-rollover.v9+json"
MEDIA_TYPE_V10 = "application/vnd.agent-rocko.context-rollover.v10+json"
MEDIA_TYPE_V11 = "application/vnd.agent-rocko.context-rollover.v11+json"
MEDIA_TYPE_V12 = "application/vnd.agent-rocko.context-rollover.v12+json"
MEDIA_TYPE_V13 = "application/vnd.agent-rocko.context-rollover.v13+json"
MEDIA_TYPE_V14 = "application/vnd.agent-rocko.context-rollover.v14+json"
MEDIA_TYPE_V15 = "application/vnd.agent-rocko.context-rollover.v15+json"
MEDIA_TYPE_V16 = "application/vnd.agent-rocko.context-rollover.v16+json"
MEDIA_TYPE_V17 = "application/vnd.agent-rocko.context-rollover.v17+json"
MEDIA_TYPE_V18 = "application/vnd.agent-rocko.context-rollover.v18+json"
MEDIA_TYPE_V19 = "application/vnd.agent-rocko.context-rollover.v19+json"
MEDIA_TYPE_V20 = "application/vnd.agent-rocko.context-rollover.v20+json"
MEDIA_TYPE_V21 = "application/vnd.agent-rocko.context-rollover.v21+json"
MEDIA_TYPE_V22 = "application/vnd.agent-rocko.context-rollover.v22+json"
MEDIA_TYPE_V23 = "application/vnd.agent-rocko.context-rollover.v23+json"
MEDIA_TYPE_V24 = "application/vnd.agent-rocko.context-rollover.v24+json"
MEDIA_TYPE_V25 = "application/vnd.agent-rocko.context-rollover.v25+json"
MEDIA_TYPE_V26 = "application/vnd.agent-rocko.context-rollover.v26+json"
MEDIA_TYPE_V27 = "application/vnd.agent-rocko.context-rollover.v27+json"
MEDIA_TYPE_V28 = "application/vnd.agent-rocko.context-rollover.v28+json"
MEDIA_TYPE_V29 = "application/vnd.agent-rocko.context-rollover.v29+json"
MEDIA_TYPE_V30 = "application/vnd.agent-rocko.context-rollover.v30+json"
MEDIA_TYPE_V31 = "application/vnd.agent-rocko.context-rollover.v31+json"
MEDIA_TYPE_V32 = "application/vnd.agent-rocko.context-rollover.v32+json"
MEDIA_TYPE_V33 = "application/vnd.agent-rocko.context-rollover.v33+json"
MEDIA_TYPE_V34 = "application/vnd.agent-rocko.context-rollover.v34+json"
MEDIA_TYPE_V35 = "application/vnd.agent-rocko.context-rollover.v35+json"
MEDIA_TYPE_V36 = "application/vnd.agent-rocko.context-rollover.v36+json"
MEDIA_TYPE_V37 = "application/vnd.agent-rocko.context-rollover.v37+json"
MEDIA_TYPE_V38 = "application/vnd.agent-rocko.context-rollover.v38+json"
MEDIA_TYPE_V39 = "application/vnd.agent-rocko.context-rollover.v39+json"
MEDIA_TYPE_V40 = "application/vnd.agent-rocko.context-rollover.v40+json"
MEDIA_TYPE_V41 = "application/vnd.agent-rocko.context-rollover.v41+json"  # Source281: the UTC date in host status.
MEDIA_TYPE_V42 = "application/vnd.agent-rocko.context-rollover.v42+json"  # Source284: every result has a number.
MEDIA_TYPE_V43 = "application/vnd.agent-rocko.context-rollover.v43+json"  # Source349a: named tools stay on the page.
MEDIA_TYPE_V44 = "application/vnd.agent-rocko.context-rollover.v44+json"  # ctxfit1: consecutive reads of one result fold.
MEDIA_TYPE_V45 = "application/vnd.agent-rocko.context-rollover.v45+json"
MEDIA_TYPE_V46 = "application/vnd.agent-rocko.context-rollover.v46+json"
CURRENT_CONTEXT_VERSION = 46
RECALL_PAGE_CHARS = 32768
MAX_CHAT_RESULT_PAGES = 4
MAX_RESULT_NUMBER = 64  # Through v41; see result_number_limit.
MAX_NUMBERED_RESULTS = 255  # V42 onward; independent of the number of history rows.
MAX_READ_OBSERVATION_BYTES = 768


class ContextRolloverCapacityError(ValueError):
    """Required exact messages cannot fit even after replacing tool bodies."""


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def media_type(version):
    if type(version) is not int or version not in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46):
        raise ValueError("unsupported context version")
    return {1: MEDIA_TYPE, 2: MEDIA_TYPE_V2, 3: MEDIA_TYPE_V3, 4: MEDIA_TYPE_V4,
            5: MEDIA_TYPE_V5, 6: MEDIA_TYPE_V6, 7: MEDIA_TYPE_V7, 8: MEDIA_TYPE_V8,
            9: MEDIA_TYPE_V9, 10: MEDIA_TYPE_V10, 11: MEDIA_TYPE_V11, 12: MEDIA_TYPE_V12, 13: MEDIA_TYPE_V13, 14: MEDIA_TYPE_V14, 15: MEDIA_TYPE_V15, 16: MEDIA_TYPE_V16, 17: MEDIA_TYPE_V17, 18: MEDIA_TYPE_V18, 19: MEDIA_TYPE_V19, 20: MEDIA_TYPE_V20, 21: MEDIA_TYPE_V21, 22: MEDIA_TYPE_V22, 23: MEDIA_TYPE_V23, 24: MEDIA_TYPE_V24, 25: MEDIA_TYPE_V25, 26: MEDIA_TYPE_V26, 27: MEDIA_TYPE_V27, 28: MEDIA_TYPE_V28, 29: MEDIA_TYPE_V29, 30: MEDIA_TYPE_V30, 31: MEDIA_TYPE_V31, 32: MEDIA_TYPE_V32, 33: MEDIA_TYPE_V33, 34: MEDIA_TYPE_V34, 35: MEDIA_TYPE_V35, 36: MEDIA_TYPE_V36, 37: MEDIA_TYPE_V37, 38: MEDIA_TYPE_V38, 39: MEDIA_TYPE_V39, 40: MEDIA_TYPE_V40, 41: MEDIA_TYPE_V41, 42: MEDIA_TYPE_V42, 43: MEDIA_TYPE_V43, 44: MEDIA_TYPE_V44, 45: MEDIA_TYPE_V45, 46: MEDIA_TYPE_V46}[version]


def projection_version(payload):
    if "context_version" not in payload:
        return 1
    if type(payload["context_version"]) is not int or payload["context_version"] not in (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46):
        raise ValueError("unsupported context projection version")
    return payload["context_version"]


def read_artifact(store, reference, *, version=1):
    artifact = ImmutableHarnessArtifact(**dict(reference))
    # The general artifact store checks bytes and paths. Also bind the ID to
    # its digest before exposing it as a callable recall reference.
    if (artifact.artifact_id != "sha256:" + artifact.sha256
            or artifact.relative_path != f"blobs/sha256/{artifact.sha256[:2]}/{artifact.sha256}"
            or artifact.media_type != media_type(version)
            or type(artifact.size_bytes) is not int
            or not 1 <= artifact.size_bytes <= MAX_HARNESS_ARTIFACT_BYTES):
        raise ValueError("context artifact ID differs from its digest")
    return store.read(artifact)


def result_number_limit(version):
    """The highest archived result number a context version can give.

    V42 (Source284) raised this to cover every call an owner turn can make (up to 128).
    The limit is independent of history length. Earlier versions keep 64 for exact replay.
    """
    media_type(version)
    return MAX_RESULT_NUMBER if version < 42 else MAX_NUMBERED_RESULTS


def eligible_indexes(rows, base_count):
    if type(base_count) is not int or not 1 <= base_count <= len(rows) <= MAX_MODEL_MESSAGES:
        raise ValueError("context source message count is invalid")
    pending = []
    seen = set()
    indexes = []
    for index in range(base_count, len(rows)):
        row = rows[index]
        if row["role"] == "assistant":
            if pending or not row.get("tool_calls"):
                raise ValueError("context source contains an incomplete tool group")
            pending = [call["id"] for call in row["tool_calls"]]
            if len(set(pending)) != len(pending) or seen.intersection(pending):
                raise ValueError("context source has duplicate tool calls")
            seen.update(pending)
        elif row["role"] == "tool":
            if not pending or row.get("tool_call_id") != pending.pop(0):
                raise ValueError("context source has an unmatched tool result")
            indexes.append(index)
        else:
            raise ValueError("context source tail contains new authority")
    if pending:
        raise ValueError("context source has unresolved tool calls")
    return indexes


def resource_facts(body):
    """Small host observation that survives archiving a resource snapshot with a large broker ledger."""
    if not isinstance(body, dict) or body.get("capability_id") != "resources.read" or body.get("ok") is not True:
        return {}
    result = body.get("result")
    if not isinstance(result, dict):
        return {}
    host = result.get("host", result)
    if not isinstance(host, dict):
        return {}
    return {key: host[key] for key in ("observed_at_ns", "state_filesystem_free_bytes", "ram_available_bytes",
                                        "ram_total_bytes", "logical_cpu_count")
            if key in host and (type(host[key]) is int or host[key] is None)}


def reference_row(row, artifact, *, version=1, result_number=None, payload=None):
    media_type(version)
    if payload is None:
        payload = json.loads(row["content"])
    if (not isinstance(payload, dict) or "receipt" not in payload
            or "status" not in payload or "result" not in payload):
        raise ValueError("context tool result lacks its exact receipt")
    # Failures retain the exact failure text and error code as well as receipt.
    if version >= 45 and (facts := resource_facts(payload["result"])):
        payload["observed_host"] = facts
    payload["result"] = None
    payload["archived_result"] = {
        "notice": "Exact tool message archived for context capacity; no semantic summary. "
                  "Use context_read_tool_result to read exact text pages. Do not repeat the effect.",
        "artifact_id": artifact["artifact_id"],
        "sha256": artifact["sha256"],
        "size_bytes": artifact["size_bytes"],
    }
    if version >= 2:
        if type(result_number) is not int or not 1 <= result_number <= result_number_limit(version):
            raise ValueError("invalid archived result number")
        payload["archived_result"] = {
            "result": result_number,
            "notice": "Exact result saved. Read with context_read_tool_result using this result number, "
                      "offset 0, limit 2048. Follow next_offset. Do not repeat effects.",
            "size_bytes": artifact["size_bytes"],
        }
    if version >= 4:
        # Instructions belong once in the required reader definition. Preserve
        # every receipt and stable result number without repeating that prose.
        del payload["archived_result"]["notice"]
    return {**row, "content": encoded(payload).decode("utf-8")}


def protected_reader_indexes(rows, base_count):
    """A just-completed exact read must reach the next model exchange intact."""
    eligible_indexes(rows, base_count)
    assistants = [index for index in range(base_count, len(rows))
                  if rows[index]["role"] == "assistant"]
    if not assistants:
        return set()
    latest = assistants[-1]
    reader_ids = {call["id"] for call in rows[latest]["tool_calls"]
                  if call["function"]["name"] == READ_TOOL_NAME}
    return {index for index in range(latest + 1, len(rows))
            if rows[index]["role"] == "tool" and rows[index]["tool_call_id"] in reader_ids}


def _exchange_archive(assistant, result, *, include_transport=True):
    """The reader's exact text includes arguments, assistant text and receipt."""
    call = next(call for call in assistant["tool_calls"] if call["id"] == result["tool_call_id"])
    if not include_transport:
        call = {key: call[key] for key in ("id", "type", "function")}
    return {"role": "tool", "tool_call_id": result["tool_call_id"],
            "content": encoded({"assistant_content": assistant["content"],
                               "tool_call": call, "tool_result": result}).decode("utf-8")}


def _archive_reference(row, version):
    raw = encoded(row)
    sha = hashlib.sha256(raw).hexdigest()
    return ImmutableHarnessArtifact("sha256:" + sha, sha, len(raw), media_type(version),
                                    f"blobs/sha256/{sha[:2]}/{sha}").as_dict()


def _store_archive_row(store, row, reference, *, version):
    if store.put_bytes(encoded(row), media_type=media_type(version)).as_dict() != reference:
        raise ValueError("context exchange archive identity differs")
    return reference


def store_tool_result_archive(store, assistant, result, *, version):
    """Keep the same exact text and artifact identity as an in-turn rollover."""
    row = _exchange_archive(assistant, result, include_transport=False) if version >= 5 else result
    return _store_archive_row(store, row, _archive_reference(row, version), version=version)


def result_head_present(content):
    return ('"result_head":' in content and '"result_overflow":' in content
            and bool(json.loads(content).get("result_head")))


def _without_result_head(row, payload):
    payload.pop("result_head", None)
    payload["result_overflow"]["head_bytes"] = 0
    return {**row, "content": encoded(payload).decode("utf-8")}


def without_result_heads(messages, base_count):
    projected = list(messages)
    for index in range(base_count, len(messages)):
        message = messages[index]
        if message.role == "tool" and result_head_present(message.content):
            row = _without_result_head(message.as_dict(), json.loads(message.content))
            projected[index] = replace(message, content=row["content"])
    return projected if projected != list(messages) else None


def _read_pages(assistant, group_rows, reader_ends=None):
    """ctxfit1 (v44): for a finished group made only of successful context reads of ONE saved text, its identity
    (number, view) and each page's shown bounds, total, continuation, and shortening flag; else None.
    The view picks the namespace and the text: task_source numbers are separate from archived results, and auto and
    exchange are different texts of one result, so only reads with the same number AND view are the same text."""
    calls = assistant["tool_calls"]
    if not calls or len(calls) != len(group_rows) or any(c["function"]["name"] != READ_TOOL_NAME for c in calls):
        return None
    target, pages = None, []
    for call, row in zip(calls, group_rows):
        try:
            arguments = json.loads(call["function"]["arguments"])
            identity = (arguments["result"], arguments.get("view", "auto"))
            page = json.loads(row["content"])["result"]
            start, text = page["offset"], page["text"]
        except (ValueError, TypeError, KeyError, AttributeError):
            return None
        if type(identity[0]) is not int or not isinstance(identity[1], str) \
                or (target is not None and identity != target) or type(start) is not int or not isinstance(text, str):
            return None
        target = identity
        end = start + len(text)
        shown_end = reader_ends.get(call["id"]) if reader_ends else None
        if shown_end is not None and not start <= shown_end < end:
            raise ValueError("shortened context reader range differs from exact source")
        pages.append((start, end if shown_end is None else shown_end,
                      page.get("total_characters"), page.get("next_offset"), shown_end is not None))
    return target, pages


def _fold_details(target, pages, version):
    """ctxfit1 (v44): one model-visible row for consecutive reads of one archived result: which result, how many
    reads, the character ranges read (merged), and where the next unread character is. No page text."""
    ranges = []
    for start, end, *_ in sorted(pages, key=lambda page: page[:2]):
        if ranges and start <= ranges[-1][1]:
            ranges[-1][1] = max(ranges[-1][1], end)
        else:
            ranges.append([start, end])
    total, following = pages[-1][2], pages[-1][3]
    shortened_end = min((end for _, end, _, _, shortened in pages if shortened), default=None)
    if shortened_end is not None:
        # A later read can cover a shortened page's gap or start past it.
        following = next(end for start, end in ranges if start <= shortened_end <= end)
        if following == total:
            following = None
    number, view = target
    return {
        "result": number, "view": view, "reads": len(pages), "ranges": ranges,
        "characters_read": sum(end - start for start, end in ranges),
        **({"total_characters": total} if type(total) is int else {}),
        "next_offset": following if type(following) is int else None,
        "notice": ("Page text for the listed character ranges [start, end) was dropped. "
                   "Use the facts still visible or another available tool." if version >= 46 else
                   "Earlier pages of this result were read; their text is not repeated here. "
                   "Read again with context_read_tool_result if you need it."),
    }


def _fold_row(target, pages, version):
    details = _fold_details(target, pages, version)
    return {"role": "assistant", "content": encoded({"folded_context_reads": details}).decode("utf-8")}


def _exchange_projection(rows, base_count, indexes, version, *, reader_ends=None):
    """Deterministically replace whole finished groups; never synthesize calls."""
    if version < 46:
        reader_ends = None
    eligible = eligible_indexes(rows, base_count)
    numbers = {index: number for number, index in enumerate(eligible, 1)}
    selected = set(indexes)
    projected = list(rows[:base_count])
    archived = {}
    start = base_count
    folded = None  # v44: (index in projected, result, pages) of the fold row just appended.
    while start < len(rows):
        assistant = rows[start]
        end = start + 1 + len(assistant["tool_calls"])
        group = set(range(start + 1, end))
        if selected.intersection(group):
            latest = version >= 7 and end == len(rows)
            if not group.issubset(selected) and not (latest and version >= 9):
                raise ValueError("context projection splits a completed tool group")
            receipts = []
            if latest:
                # Keep the model waiting for an answer to its real tool calls.
                # An assistant-only tail can be treated as response prefill by
                # local templates and immediately terminate generation.
                projected.append(assistant)
            for index in range(start + 1, end):
                if index not in selected:
                    # V9 may retain individual latest answers, but keeps the
                    # real assistant and every call/result pair in order.
                    projected.append(rows[index])
                    continue
                row = rows[index]
                receipt = json.loads(row["content"])
                if "result_overflow" in receipt:
                    # This call already owns its result number. Keep its recall
                    # instructions instead of archiving the shortened message.
                    replacement = _without_result_head(row, receipt)
                else:
                    bundle = _exchange_archive(assistant, row)
                    reference = _archive_reference(bundle, version)
                    number = numbers[index]
                    archived[number] = (reference, bundle)
                    replacement = reference_row(row, reference, version=version, result_number=number, payload=receipt)
                if latest:
                    projected.append(replacement)
                receipts.append({"tool_call_id": rows[index]["tool_call_id"],
                                 "tool_name": assistant["tool_calls"][index - start - 1]["function"]["name"],
                                 **receipt})
            reads = (_read_pages(assistant, rows[start + 1:end], reader_ends)
                     if version >= 44 and not latest and group.issubset(selected) else None)
            if reads is not None:
                # ctxfit1: every finished read of the same result, back to back, is one row. A read's exchange is
                # still archived under its own number; only the view folds. Same rule at every window size.
                target, pages = reads
                if folded is not None and folded[0] == len(projected) - 1 and folded[1] == target:
                    pages = folded[2] + pages
                    projected[-1] = _fold_row(target, pages, version)
                else:
                    projected.append(_fold_row(target, pages, version))
                folded = (len(projected) - 1, target, pages)
            elif not latest:
                if version >= 46:
                    # Mixed batches cannot fold as a group. Identify each omitted page on its receipt.
                    for call, row, receipt in zip(assistant["tool_calls"], rows[start + 1:end], receipts):
                        read = _read_pages({"tool_calls": [call]}, [row], reader_ends)
                        if read is not None:
                            target, pages = read
                            receipt["folded_context_reads"] = _fold_details(target, pages, version)
                projected.append({"role": "assistant", "content": encoded({
                    "archived_tool_exchange": receipts,
                }).decode("utf-8")})
        else:
            projected.extend(rows[start:end])
        start = end
    return projected, archived


def _exchange_indexes(rows, base_count, *, version=5):
    candidates = eligible_indexes(rows, base_count)
    protected = protected_reader_indexes(rows, base_count)
    if protected and version >= 13:
        # Latest groups already support individual replacements (v9). Only
        # exact recall answers must survive; unrelated large results may archive.
        return [index for index in candidates if index not in protected]
    if protected:
        # Protect the whole latest group to preserve API call/result pairing.
        latest = max(index for index in range(base_count, len(rows))
                     if rows[index]["role"] == "assistant")
        return [index for index in candidates if index < latest]
    return candidates


def _compact_archived_reads(projected, base_count):
    """Keep locators and shown ranges for completed discovery and recall under pressure.

    The exact receipts stay in the archived exchanges. Live call/result pairs,
    failures and other tools keep their full receipts in the projection.
    """
    compacted = list(projected)
    changed = False
    for index in range(base_count, len(projected)):
        row = projected[index]
        if row["role"] != "assistant" or row.get("tool_calls"):
            continue
        payload = json.loads(row["content"])
        compacted_row = False
        for receipt in payload.get("archived_tool_exchange", ()):
            if (receipt.get("tool_name") not in ("tool_catalog_page", "tool_schema", READ_TOOL_NAME)
                    or receipt.get("status") != "succeeded" or "archived_result" not in receipt):
                continue
            for key in ("receipt", "result", "schema_version"):
                receipt.pop(key, None)
            if "folded_context_reads" in receipt:
                receipt["folded_context_reads"].pop("notice", None)
            compacted_row = True
        if compacted_row:
            compacted[index] = {**row, "content": encoded(payload).decode("utf-8")}
            changed = True
    return compacted if changed else None


def minimum_projection_rows(messages, base_count, *, version):
    """Preview the smallest legal projection without writing any artifacts."""
    rows = [message.as_dict() for message in messages]
    indexes = _exchange_indexes(rows, base_count, version=version)
    projected, _ = _exchange_projection(rows, base_count, indexes, version)
    if version >= 46:
        return _compact_archived_reads(projected, base_count) or projected
    return projected


def fresh_projection_rows(messages, base_count, *, version, complete_groups=1, workspace_reads=False, workspace_read_limit=None, reserve_read_observations=False):
    """Size the existing projection with its complete newest results retained.

    No artifact is written. V28 sizes fresh siblings beside protected exact
    archive pages; earlier versions retain their original minimum projection.
    A separately saved reply-budget policy may reserve one previous group too.
    """
    if type(complete_groups) is not int or complete_groups not in (1, 2):
        raise ValueError("unsupported recent exchange count")
    if type(workspace_reads) is not bool or (workspace_reads and version < 32):
        raise ValueError("unsupported workspace read window")
    if type(reserve_read_observations) is not bool or (reserve_read_observations and not workspace_reads):
        raise ValueError("unsupported read-observation reservation")
    if workspace_read_limit is not None and (type(workspace_read_limit) is not int
            or workspace_read_limit != 2 or not workspace_reads):
        raise ValueError("unsupported workspace read target limit")
    rows = [message.as_dict() for message in messages]
    indexes = _exchange_indexes(rows, base_count, version=version)
    if version >= 28 or not protected_reader_indexes(rows, base_count):
        starts = [i for i in range(base_count, len(rows)) if rows[i]["role"] == "assistant"]
        latest = starts[-complete_groups] if len(starts) >= complete_groups else (starts[0] if starts else len(rows))
        if workspace_reads:
            # Retain the contiguous window through the newest successful read
            # of each exact target, including intervening effects and receipts.
            # Never stitch pages, replace old content, or merge by path alone.
            newest = {}
            for start in starts:
                for number, call in enumerate(rows[start]["tool_calls"], start + 1):
                    if call["function"]["name"] != "application_workspaces_file":
                        continue
                    payload = json.loads(rows[number]["content"])
                    observed = (workspace_file_observation(payload.get("result"))
                                if payload.get("status") == "succeeded" else None)
                    if observed is None:
                        continue
                    identity = observed[1]
                    key = encoded([json.loads(call["function"]["arguments"]),
                                   identity["experiment_id"], identity["path"],
                                   identity["start_line"], identity["full_content"]])
                    newest[key] = start
            if newest:
                targets = sorted(newest.values(), reverse=True)
                if workspace_read_limit is not None:
                    targets = targets[:workspace_read_limit]
                latest = min(latest, min(targets))
        indexes = [i for i in indexes if i < latest]
    projected = _exchange_projection(rows, base_count, indexes, version)[0]
    if complete_groups == 2:
        # Existing projection retains bounded completion receipts before older
        # whole exchanges. Charge those too so they cannot crowd the previous
        # result back out after allocating its reply space. If the combined
        # target cannot fit, the caller keeps the latest-only policy.
        projected = _with_completion_observations(projected, rows, base_count,
                                                  MAX_HARNESS_ARTIFACT_BYTES, version=version)
    if workspace_read_limit is not None or reserve_read_observations:
        # The runtime adds bounded earlier-read observations before restoring
        # full exchanges. Reserve those exact rows too, so their metadata cannot
        # crowd the recent pair out after allocating the reply allowance.
        projected = _with_read_observations(projected, rows, base_count,
                                           MAX_HARNESS_ARTIFACT_BYTES, version=version)
    return projected


def failed_test_projection_rows(messages, base_count, *, version):
    """Reserve an exact recent failed check and the intervening repair history.

    A later completed check supersedes this preference. It changes only sizing
    for newly saved reply policies, never the projector, authority or old runs.
    Oversized windows remain optional; logs are never shortened or synthesized.
    """
    if version < 32:
        raise ValueError("unsupported failed-test window")
    rows = [message.as_dict() for message in messages]
    starts = [i for i in range(base_count, len(rows)) if rows[i]["role"] == "assistant"]
    allowed = {"application_workspaces_run_tests": "workspaces.manage",
               "application_workspaces_test_result": "workspaces.read"}
    failed = None
    for start in reversed(starts):
        for number, call in reversed(list(enumerate(rows[start]["tool_calls"], start + 1))):
            capability = allowed.get(call["function"]["name"])
            if capability is None:
                continue
            payload = json.loads(rows[number]["content"])
            wrapper = payload.get("result")
            if (payload.get("status") != "succeeded" or not isinstance(wrapper, dict)
                    or wrapper.get("ok") is not True or wrapper.get("status") != 200
                    or wrapper.get("capability_id") != capability):
                continue
            body = wrapper.get("result")
            if (not isinstance(body, dict) or body.get("state") not in ("completed", "failed")
                    or type(body.get("returncode")) is not int
                    or not isinstance(body.get("run_id"), str)
                    or not isinstance(body.get("record_sha256"), str)):
                continue
            if body["returncode"] == 0 or not isinstance(body.get("log_tail"), str):
                return None
            failed = start
            break
        if failed is not None:
            break
    # The ordinary two-group candidate already includes recent checks.
    if failed is None or failed >= (starts[-2] if len(starts) >= 2 else starts[0]):
        return None
    boundary = failed
    indexes = [i for i in _exchange_indexes(rows, base_count, version=version) if i < boundary]
    projected = _exchange_projection(rows, base_count, indexes, version)[0]
    projected = _with_completion_observations(projected, rows, base_count,
                                               MAX_HARNESS_ARTIFACT_BYTES, version=version)
    return _with_read_observations(projected, rows, base_count,
                                   MAX_HARNESS_ARTIFACT_BYTES, version=version)


def _restore_latest_results(projected, rows, replaced, base_count, budget):
    """Restore whole fitting latest results in call order, with exact row costs."""
    size = len(encoded(projected))
    latest = max((i for i in range(base_count, len(rows))
                  if rows[i]["role"] == "assistant"), default=len(rows))
    for index in range(latest + 1, len(rows)):
        if index not in replaced:
            continue
        # Overflow heads are optional once the exact request required a rollover.
        if result_head_present(rows[index]["content"]):
            continue
        position = index - len(rows)
        delta = len(encoded(rows[index])) - len(encoded(projected[position]))
        if size + delta <= budget:
            projected[position] = rows[index]
            replaced.remove(index)
            size += delta


SHORTENED_PAGE_NOTE = "Shortened to fit this request. Continue this result at next_offset."


def remember_shown_reader_ends(messages, reader_ends):
    """Keep the end offsets of shortened pages from observed model requests."""
    reader_ids = set()
    for message in messages:
        if message.role == "assistant":
            reader_ids.update(call.call_id for call in message.tool_calls if call.name == READ_TOOL_NAME)
        elif (message.role == "tool" and message.tool_call_id in reader_ids
              and (SHORTENED_PAGE_NOTE in message.content or message.tool_call_id in reader_ends)):
            page = json.loads(message.content).get("result")
            if not isinstance(page, dict) or not isinstance(page.get("text"), str) or type(page.get("offset")) is not int:
                continue
            if page.get("context_note") == SHORTENED_PAGE_NOTE:
                reader_ends[message.tool_call_id] = page["offset"] + len(page["text"])
            else:
                reader_ends.pop(message.tool_call_id, None)


def _shortened_reader_pages(projected, rows, base_count, budget):
    """V46: fit a just-completed batch of exact reader pages that no longer fits the next request.

    Pages are sized when they run, but the following request can have less room (a longer host
    note, a different reply ceiling, several large pages in one batch). Rather than failing the
    turn, every protected page keeps its receipt and its leading text up to one shared character
    ceiling when doing so saves space. next_offset names the first unshown character of the
    same saved result, so the model continues there. The saved result stays exact.
    Deterministic from (rows, budget) so validation rebuilds it identically. None when even
    empty pages cannot fit, or when no page can be shortened.
    """
    pages = []
    for index in sorted(protected_reader_indexes(rows, base_count)):
        payload = json.loads(rows[index]["content"])
        page = payload.get("result")
        if (payload.get("status") != "succeeded" or "result_overflow" in payload or not isinstance(page, dict)
                or not isinstance(page.get("text"), str) or type(page.get("offset")) is not int
                or type(page.get("total_characters")) is not int):
            continue
        pages.append((index - len(rows), rows[index], len(encoded(rows[index])), payload, page))
    if not pages:
        return None

    def candidate(limit):
        shortened = list(projected)
        for position, row, full_size, payload, page in pages:
            text = page["text"]
            if len(text) <= limit:
                continue
            end = page["offset"] + limit
            body = {**payload, "result": {**page, "text": text[:limit], "complete": False,
                                          "next_offset": end if end < page["total_characters"] else None,
                                          "context_note": SHORTENED_PAGE_NOTE}}
            clipped = {**row, "content": encoded(body).decode("utf-8")}
            if len(encoded(clipped)) < full_size:
                shortened[position] = clipped
        return shortened

    if len(encoded(candidate(0))) > budget:
        return None
    low, high = 0, max(len(page["text"]) for *_, page in pages)
    while low < high:
        middle = (low + high + 1) // 2
        if len(encoded(candidate(middle))) <= budget:
            low = middle
        else:
            high = middle - 1
    return candidate(low)


def partial_fresh_projection_rows(messages, base_count, budget, *, version):
    """Size only whole fitting siblings using the projection's same restoration.

    None means no additional result can be retained, so shrinking the reply
    would buy no source evidence. This preview writes no archive artifacts.
    """
    rows = [message.as_dict() for message in messages]
    replaced = _exchange_indexes(rows, base_count, version=version)
    projected = _exchange_projection(rows, base_count, replaced, version)[0]
    count = len(replaced)
    _restore_latest_results(projected, rows, replaced, base_count, budget)
    return projected if len(replaced) < count else None


def schema_budget_messages(messages, base_count, *, version=5):
    """Keep schemas for every group that v5 will leave unarchived."""
    rows = [message.as_dict() for message in messages]
    indexes = set(_exchange_indexes(rows, base_count, version=version))
    if version >= 7:
        latest = max((index for index in range(base_count, len(rows))
                      if rows[index]["role"] == "assistant"), default=len(rows))
        indexes = {index for index in indexes if index < latest}
    return [message for index, message in enumerate(messages)
            if index < base_count or (index not in indexes
                and not (message.role == "assistant" and index + 1 in indexes))]


def _render_completion_observation(body):
    """Copy bounded exact render facts; inconsistent delivery metadata is omitted."""
    def identifier(value):
        return (isinstance(value, str) and 1 <= len(value) <= 256
                and value.isascii() and all(c.isalnum() or c in "-_." for c in value))

    def sha256(value):
        return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)

    def artifact_id(value):
        return isinstance(value, str) and value.startswith("sha256:") and sha256(value[7:])

    operation = body.get("operation")
    if (not isinstance(operation, dict) or type(operation.get("schema_version")) is not int
            or operation["schema_version"] != 1 or operation.get("capability_id") != "vme.render"
            or operation.get("action") != "render" or not identifier(operation.get("operation_id"))
            or not identifier(operation.get("state")) or not sha256(operation.get("project_sha256"))):
        return None
    fields = ("operation_id", "state", "project_revision", "project_sha256", "revision", "updated_at_ns")
    if any(type(operation.get(key)) is not int or not 0 <= operation[key] <= 2**63 - 1
           for key in ("project_revision", "revision", "updated_at_ns")):
        return None
    observed = {key: operation[key] for key in fields}
    if operation["state"] != "completed":
        return observed  # Past status only; never a terminal result or permission to retry.
    result = operation.get("result")
    if not isinstance(result, dict) or result.get("operation_id") != operation["operation_id"]:
        return None
    artifact, project = result.get("output_artifact"), result.get("project")
    validation, review = result.get("technical_validation"), result.get("perceptual_review")
    if (not isinstance(artifact, dict) or not sha256(artifact.get("sha256"))
            or artifact.get("artifact_id") != "sha256:" + artifact["sha256"]
            or artifact.get("producer") != "agent-rocko.vme.render"
            or artifact.get("operation_id") != operation["operation_id"]
            or artifact.get("media_type") != "video/mp4"
            or type(artifact.get("size_bytes")) is not int or not 1 <= artifact["size_bytes"] <= 2**63 - 1
            or not isinstance(project, dict) or type(project.get("revision")) is not int
            or project["revision"] != operation["project_revision"]
            or project.get("sha256") != operation["project_sha256"]
            or not isinstance(validation, dict) or type(validation.get("valid")) is not bool
            or not isinstance(review, dict) or not identifier(review.get("status"))
            or not artifact_id(result.get("processing_receipt_artifact_id"))):
        return None
    observed["result"] = {
        "operation_id": result["operation_id"],
        "output_artifact": {key: artifact[key] for key in ("artifact_id", "sha256", "size_bytes", "media_type")},
        "project": {key: project[key] for key in ("revision", "sha256")},
        "technical_validation": {"valid": validation["valid"]},
        "perceptual_review": {"status": review["status"]},
        "processing_receipt_artifact_id": result["processing_receipt_artifact_id"],
    }
    return observed


def _audio_completion_observation(body):
    """Copy exact native audio delivery facts; omit inconsistent/nonterminal results."""
    if body.get("capability_id") == "vme.audio":
        if (type(body.get("schema_version")) is not int or body["schema_version"] != 1
                or body.get("state") != "completed"
                or body.get("action") != "generate" or not isinstance(body.get("result"), dict)
                or body["result"].get("operation_id") != body.get("operation_id")):
            return None
        body = body["result"]
    operation_id = body.get("operation_id")
    if (not isinstance(operation_id, str) or not 1 <= len(operation_id) <= 160
            or not operation_id.isascii() or not operation_id[0].isalnum()
            or not all(c.isalnum() or c in "-_.:/" for c in operation_id)):
        return None
    artifact, validation, review = (body.get(key) for key in
                                   ("artifact", "technical_validation", "perceptual_review"))
    if not all(isinstance(value, dict) for value in (artifact, validation, review)):
        return None
    sha = artifact.get("sha256")
    if (not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha)
            or artifact.get("artifact_id") != "sha256:" + sha
            or artifact.get("producer") != "agent-rocko.vme.audiogen"
            or artifact.get("operation_id") != operation_id
            or artifact.get("media_type") != "audio/wav"
            or type(artifact.get("size_bytes")) is not int or not 1 <= artifact["size_bytes"] <= 2**63 - 1
            or validation.get("valid") is not True or validation.get("sha256") != sha
            or type(validation.get("size_bytes")) is not int
            or validation["size_bytes"] != artifact["size_bytes"]
            or review.get("status") != "not_run"):
        return None
    plan = body.get("plan")
    if (not isinstance(plan, dict) or not isinstance(plan.get("backend"), str)
            or plan.get("backend") not in {"numpy", "fluidsynth"}
            or not isinstance(plan.get("style_id"), str) or not 1 <= len(plan["style_id"]) <= 128
            or type(plan.get("duration_s")) not in (int, float) or not 0 < plan["duration_s"] <= 14400):
        return None
    return {
        "operation_id": operation_id, "state": "completed",
        "artifact": {key: artifact[key] for key in ("artifact_id", "sha256", "size_bytes", "media_type")},
        "plan": {key: plan[key] for key in ("backend", "style_id", "duration_s")},
        "technical_validation": {"valid": True}, "perceptual_review": {"status": "not_run"},
    }


def _omni_audio_completion_observation(body, *, version=25):
    """Selected exact AudioLab output facts, never a perceptual or fleet claim."""
    if body.get("capability_id") == "omni.generate":
        if (type(body.get("schema_version")) is not int or body["schema_version"] != 1
                or body.get("state") != "completed" or body.get("action") != "generate"
                or not isinstance(body.get("result"), dict)):
            return None
        result = body["result"]
        if any(body.get(key) != result.get(key) for key in
               ("operation_id", "engine_id", "job_id", "worker_id", "mode")):
            return None
        body = result
    if (type(body.get("schema_version")) is not int or body["schema_version"] != 1
            or body.get("engine_id") != "audio_lab"
            or not isinstance(body.get("mode"), str)
            or body.get("mode") not in {"generate", "audio_to_audio", "inpaint", "unconditional"}
            or body.get("private_fields_redacted") is not True
            or type(body.get("weighted_runtime_qualified")) is not bool):
        return None
    for key in ("operation_id", "job_id", "worker_id"):
        value = body.get(key)
        if (not isinstance(value, str) or not 1 <= len(value) <= 160 or not value.isascii()
                or not value[0].isalnum() or not all(c.isalnum() or c in "-_.:/" for c in value)):
            return None
    output, artifacts = body.get("output"), body.get("artifacts")
    if not isinstance(output, dict) or not isinstance(artifacts, list) or not 1 <= len(artifacts) <= 16:
        return None
    matches = [a for a in artifacts if isinstance(a, dict) and a.get("artifact_id") == output.get("audio_artifact_id")]
    if len(matches) != 1:
        return None
    artifact = matches[0]
    sha, metadata, provenance = (artifact.get(key) for key in ("sha256", "metadata", "provenance"))
    current_reference = False
    if version >= 29 and ("artifact_technical_facts" in body or "input_artifact_references" in body):
        facts, references = body.get("artifact_technical_facts"), body.get("artifact_references")
        if (not isinstance(facts, dict) or len(facts) > 16
                or not isinstance(references, list) or not 1 <= len(references) <= 16):
            return None
        matching = [r for r in references if isinstance(r, dict)
                    and r.get("artifact_id") == artifact.get("artifact_id")]
        if len(matching) != 1:
            return None
        reference = matching[0]
        if (reference.get("owner_kind") != "operation" or reference.get("owner_id") != body["operation_id"]
                or reference.get("purpose") != "omni-generated_audio"
                or reference.get("reference_id") not in
                tuple(f'omni:{body["operation_id"]}:output:{i}' for i in range(1, 17))):
            return None
        # First-manifest provenance belongs to its original publication. The
        # validated current result supplies this operation's ownership and facts.
        metadata = facts.get(artifact.get("artifact_id")) if isinstance(artifact.get("artifact_id"), str) else None
        current_reference = True
    if not isinstance(metadata, dict) or not isinstance(provenance, dict):
        return None
    if (not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha)
            or artifact.get("artifact_id") != "sha256:" + sha
            or type(artifact.get("schema_version")) is not int or artifact["schema_version"] != 1
            or (not current_reference and (
                artifact.get("producer") != "agent-rocko.omni.audio_lab"
                or artifact.get("operation_id") != body["operation_id"]
                or artifact.get("job_id") != "omni:" + body["job_id"]
                or any(provenance.get(key) != body[key] for key in ("engine_id", "worker_id", "mode"))))
            or artifact.get("media_type") not in (("audio/wav", "audio/x-wav") if current_reference else ("audio/wav",))
            or type(artifact.get("size_bytes")) is not int or not 1 <= artifact["size_bytes"] <= 2**63 - 1
            or metadata.get("artifact_kind") != "generated_audio"
            or metadata.get("technical_validation") != "wave_header_parsed"):
        return None
    duration, rate, channels = (metadata.get(key) for key in ("duration_seconds", "sample_rate_hz", "channels"))
    if (type(duration) not in (int, float) or not 0 < duration <= 14400
            or type(rate) is not int or not 1 <= rate <= 384000
            or type(channels) is not int or not 1 <= channels <= 32
            or type(output.get("duration_s")) not in (int, float) or output["duration_s"] != duration
            or type(output.get("sample_rate")) is not int or output["sample_rate"] != rate):
        return None
    return {
        "operation_id": body["operation_id"], "job_id": body["job_id"], "state": "completed",
        "engine_id": "audio_lab", "worker_id": body["worker_id"], "mode": body["mode"],
        "artifact": {key: artifact[key] for key in ("artifact_id", "sha256", "size_bytes", "media_type")},
        "audio": {"duration_seconds": duration, "sample_rate_hz": rate, "channels": channels},
        "technical_validation": "wave_header_parsed",
        "weighted_runtime_qualified": body["weighted_runtime_qualified"],
    }


def _with_completion_observations(projected, rows, base_count, budget, *, version=16):
    """Retain exact workspace completion fields before optional large bodies.

    Commands and full logs stay in the archive. These copied fields are evidence
    of a past attempt, never current state, new authority or reviewer approval.
    """
    allowed = {
        "application_workspaces_write_file": "workspaces.manage",
        "application_workspaces_run_tests": "workspaces.manage",
        "application_workspaces_test_result": "workspaces.read",
    }
    if version >= 17:
        allowed.update({name: "workspaces.manage" for name in (
            "application_workspaces_create_file", "application_workspaces_replace_text",
            "application_workspaces_append_text")})
    allowed["application_workspaces_delete_file"] = "workspaces.manage"
    if version >= 22:
        allowed.update({"application_vme_render": "vme.render",
                        "application_vme_render_observe": "vme.render"})
    if version >= 24:
        allowed.update({"application_vme_audio": "vme.audio",
                        "application_vme_audio_observe": "vme.audio"})
    if version >= 25:
        allowed.update({"application_omni_generate": "omni.generate"})
    fields = ("experiment_id", "path", "sha256", "deleted", "source_modified",
              "run_id", "state", "outcome", "reason", "returncode", "record_sha256",
              "source_sha256", "log_sha256", "log_bytes", "coverage")
    observations = {}
    for index in eligible_indexes(rows, base_count):
        row = rows[index]
        payload = json.loads(row["content"])
        wrapper = payload.get("result")
        if payload.get("status") != "succeeded" or not isinstance(wrapper, dict):
            continue
        body = wrapper.get("result")
        if wrapper.get("ok") is not True or wrapper.get("status") != 200 or not isinstance(body, dict):
            continue
        if version >= 22 and wrapper.get("capability_id") == "vme.render":
            observed = _render_completion_observation(body)
            if observed is None:
                continue
        elif version >= 24 and wrapper.get("capability_id") == "vme.audio":
            observed = _audio_completion_observation(body)
            if observed is None:
                continue
        elif version >= 25 and wrapper.get("capability_id") == "omni.generate":
            observed = _omni_audio_completion_observation(body, version=version)
            if observed is None:
                continue
        else:
            observed = {key: body[key] for key in fields if key in body}
        tail = body.get("log_tail")
        if ((version < 23 or wrapper.get("capability_id") != "vme.render")
                and (version < 24 or wrapper.get("capability_id") != "vme.audio")
                and (version < 25 or wrapper.get("capability_id") != "omni.generate")
                and isinstance(tail, str) and len(tail.encode("utf-8")) <= 1024):
            observed["log_tail"] = tail  # Whole short log, never a cut-off replacement.
        if len(encoded(observed)) <= 2048:
            observations[row["tool_call_id"]] = (wrapper.get("capability_id"), observed)
    result = list(projected)
    size = len(encoded(result))
    retained = set()
    for index in range(len(result) - 1, base_count - 1, -1):
        row = result[index]
        if row["role"] != "assistant" or row.get("tool_calls"):
            continue
        payload = json.loads(row["content"])
        receipts = payload.get("archived_tool_exchange", [])
        for number in range(len(receipts) - 1, -1, -1):
            receipt = receipts[number]
            value = observations.get(receipt.get("tool_call_id"))
            if value is None or allowed.get(receipt.get("tool_name")) != value[0]:
                continue
            observed = value[1]
            if ((version >= 22 and value[0] == "vme.render")
                    or (version >= 24 and value[0] == "vme.audio")
                    or (version >= 25 and value[0] == "omni.generate")):
                identity = (value[0], observed["operation_id"])
                if identity in retained:
                    continue
                retained.add(identity)  # Older status never replaces a newer observation.
            # A later exact result for the same run already supplies these facts.
            identity = (observed.get("experiment_id"), observed.get("run_id"), observed.get("record_sha256"))
            if observed.get("run_id") and identity in retained:
                continue
            updated = list(receipts)
            updated[number] = {**receipt, "observed_completion": observed}
            candidate = {**row, "content": encoded({**payload, "archived_tool_exchange": updated}).decode("utf-8")}
            delta = len(encoded(candidate)) - len(encoded(row))
            if size + delta <= budget:
                result[index] = row = candidate
                receipts = updated
                size += delta
                if observed.get("run_id"):
                    retained.add(identity)
    return result


def _with_original_exchanges(projected, rows, base_count, budget):
    """Keep fitting completed exchanges in their real message roles.

    Restore whole original call/result groups, newest first. This is prompt
    history only, never a request to execute those calls again. The existing
    archive remains exact for groups that cannot fit. No synthesized content,
    partial pair, schema promotion, semantic summary or authority is added.
    """
    groups = {}
    start = base_count
    while start < len(rows):
        assistant = rows[start]
        end = start + 1 + len(assistant["tool_calls"])
        if not any(result_head_present(row["content"]) for row in rows[start + 1:end]):
            key = tuple(row["tool_call_id"] for row in rows[start + 1:end])
            groups[key] = rows[start:end]
        start = end
    result = list(projected)
    for index in range(len(result) - 1, base_count - 1, -1):
        row = result[index]
        if row["role"] != "assistant" or row.get("tool_calls"):
            continue
        receipts = json.loads(row["content"]).get("archived_tool_exchange", [])
        key = tuple(receipt["tool_call_id"] for receipt in receipts)
        group = groups.get(key)
        if not group:
            continue
        candidate = result[:index] + group + result[index + 1:]
        if len(encoded(candidate)) <= budget:
            result = candidate
    return result


def _with_exact_tool_results(projected, rows, base_count, budget):
    """Use spare capacity for whole prior results, without reviving old calls.

    The immutable task and the complete latest/reader answers already own their
    space. Older result bodies are optional exact evidence, newest first. Their
    archive references and receipts remain available even when a body fits.
    """
    results = {rows[index]["tool_call_id"]: json.loads(rows[index]["content"])["result"]
               for index in eligible_indexes(rows, base_count)}
    size = len(encoded(projected))
    result = list(projected)
    for index in range(len(result) - 1, base_count - 1, -1):
        row = result[index]
        if row["role"] != "assistant" or row.get("tool_calls"):
            continue
        payload = json.loads(row["content"])
        receipts = payload.get("archived_tool_exchange", [])
        for number in range(len(receipts) - 1, -1, -1):
            receipt = receipts[number]
            body = results.get(receipt.get("tool_call_id"))
            if body is None or "observed_edit_source" in receipt:
                continue
            updated = list(receipts)
            updated[number] = {k: v for k, v in receipt.items() if k != "observed_completion"}
            updated[number]["exact_tool_result"] = body
            candidate = {**row, "content": encoded({**payload, "archived_tool_exchange": updated}).decode("utf-8")}
            delta = len(encoded(candidate)) - len(encoded(row))
            if size + delta <= budget:
                result[index] = row = candidate
                receipts = updated
                size += delta
    return result


def _with_affected_source_observation(projected, rows, base_count, budget):
    """Prefer one exact historical edited-source body over optional old history."""
    from .context_workspace_edit_source import affected_workspace_source
    selected = affected_workspace_source(rows, base_count)
    if selected is None:
        return projected
    call_id, observation = selected
    for index, row in enumerate(projected):
        if row['role'] != 'assistant' or row.get('tool_calls'):
            continue
        payload = json.loads(row['content'])
        receipts = payload.get('archived_tool_exchange', [])
        for number, receipt in enumerate(receipts):
            if receipt.get('tool_call_id') != call_id or 'exact_tool_result' in receipt:
                continue
            updated = list(receipts)
            updated[number] = {**receipt, 'observed_edit_source': observation}
            candidate = list(projected)
            candidate[index] = {**row, 'content': encoded({**payload, 'archived_tool_exchange': updated}).decode('utf8')}
            return candidate if len(encoded(candidate)) <= budget else projected
    return projected


def affected_source_projection_rows(messages, base_count, *, version, complete_groups=2):
    """Size exact edited-source evidence beside recent receipts; no artifacts."""
    if version < 35:
        raise ValueError('unsupported affected-source window')
    rows = [message.as_dict() for message in messages]
    projected = fresh_projection_rows(messages, base_count, version=version, complete_groups=complete_groups)
    candidate = _with_affected_source_observation(projected, rows, base_count, MAX_HARNESS_ARTIFACT_BYTES)
    return candidate if candidate != projected else None


def _with_read_observations(projected, rows, base_count, budget, *, version=10):
    """Retain small factual read ranges only in capacity left after fresh answers.

    These are copied observations of completed reads, not current file contents
    or semantic summaries. Full text and exact arguments remain in the archive.
    Reconstructing this same bounded projection verifies every observation.
    """
    observations = {}
    contents = {}
    workspace_reads = set()
    for index in eligible_indexes(rows, base_count):
        row = rows[index]
        payload = json.loads(row['content'])
        value = payload.get('result')
        if payload.get('status') != 'succeeded' or not isinstance(value, dict):
            continue
        if version >= 32:
            workspace = workspace_file_observation(value)
            if workspace is not None:
                _text, observation = workspace
                if len(encoded(observation)) <= MAX_READ_OBSERVATION_BYTES:
                    observations[row['tool_call_id']] = observation
                    workspace_reads.add(row['tool_call_id'])
                continue
        fields = ('path', 'start_line', 'end_line', 'line_count', 'eof', 'content_sha256')
        if not all(key in value for key in fields):
            continue
        observation = {key: value[key] for key in fields}
        if (not isinstance(observation['path'], str)
                or not observation['path']
                or any(type(observation[key]) is not int for key in ('start_line', 'end_line', 'line_count'))
                or observation['start_line'] < 1 or not 0 <= observation['line_count'] <= 256
                or observation['end_line'] != observation['start_line'] + observation['line_count'] - 1
                or type(observation['eof']) is not bool
                or not isinstance(observation['content_sha256'], str)
                or len(observation['content_sha256']) != 64
                or any(char not in '0123456789abcdef' for char in observation['content_sha256'])
                or len(encoded(observation)) > MAX_READ_OBSERVATION_BYTES):
            continue
        observations[row['tool_call_id']] = observation
        content = value.get('content')
        if (version >= 12 and isinstance(content, str)
                and hashlib.sha256(content.encode('utf-8')).hexdigest() == observation['content_sha256']):
            contents[row['tool_call_id']] = content
    size = len(encoded(projected))
    result = list(projected)
    # Most recent observations get available space first. Never displace the
    # immutable base, a fresh answer, or an exact archive-reader response.
    retained_reads = set()
    for index in range(len(result) - 1, base_count - 1, -1):
        row = result[index]
        if row['role'] != 'assistant' or row.get('tool_calls'):
            continue
        payload = json.loads(row['content'])
        receipts = payload.get('archived_tool_exchange', [])
        for number in range(len(receipts) - 1, -1, -1):
            receipt = receipts[number]
            if version >= 15 and "exact_tool_result" in receipt:
                continue  # Full result already includes its exact source text and metadata.
            observation = observations.get(receipt.get('tool_call_id'))
            workspace = receipt.get('tool_call_id') in workspace_reads
            expected_tool = 'application_workspaces_file' if workspace else 'repository_read_range'
            if receipt.get('tool_name') != expected_tool or observation is None:
                continue
            identity = tuple(observation.get(key) for key in ('path', 'start_line', 'end_line', 'content_sha256'))
            choices = [observation]
            if receipt['tool_call_id'] in contents and identity not in retained_reads:
                # Keep exact source text in the archived receipt when it fits.
                # This does not revive old tool calls or require their schemas.
                choices.insert(0, {**observation, 'content': contents[receipt['tool_call_id']]})
            for choice in choices:
                updated = list(receipts)
                updated[number] = {**receipt, 'observed_read': choice}
                candidate = {**row, 'content': encoded({**payload, 'archived_tool_exchange': updated}).decode('utf-8')}
                delta = len(encoded(candidate)) - len(encoded(row))
                if size + delta <= budget:
                    result[index] = row = candidate
                    receipts = updated
                    size += delta
                    if 'content' in choice:
                        retained_reads.add(identity)
                    break
    return result


def _with_public_page_observations(projected, rows, base_count, budget):
    """Optional exact page identities; never fresh content or a fetch cache."""
    fields = ('url', 'start_char', 'next_start_char', 'extracted_chars',
              'text_sha256', 'source_text_sha256', 'truncated', 'html_truncated')
    observations = {}
    for index in eligible_indexes(rows, base_count):
        row = rows[index]
        payload = json.loads(row['content'])
        wrapper = payload.get('result')
        if (not isinstance(wrapper, dict) or wrapper.get('schema_version') != '1.0.0'
                or wrapper.get('tool_id') != 'web.read_page'
                or wrapper.get('host_injected_backend') is not True
                or wrapper.get('provider_defined_backend') is not False):
            continue
        value = wrapper.get('result')
        if (payload.get('status') != 'succeeded' or not isinstance(value, dict)
                or not all(key in value for key in fields)):
            continue
        text = value.get('text')
        start, end, total = value['start_char'], value['next_start_char'], value['extracted_chars']
        if (not isinstance(text, str) or not text or len(text.encode('utf-8')) > 8000
                or not isinstance(value['url'], str) or not value['url']
                or len(value['url'].encode('utf-8')) > 2048
                or type(start) is not int or type(total) is not int or not 0 <= start < total
                or start + len(text) > total
                or (end is not None and type(end) is not int)
                or end != (start + len(text) if start + len(text) < total else None)
                or type(value['truncated']) is not bool or type(value['html_truncated']) is not bool
                or value['truncated'] != bool(start or end is not None or value['html_truncated'])
                or any(not isinstance(value[key], str) or len(value[key]) != 64
                       or any(c not in '0123456789abcdef' for c in value[key])
                       for key in ('text_sha256', 'source_text_sha256'))
                or hashlib.sha256(text.encode('utf-8')).hexdigest() != value['text_sha256']):
            continue
        observation = {key: value[key] for key in fields}
        if len(encoded(observation)) <= 3072:
            observations[row['tool_call_id']] = observation
    result = list(projected)
    size = len(encoded(result))
    for index in range(len(result) - 1, base_count - 1, -1):
        row = result[index]
        if row['role'] != 'assistant' or row.get('tool_calls'):
            continue
        payload = json.loads(row['content'])
        receipts = payload.get('archived_tool_exchange', [])
        for number in range(len(receipts) - 1, -1, -1):
            receipt = receipts[number]
            observed = observations.get(receipt.get('tool_call_id'))
            if (receipt.get('tool_name') != 'web_read_page' or observed is None
                    or 'exact_tool_result' in receipt):
                continue
            updated = list(receipts)
            updated[number] = {**receipt, 'observed_public_page': observed}
            candidate = {**row, 'content': encoded({**payload, 'archived_tool_exchange': updated}).decode('utf-8')}
            delta = len(encoded(candidate)) - len(encoded(row))
            if size + delta <= budget:
                result[index] = row = candidate
                receipts = updated
                size += delta
    return result


def create_projection(store, messages, base_count, budget, *, version=1, restore_original_exchanges=True,
                      reader_ends=None):
    content_type = media_type(version)
    if type(restore_original_exchanges) is not bool or (version < 21 and not restore_original_exchanges):
        raise ValueError("unsupported context restoration choice")
    rows = [message.as_dict() for message in messages]
    candidates = eligible_indexes(rows, base_count)
    if version >= 2 and len(candidates) > result_number_limit(version):
        raise ValueError("context result count exceeds its bound")
    protected = protected_reader_indexes(rows, base_count) if version >= 3 else set()
    projected = list(rows)
    references = {}
    replaced = []
    compacted_reads = None
    target = budget * 3 // 4
    if version >= 5:
        replaced = _exchange_indexes(rows, base_count, version=version)
        projected, _ = _exchange_projection(rows, base_count, replaced, version, reader_ends=reader_ends)
        if version >= 46 and len(encoded(projected)) > budget:
            compacted_reads = _compact_archived_reads(projected, base_count)
            if compacted_reads is not None:
                projected = compacted_reads
        if version >= 9 and (not protected or version >= 28):
            # Protected readers remain exact and outside replaced. V28 also
            # restores fitting non-reader siblings before older optional fillers.
            _restore_latest_results(projected, rows, replaced, base_count, budget)
    for result_number, index in enumerate(candidates if version < 5 else (), 1):
        if len(encoded(projected)) <= target:
            break
        if index in protected:
            continue
        row = rows[index]
        payload = json.loads(row["content"])
        if "result_overflow" in payload:
            candidate = _without_result_head(row, payload)
        else:
            reference = store.put_bytes(encoded(row), media_type=content_type).as_dict()
            candidate = reference_row(row, reference, version=version, result_number=result_number, payload=payload)
        if len(encoded(candidate)) < len(encoded(row)):
            if "result_overflow" not in payload:
                references[index] = reference
            projected[index] = candidate
            replaced.append(index)
    shortened = None
    if version >= 46 and protected and len(encoded(projected)) > budget:
        shortened = _shortened_reader_pages(projected, rows, base_count, budget)
        if shortened is not None:
            projected = shortened
    if len(encoded(projected)) > budget:
        if protected:
            raise ContextRolloverCapacityError(
                "latest exact reader response and required instructions, calls and receipts exceed context capacity")
        raise ContextRolloverCapacityError("required instructions, exact tool calls and receipts exceed context capacity")
    if not replaced and shortened is None:
        return None
    if version >= 16:
        projected = _with_completion_observations(projected, rows, base_count, budget, version=version)
    if version >= 35:
        projected = _with_affected_source_observation(projected, rows, base_count, budget)
    if version >= 19 and (version < 21 or restore_original_exchanges):
        projected = _with_original_exchanges(projected, rows, base_count, budget)
    if version >= 15:
        projected = _with_exact_tool_results(projected, rows, base_count, budget)
    if version >= 10:
        projected = _with_read_observations(projected, rows, base_count, budget, version=version)
    if version >= 30:
        projected = _with_public_page_observations(projected, rows, base_count, budget)
    if version >= 5:
        for reference, row in _exchange_projection(rows, base_count, replaced, version)[1].values():
            _store_archive_row(store, row, reference, version=version)
    sources = [references.get(index) or store.put_bytes(encoded(row), media_type=content_type).as_dict()
               for index, row in enumerate(rows)]
    manifest = {"base_message_count": base_count, "sources": sources,
                "replaced_indexes": replaced}
    if version >= 46 and reader_ends:
        manifest["reader_ends"] = reader_ends
    if compacted_reads is not None:
        manifest["compacted_archived_reads"] = True
    version_fields = {} if version == 1 else {"context_version": version}
    if version >= 21:
        version_fields["restore_original_exchanges"] = restore_original_exchanges
    manifest.update(version_fields)
    return {
        **version_fields,
        "source_manifest": store.put_bytes(encoded(manifest), media_type=content_type).as_dict(),
        "projection_artifact": store.put_bytes(encoded(projected), media_type=content_type).as_dict(),
        "source_sha256": digest(rows),
        "projection_sha256": digest(projected),
        "message_budget_bytes": budget,
    }


def validate_projection(store, payload, *, messages=None, base_count=None, version=None, reader_ends=None):
    observed_version = projection_version(payload)
    if version is not None and (type(version) is not int or version != observed_version):
        raise ValueError("context projection version differs from run policy")
    version = observed_version
    manifest = json.loads(read_artifact(store, payload["source_manifest"], version=version))
    fields = {"base_message_count", "sources", "replaced_indexes"}
    if version >= 2:
        fields.add("context_version")
    if version >= 21:
        fields.add("restore_original_exchanges")
        restoration = manifest.get("restore_original_exchanges")
        if type(restoration) is not bool or type(payload.get("restore_original_exchanges")) is not bool or payload["restore_original_exchanges"] != restoration:
            raise ValueError("context restoration choice differs from exact manifest")
    shown_reader_ends = None
    if version >= 46 and "reader_ends" in manifest:
        fields.add("reader_ends")
        shown_reader_ends = manifest["reader_ends"]
        if (not isinstance(shown_reader_ends, dict)
                or any(type(end) is not int or end < 0 for end in shown_reader_ends.values())
                or (reader_ends is not None and shown_reader_ends != reader_ends)):
            raise ValueError("context reader ranges differ from observed requests")
    compacted_reads = version >= 46 and "compacted_archived_reads" in manifest
    if compacted_reads:
        fields.add("compacted_archived_reads")
        if manifest["compacted_archived_reads"] is not True:
            raise ValueError("context archived read compaction is invalid")
    if set(manifest) != fields or projection_version(manifest) != version:
        raise ValueError("context manifest has incorrect fields")
    sources = manifest["sources"]
    if not isinstance(sources, list) or not 1 <= len(sources) <= MAX_MODEL_MESSAGES:
        raise ValueError("context manifest source count is invalid")
    rows = [json.loads(read_artifact(store, reference, version=version)) for reference in sources]
    if digest(rows) != payload["source_sha256"]:
        raise ValueError("context source hash differs")
    if messages is not None and rows != [message.as_dict() for message in messages]:
        raise ValueError("context source differs from reconstructed exact transcript")
    count = manifest["base_message_count"]
    if base_count is not None and count != base_count:
        raise ValueError("context base message count differs")
    eligible = eligible_indexes(rows, count)
    if version >= 2 and len(eligible) > result_number_limit(version):
        raise ValueError("context result count exceeds its bound")
    result_numbers = {index: number for number, index in enumerate(eligible, 1)}
    indexes = manifest["replaced_indexes"]
    budget = payload["message_budget_bytes"]
    if type(budget) is not int or budget < 1:
        raise ValueError("context projection message budget is invalid")
    # V46 may save a projection that only shortens the latest exact reader pages.
    if (not isinstance(indexes, list) or (not indexes and version < 46)
            or any(type(index) is not int or index not in eligible for index in indexes)
            or indexes != sorted(set(indexes))):
        raise ValueError("context replacement indexes are invalid")
    if version >= 3 and set(indexes).intersection(protected_reader_indexes(rows, count)):
        raise ValueError("context projection hides the latest exact reader response")
    if version >= 5:
        projected, archived = _exchange_projection(rows, count, indexes, version, reader_ends=shown_reader_ends)
        if compacted_reads:
            projected = _compact_archived_reads(projected, count)
            if projected is None:
                raise ValueError("context archived read compaction is invalid")
        for reference, row in archived.values():
            if read_artifact(store, reference, version=version) != encoded(row):
                raise ValueError("context exchange archive differs from exact sources")
    else:
        projected = list(rows)
        archived = {}
        for index in indexes:
            row = rows[index]
            reference = sources[index]
            body = json.loads(row["content"])
            if "result_overflow" in body:
                projected[index] = _without_result_head(row, body)
            else:
                number = result_numbers[index]
                projected[index] = reference_row(row, reference, version=version, result_number=number, payload=body)
                archived[reference["artifact_id"] if version == 1 else number] = (reference, row)
    shortened = None
    if version >= 46 and len(encoded(projected)) > budget:
        shortened = _shortened_reader_pages(projected, rows, count, budget)
        if shortened is not None:
            projected = shortened
    if not indexes and shortened is None:
        raise ValueError("context replacement indexes are invalid")
    if version >= 16:
        projected = _with_completion_observations(projected, rows, count, budget, version=version)
    if version >= 35:
        projected = _with_affected_source_observation(projected, rows, count, budget)
    if version >= 19 and (version < 21 or restoration):
        projected = _with_original_exchanges(projected, rows, count, budget)
    if version >= 15:
        projected = _with_exact_tool_results(projected, rows, count, budget)
    if version >= 10:
        projected = _with_read_observations(projected, rows, count, budget, version=version)
    if version >= 30:
        projected = _with_public_page_observations(projected, rows, count, budget)
    stored = json.loads(read_artifact(store, payload["projection_artifact"], version=version))
    if (type(budget) is not int or budget < 1 or stored != projected
            or digest(projected) != payload["projection_sha256"]
            or len(encoded(projected)) > budget):
        raise ValueError("context projection differs from exact allowed replacements")
    if messages is None:
        return archived
    if version >= 5:
        # Import here to keep provider/context module initialization independent.
        from .model_provider import ModelMessage
        from .model_tool_contracts import ModelToolCall
        return [ModelMessage(**{**row, "tool_calls": tuple(
            ModelToolCall(call["id"], call["function"]["name"], json.loads(call["function"]["arguments"]))
            for call in row.get("tool_calls", ()))}) for row in projected]
    return [replace(message, content=projected[index]["content"])
            for index, message in enumerate(messages)]
