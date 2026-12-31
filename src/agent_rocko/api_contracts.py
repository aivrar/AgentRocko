"""Deterministic API contract package generated from application services."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from sysconfig import get_path
from types import MappingProxyType
from typing import Any

from .application_service_http import APPLICATION_SERVICE_QUERY_PARAMETER_TYPES
from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceDefinition,
    ApplicationServiceError,
    ApplicationServiceRegistry,
    declare_application_service_catalog,
    load_application_service_catalog,
)
from .bounded_json import read_bounded_json
from .canvas_contracts import (
    CANVAS_GET_READ_ACTIONS,
    MAX_CANVAS_DIRECTORY_PAGE,
    MAX_CANVAS_EVENT_PAGE,
    MAX_CANVAS_EXTERNAL_ID_CHARACTERS,
    MAX_CANVAS_INTEGER,
    MAX_CANVAS_LOCAL_ID_CHARACTERS,
)
from .orchestrator_read_actions import HISTORY_READ_ACTIONS, ORCHESTRATOR_READ_ACTIONS
from .product_artifacts import ARTIFACTS_READ_ACTIONS, MAX_ARTIFACT_CURATION_PAGE
from .product_state import MAX_PRODUCT_STATE_PAGE_SIZE
from .settings_contracts import (
    MAX_SETTINGS_EVENT_SEQUENCE,
    MAX_SETTINGS_PAGE_SIZE,
    MAX_SETTINGS_SCOPE_CHAIN,
    MAX_SETTINGS_SEARCH_CHARS,
    SETTING_AREAS,
    SETTINGS_READ_ACTIONS,
)


API_CONTRACT_SCHEMA_VERSION = 1
API_CONTRACT_PACKAGE_VERSION = "1.0.0"
API_EXAMPLES_MAX_BYTES = 2 * 1024 * 1024
API_DOCUMENT_MAX_BYTES = 8 * 1024 * 1024
API_SCHEMA_MAX_BYTES = 4 * 1024 * 1024
OPENAPI_FILENAME = "agent-rocko-openapi-v1.json"
MANIFEST_FILENAME = "agent-rocko-api-manifest-v1.json"
EXAMPLES_FILENAME = "api-examples-v1.json"
_EXAMPLE_FIELDS = frozenset(
    {
        "id",
        "category",
        "title",
        "capability_id",
        "method",
        "path",
        "query",
        "payload",
        "stream",
        "mapping_status",
        "notes",
    }
)
_REQUIRED_EXAMPLE_CATEGORIES = frozenset(
    {
        "authentication",
        "chat",
        "orchestrators",
        "inference",
        "operations",
        "events",
        "tts",
        "omni",
        "comfy",
        "vme",
        "artifacts",
        "artifact_ranges",
        "components",
        "resources",
        "observability",
        "cancellation",
        "shutdown",
    }
)
_SCHEMA_NAME = re.compile(r"^[a-z][a-z0-9-]{0,126}\.schema\.json$")
_PATH_PARAMETER = re.compile(r"\{([a-z][a-z0-9_]{0,63})\}")
_SOURCE_ROOT = Path(__file__).resolve().parents[2]
_CANVAS_LOCAL_ID_PATTERN = (
    rf"^[A-Za-z0-9][A-Za-z0-9._:/-]{{0,{MAX_CANVAS_LOCAL_ID_CHARACTERS - 1}}}$"
)
_CANVAS_EXTERNAL_ID_PATTERN = (
    rf"^[A-Za-z0-9][A-Za-z0-9._:/-]{{0,{MAX_CANVAS_EXTERNAL_ID_CHARACTERS - 1}}}$"
)

# Query fields are usually discovered from the bounded example catalog. Public
# pageable/read surfaces declare their complete typed query contract here so an
# omitted example never makes generated OpenAPI less strict than the runtime.
_OPENAPI_QUERY_PARAMETER_SCHEMAS: Mapping[tuple[str, str], Mapping[str, Any]] = (
    MappingProxyType(
        {
            ("implementation.read", "view"): MappingProxyType({
                "type": "string", "enum": ["full", "harness"], "default": "full",
                "description": "For self_model only: harness returns configured routing defaults, not the current caller or observed model identity. Full preserves the complete self-model.",
            }),
            ("history.read", "action"): MappingProxyType({
                "type": "string",
                "enum": list(HISTORY_READ_ACTIONS),
                "description": "Conversation actions preserve v1. Execution search indexes metadata only; optional query searches verified canonical content in bounded pages without persisting bodies. Every selected record verifies ownership. Refresh advances one bounded batch and does not establish complete coverage.",
            }),
            ("history.read", "record_id"): MappingProxyType({"type": "string", "pattern": "^[0-9a-f]{64}$"}),
            ("history.read", "offset"): MappingProxyType({"type": "integer", "minimum": 0, "maximum": 2147483647,
                "description": "UTF-8 byte offset for recall_execution; use the returned next_offset."}),
            ("history.read", "limit"): MappingProxyType({"type": "integer", "minimum": 1, "maximum": 16000,
                "description": "Action-specific bound: conversation search1-200; execution search1-32; execution recall4-16000 bytes."}),
            ("history.read", "capsule_id"): MappingProxyType({"type": "string", "maxLength": 192}),
            ("history.read", "operation_id"): MappingProxyType({"type": "string", "maxLength": 192,
                "description": "Exact operation filter for search_execution or refresh_execution. Targeted refresh spends the same aggregate I/O budget on that operation and does not scan unrelated streams."}),
            ("history.read", "workload_id"): MappingProxyType({"type": "string", "maxLength": 192}),
            ("history.read", "tool_id"): MappingProxyType({"type": "string", "maxLength": 192}),
            ("history.read", "selector"): MappingProxyType({"type": "string", "enum": ["arguments", "result", "receipt", "output"]}),
            ("history.read", "status"): MappingProxyType({"type": "string", "enum": ["prepared", "succeeded", "failed", "indeterminate", "recorded"]}),
            ("history.read", "cursor"): MappingProxyType({"type": "string", "maxLength": 4096,
                "description": "Opaque search cursor. Execution cursors expire when grants, filters, page size or index generation change."}),
            ("logs.read", "limit"): MappingProxyType(
                {"type": "integer", "minimum": 1, "maximum": 1000}
            ),
            ("logs.read", "maximum_bytes"): MappingProxyType(
                {"type": "integer", "minimum": 1024, "maximum": 12582912}
            ),
            ("logs.read", "allow_partial"): MappingProxyType(
                {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Optional malformed-JSON-only best-effort read. The strict "
                        "default rejects malformed records. When true, malformed JSON "
                        "and invalid UTF-8 records are skipped; the result includes "
                        "skipped_records and state (partial when any records were "
                        "skipped, otherwise available), including stream final results. "
                        "Structural, size, gzip, and I/O failures remain errors. "
                        "Supply exactly one true or false query value."
                    ),
                }
            ),
            ("logs.read", "event_type"): MappingProxyType(
                {"type": "string", "pattern": "^[a-z0-9][a-z0-9._-]{0,127}$"}
            ),
            ("logs.read", "include_archives"): MappingProxyType({
                "type": "boolean", "default": True,
                "description": "Search retained rotated files as well as the active file. False limits the read to the active file; older matches may be excluded.",
            }),
            # Source340a: the search.
            ("logs.read", "action"): MappingProxyType({
                "type": "string", "enum": ["capabilities", "records", "event_types", "failures"], "default": "records",
                "description": "capabilities lists supported actions, stores, levels and failure kinds; records returns rows; event_types lists the event types present (with counts, first and last time); failures counts the failures by kind, code, event type and component and returns the newest failure rows (limit, default 20). Every action applies every filter given.",
            }),
            # lf1: the failure filters and the span in minutes.
            ("logs.read", "failed"): MappingProxyType({"type": "boolean",
                "description": "true: only failures (any outcome word or level; old rows too); false: only rows that are not."}),
            ("logs.read", "failure_kind"): MappingProxyType({"type": "string", "enum": ["network", "provider", "clock", "process", "input", "permission", "resource", "internal", "cancelled", "unknown"]}),
            ("logs.read", "failure_code"): MappingProxyType({"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,191}$",
                "description": "A failure's exact reason code."}),
            ("logs.read", "last_minutes"): MappingProxyType({"type": "integer", "minimum": 1, "maximum": 527040,
                "description": "Rows from this many minutes ago until now; instead of since_ns."}),
            ("logs.read", "since_ns"): MappingProxyType({"type": "integer", "minimum": 0,
                "description": "Rows at or after this time (nanoseconds since 1970)."}),
            ("logs.read", "until_ns"): MappingProxyType({"type": "integer", "minimum": 0,
                "description": "Rows at or before this time (nanoseconds since 1970)."}),
            ("logs.read", "contains"): MappingProxyType({"type": "string", "minLength": 1, "maxLength": 256,
                "description": "Words in the row's message (its first 1024 characters) or in a failure's code and words, any case."}),
            ("logs.read", "level"): MappingProxyType({"type": "string",
                "enum": ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]}),
            ("logs.read", "component"): MappingProxyType({"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,191}$"}),
            ("logs.read", "outcome"): MappingProxyType({"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,191}$"}),
            ("logs.read", "event_type_prefix"): MappingProxyType({"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,191}$",
                "description": "Event types starting with this text, for example cli_job. or model_call."}),
            ("logs.read", "task_id"): MappingProxyType({"type": "string", "minLength": 1, "maxLength": 512,
                "description": "One ID of a task of any kind (workflow, operation, request, run, lease, invocation, job, approval, native call). Rows of every ID tied to it are found: the log's task links and the workflow's delivery root."}),
            ("logs.read", "stores"): MappingProxyType({"type": "array", "items": {"type": "string", "enum": ["main", "reads", "guardian"]},
                "minItems": 1, "maxItems": 3, "uniqueItems": True, "default": ["main"],
                "description": "Which of AR's logs to search: main (default), reads (the page's read requests) and guardian (the Windows guardian's own log: starts, exits, stalls, restarts, rollbacks, safe mode, source updates; searched only when named)."}),
            ("logs.read", "include"): MappingProxyType({"type": "array", "items": {"type": "string", "enum": ["event_store", "cli_jobs", "artifacts"]},
                "minItems": 1, "maxItems": 3, "uniqueItems": True,
                "description": "With task_id: other stores read for the task by its keys, typed fields only (never content)."}),
            ("observability.read", "include_archives"): MappingProxyType({
                "type": "boolean", "default": True,
                "description": "For action=logs, search retained rotated files too. False is the fast active-file view and may omit older matches.",
            }),
            ("observability.read", "correlation"): MappingProxyType({
                "type": "string", "maxLength": 4096,
                "description": "For action=logs, supply exactly one URL-encoded JSON string-to-string correlation object. Pairs match exactly; duplicate keys, arrays, nested values and non-string members are rejected.",
            }),
            ("logs.read", "correlation"): MappingProxyType(
                {
                    "type": "string",
                    "maxLength": 4096,
                    "description": (
                        "Supply exactly one URL-encoded JSON string-to-string filter. "
                        "The decoded query value must be nonempty and contain a JSON "
                        "object whose keys and values are nonempty strings; {} is allowed. "
                        "The decoded value is limited to 4096 UTF-8 bytes. Duplicate keys, "
                        "arrays, nested values, numbers, null, and nonfinite values are "
                        "rejected. Correlation key/value pairs match exactly. This is a "
                        "string query parameter, not a native query object; automatic "
                        "nested query decoding is not supported."
                    ),
                }
            ),
            ("canvases.read", "action"): MappingProxyType(
                {"type": "string", "enum": list(CANVAS_GET_READ_ACTIONS)}
            ),
            ("canvases.read", "canvas_id"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_CANVAS_LOCAL_ID_CHARACTERS,
                    "pattern": _CANVAS_LOCAL_ID_PATTERN,
                }
            ),
            ("canvases.read", "owner_capsule_id"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_CANVAS_EXTERNAL_ID_CHARACTERS,
                    "pattern": _CANVAS_EXTERNAL_ID_PATTERN,
                }
            ),
            ("canvases.read", "session_id"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_CANVAS_EXTERNAL_ID_CHARACTERS,
                    "pattern": _CANVAS_EXTERNAL_ID_PATTERN,
                }
            ),
            ("canvases.read", "after_canvas_id"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_CANVAS_LOCAL_ID_CHARACTERS,
                    "pattern": _CANVAS_LOCAL_ID_PATTERN,
                }
            ),
            ("canvases.read", "after_revision"): MappingProxyType(
                {"type": "integer", "minimum": 0, "maximum": MAX_CANVAS_INTEGER}
            ),
            ("canvases.read", "expected_generation"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 43,
                    "maxLength": 43,
                    "pattern": r"^[A-Za-z0-9_-]{43}$",
                }
            ),
            ("canvases.read", "include_deleted"): MappingProxyType({"type": "boolean"}),
            ("canvases.read", "limit"): MappingProxyType(
                {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": max(MAX_CANVAS_DIRECTORY_PAGE, MAX_CANVAS_EVENT_PAGE),
                }
            ),
            ("orchestrators.read", "action"): MappingProxyType(
                {
                    "type": "string",
                    # Source286: made from the one table of read actions (orchestrator_read_actions).
                    "enum": list(ORCHESTRATOR_READ_ACTIONS),
                }
            ),
            ("orchestrators.read", "start"): MappingProxyType({
                "type": "boolean", "default": False,
                "description": "For retention_preview: true starts a read-only storage cleanup preview in the background unless one is running. Without it the action returns the status and the last result. Nothing is moved or deleted. A run reads about 2 GB over several minutes and slows other disk work, so start one only when the user asks for it, never in the middle of a task.",
            }),
            ("orchestrators.read", "stops_only"): MappingProxyType({
                "type": "boolean", "default": False,
                "description": "For execution_grants: true returns only the running Full auto stop settings (never_asks, runs_without_asking) without scanning per-message grant history.",
            }),
            ("orchestrators.read", "view"): MappingProxyType({
                "type": "string", "enum": ["full", "directory", "identity", "compact"], "default": "full",
                "description": "For snapshot: full requires read_content for every capsule; directory returns authorized metadata and mailbox counts without message bodies. For capsule: full returns scoped details; compact returns bounded metadata and mailbox summaries under the 64 KiB cap; identity returns authorized capsule identity without mailbox or overview reads. For role_links: compact returns paged compact link summaries (default limit 32, max 64). Use paged inbox reads for full messages.",
            }),
            ("orchestrators.read", "mode"): MappingProxyType({
                "type": "string", "enum": ["newest", "active"], "default": "newest",
                "description": "For workflow_directory: newest pages durable plans by creation time; active pages current runtime ownership. An unavailable active directory does not mean no work exists. Both filter summaries by owner permission.",
            }),
            ("orchestrators.read", "request_id"): MappingProxyType(
                {"type": "string", "minLength": 1, "maxLength": 128,
                 "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"}
            ),
            ("orchestrators.read", "workflow_id"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$",
                }
            ),
            ("orchestrators.read", "experiment_id"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$",
                    "description": "For project_agents: the project's ID, to list its owner and the agents under it.",
                }
            ),
            ("orchestrators.read", "query"): MappingProxyType({"type": "string", "maxLength": 512}),
            ("orchestrators.read", "source"): MappingProxyType({"type": "string", "enum": ["builtin", "published", "reference", "candidate"]}),
            ("orchestrators.read", "status"): MappingProxyType({"type": "string", "enum": ["available", "disabled", "published", "reference_only", "candidate", "archived",
                "active", "waiting", "paused", "passivated", "completed", "failed", "cancelled"],
                "description": "For skill_catalog: a skill status. For capsule_directory: an agent capsule status."}),
            # Wave 17: capsule_directory filters.
            ("orchestrators.read", "capsule_kind"): MappingProxyType({"type": "string", "enum": ["master_orchestrator", "sub_orchestrator", "worker", "reviewer"]}),
            ("orchestrators.read", "parent_capsule_id"): MappingProxyType({"type": "string", "minLength": 1, "maxLength": 192}),
            ("orchestrators.read", "role_id"): MappingProxyType({"type": "string", "maxLength": 128}),
            ("orchestrators.read", "package_id"): MappingProxyType({"type": "string", "maxLength": 128}),
            ("orchestrators.read", "after_package_id"): MappingProxyType({"type": "string", "maxLength": 128}),
            ("orchestrators.read", "include_archived"): MappingProxyType({"type": "boolean"}),
            ("orchestrators.read", "capsule_id"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_CANVAS_EXTERNAL_ID_CHARACTERS,
                    "pattern": _CANVAS_EXTERNAL_ID_PATTERN,
                }
            ),
            ("orchestrators.read", "operation_ids"): MappingProxyType(
                {
                    "type": "array",
                    "maxItems": 64,
                    "uniqueItems": True,
                    "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_CANVAS_EXTERNAL_ID_CHARACTERS,
                        "pattern": _CANVAS_EXTERNAL_ID_PATTERN,
                    },
                }
            ),
            ("orchestrators.read", "before_sequence"): MappingProxyType(
                {"type": "integer", "minimum": 1, "maximum": 2**63 - 1}
            ),
            ("orchestrators.read", "after_sequence"): MappingProxyType(
                {"type": "integer", "minimum": 0, "maximum": 2**63 - 1}
            ),
            ("orchestrators.read", "limit"): MappingProxyType(
                {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 16000,
                    "description": "For output/assignment: characters, at most 16000. For operations: streams scanned, at most 64. For workflows/workflow_directory: candidate streams scanned, at most 32 (default 16); permission-filtered pages can be empty with a continuation. For transcript/inbox: entries, at most 100.",
                }
            ),
            ("orchestrators.read", "offset"): MappingProxyType(
                {"type": "integer", "minimum": 0, "maximum": 2**31 - 1}
            ),
            ("orchestrators.read", "cursor"): MappingProxyType(
                {"type": "string", "minLength": 1, "maxLength": 256,
                 "description": "Use the exact next_cursor returned by the selected action. workflow_directory cursors are bound to newest or active mode; reset when switching modes."}
            ),
            ("orchestrators.read", "workload_id"): MappingProxyType(
                {"type": "string", "minLength": 1, "maxLength": 256}
            ),
            ("resources.read", "action"): MappingProxyType(
                {
                    "type": "string",
                    "enum": ["capabilities", "events", "hardware", "host", "snapshot"],
                }
            ),
            ("resources.read", "after_sequence"): MappingProxyType(
                {"type": "integer", "minimum": 0, "maximum": 2**63 - 1}
            ),
            ("resources.read", "limit"): MappingProxyType(
                {"type": "integer", "minimum": 1, "maximum": 999}
            ),
            ("product.state", "operations_after"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$",
                }
            ),
            ("product.state", "artifacts_after"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 71,
                    "maxLength": 71,
                    "pattern": r"^sha256:[0-9a-f]{64}$",
                }
            ),
            ("product.state", "supplemental_provider"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "pattern": r"^[a-z][a-z0-9._-]{0,127}$",
                }
            ),
            ("product.state", "supplemental_after"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$",
                }
            ),
            ("product.state", "operations_limit"): MappingProxyType(
                {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PRODUCT_STATE_PAGE_SIZE,
                }
            ),
            ("product.state", "artifacts_limit"): MappingProxyType(
                {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PRODUCT_STATE_PAGE_SIZE,
                }
            ),
            ("product.state", "supplemental_limit"): MappingProxyType(
                {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PRODUCT_STATE_PAGE_SIZE,
                }
            ),
            ("product.state.supplemental", "provider_id"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "pattern": r"^[a-z][a-z0-9._-]{0,127}$",
                }
            ),
            ("product.state.supplemental", "after_item_id"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 256,
                    "pattern": r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$",
                }
            ),
            ("product.state.supplemental", "limit"): MappingProxyType(
                {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PRODUCT_STATE_PAGE_SIZE,
                }
            ),
            ("settings.read", "action"): MappingProxyType(
                {
                    "type": "string",
                    "enum": list(SETTINGS_READ_ACTIONS),
                    "description": "Optional action selector. Use action=capabilities without scopes to list supported settings.read actions; omit action and supply scopes for effective or events views.",
                }
            ),
            ("settings.read", "view"): MappingProxyType(
                {"type": "string", "enum": ["effective", "events"]}
            ),
            ("settings.read", "scopes"): MappingProxyType(
                {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_SETTINGS_SCOPE_CHAIN,
                    "uniqueItems": True,
                    "items": {
                        "type": "string",
                        "minLength": 3,
                        "maxLength": 264,
                        "pattern": (
                            r"^(?:app|user|project|capsule|engine_profile|session):"
                            r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$"
                        ),
                    },
                }
            ),
            ("settings.read", "area"): MappingProxyType(
                {"type": "string", "enum": list(SETTING_AREAS)}
            ),
            ("settings.read", "search"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_SETTINGS_SEARCH_CHARS,
                }
            ),
            ("settings.read", "after_key"): MappingProxyType(
                {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 128,
                    "pattern": r"^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+$",
                }
            ),
            ("settings.read", "after_sequence"): MappingProxyType(
                {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": MAX_SETTINGS_EVENT_SEQUENCE,
                }
            ),
            ("settings.read", "limit"): MappingProxyType(
                {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_SETTINGS_PAGE_SIZE,
                }
            ),
        }
    )
)
_OPENAPI_ROUTE_QUERY_PARAMETER_SCHEMAS: Mapping[
    tuple[str, str, str], Mapping[str, Any]
] = MappingProxyType(
    {
        **{("artifacts.read", "/api/v1/artifacts/curation", name): MappingProxyType({
            "type": "string", "maxLength": 512,
            "description": description,
        }) for name, description in {
            "source": "Literal producer substring; only imported durable artifacts are listed.",
            "subdir": "Exact Comfy source subfolder or descendants, where provenance retains it.",
            "prefix": "Case-sensitive original filename prefix, where retained; otherwise artifact ID.",
            "prompt_id": "Exact Comfy prompt identity in retained provenance.",
        }.items()},
        ("artifacts.read", "/api/v1/artifacts/curation", "since"): MappingProxyType({"type": "integer", "minimum": 0, "maximum": 9000000000, "description": "Inclusive artifact creation time, in Unix seconds."}),
        ("artifacts.read", "/api/v1/artifacts/curation", "sort"): MappingProxyType({"type": "string", "enum": ["newest", "oldest", "name", "size"], "default": "newest", "description": "Stable artifact-ID tie break. Name uses retained original filename in binary order; size is largest first."}),
        (
            "artifacts.read",
            "/api/v1/artifacts/curation",
            "action",
        ): MappingProxyType(
            {
                "type": "string",
                "enum": list(ARTIFACTS_READ_ACTIONS),
                "default": "curation_page",
            }
        ),
        (
            "artifacts.read", "/api/v1/artifacts/curation", "query",
        ): MappingProxyType({"type": "string", "maxLength": 512,
                             "description": "media_page only: trimmed/lowercased substring search in artifact ID, media type, retained display/original name, producer, operation or job. At most 512 UTF-8 bytes."}),
        (
            "artifacts.read", "/api/v1/artifacts/curation", "family",
        ): MappingProxyType({"type": "string", "enum": ["all", "image", "audio", "video", "text", "data", "other"]}),
        (
            "artifacts.read",
            "/api/v1/artifacts/curation",
            "after_artifact_id",
        ): MappingProxyType({"type": "string", "pattern": r"^sha256:[0-9a-f]{64}$"}),
        (
            "artifacts.read",
            "/api/v1/artifacts/curation",
            "after_collection",
        ): MappingProxyType({"type": "string", "minLength": 1, "maxLength": 128}),
        (
            "artifacts.read",
            "/api/v1/artifacts/curation",
            "tag",
        ): MappingProxyType({"type": "string", "minLength": 1, "maxLength": 128}),
        (
            "artifacts.read",
            "/api/v1/artifacts/curation",
            "collection",
        ): MappingProxyType({"type": "string", "minLength": 1, "maxLength": 128}),
        (
            "artifacts.read",
            "/api/v1/artifacts/curation",
            "limit",
        ): MappingProxyType(
            {"type": "integer", "minimum": 1, "maximum": MAX_ARTIFACT_CURATION_PAGE}
        ),
        (
            "artifacts.read",
            "/api/v1/artifacts/curation",
            "pinned",
        ): MappingProxyType({"type": "boolean"}),
        (
            "artifacts.read",
            "/api/v1/artifacts/curation",
            "expected_artifact_inventory_revision",
        ): MappingProxyType({"type": "integer", "minimum": 1, "maximum": 2**63 - 1}),
        (
            "artifacts.read",
            "/api/v1/artifacts/curation",
            "expected_curation_revision",
        ): MappingProxyType({"type": "integer", "minimum": 0, "maximum": 2**63 - 1}),
    }
)
_REQUIRED_QUERY_PARAMETERS = frozenset(
    {
        ("canvases.read", "action"),
        ("product.state.supplemental", "provider_id"),
    }
)


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _data_candidates(relative: Path) -> tuple[Path, ...]:
    installed_root = Path(get_path("data"))
    if relative.parts[:2] == ("config", "product"):
        installed = installed_root / "agent_rocko_config" / "product" / relative.name
    elif relative.parts[:2] == ("contracts", "product"):
        installed = installed_root / "agent_rocko_contracts" / "product" / relative.name
    else:
        raise ValueError("unsupported API contract data location")
    return (_SOURCE_ROOT / relative, installed)


def _require_data_file(relative: Path) -> Path:
    for candidate in _data_candidates(relative):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(relative.as_posix())


def product_contract_root() -> Path:
    for candidate in (
        _SOURCE_ROOT / "contracts" / "product",
        Path(get_path("data")) / "agent_rocko_contracts" / "product",
    ):
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError("Agent Rocko product contract root is unavailable")


def load_api_examples(path: str | Path | None = None) -> dict[str, Any]:
    selected = (
        _require_data_file(Path("config/product") / EXAMPLES_FILENAME)
        if path is None
        else Path(path)
    )
    value = read_bounded_json(selected, max_bytes=API_EXAMPLES_MAX_BYTES)
    return validate_api_examples(value)


def validate_api_examples(
    value: Any,
    *,
    definitions: Sequence[ApplicationServiceDefinition] | None = None,
) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {
        "schema_version",
        "api_version",
        "product_id",
        "examples",
    }:
        raise ValueError("API example catalog fields differ")
    if value["schema_version"] != API_CONTRACT_SCHEMA_VERSION:
        raise ValueError("API example schema version is unsupported")
    if value["api_version"] != "v1" or value["product_id"] != "agent-rocko":
        raise ValueError("API example product identity differs")
    examples = value["examples"]
    if not isinstance(examples, list) or not 1 <= len(examples) <= 512:
        raise ValueError("API examples must be a bounded non-empty array")
    selected_definitions = tuple(definitions or load_application_service_catalog())
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, selected_definitions)
    registry.freeze()
    identities: set[str] = set()
    categories: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for raw in examples:
        if not isinstance(raw, dict) or set(raw) != _EXAMPLE_FIELDS:
            raise ValueError("API example fields differ")
        example_id = raw["id"]
        category = raw["category"]
        if (
            not isinstance(example_id, str)
            or not example_id
            or example_id in identities
            or not isinstance(category, str)
            or not category
        ):
            raise ValueError("API example identity/category is invalid")
        method = raw["method"]
        path = raw["path"]
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("API example method is invalid")
        if not isinstance(path, str) or len(path.encode("utf-8")) > 1024:
            raise ValueError("API example path is invalid")
        match = registry.resolve_route(method, path)
        if match is None or match.capability_id != raw["capability_id"]:
            raise ValueError(f"API example route differs: {example_id}")
        definition = registry.definition(match.capability_id)
        if definition is None:
            raise ValueError("API example capability is undeclared")
        query = raw["query"]
        payload = raw["payload"]
        if (
            not isinstance(query, dict)
            or len(query) > 64
            or any(
                not isinstance(key, str)
                or not key
                or not isinstance(item, str)
                or len(item.encode("utf-8")) > 4096
                for key, item in query.items()
            )
            or not isinstance(payload, dict)
            or len(payload) > 128
            or (method == "GET" and payload)
        ):
            raise ValueError(f"API example payload/query is invalid: {example_id}")
        if not isinstance(raw["stream"], bool) or (
            raw["stream"] and "streaming" not in definition.operation_modes
        ):
            raise ValueError(f"API example stream mode is invalid: {example_id}")
        if raw["mapping_status"] not in {"native", "requires_qualified_binding"}:
            raise ValueError("API example mapping status is invalid")
        for field, maximum in (("title", 256), ("notes", 1024)):
            text = raw[field]
            if (
                not isinstance(text, str)
                or not text
                or len(text.encode("utf-8")) > maximum
            ):
                raise ValueError(f"API example {field} is invalid")
        identities.add(example_id)
        categories.add(category)
        normalized.append(dict(raw))
    missing = sorted(_REQUIRED_EXAMPLE_CATEGORIES - categories)
    if missing:
        raise ValueError(f"API example category is missing: {missing[0]}")
    return {
        "schema_version": API_CONTRACT_SCHEMA_VERSION,
        "api_version": "v1",
        "product_id": "agent-rocko",
        "examples": sorted(normalized, key=lambda item: item["id"]),
    }


def generate_openapi_document(
    definitions: Sequence[ApplicationServiceDefinition] | None = None,
    examples: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    selected = tuple(definitions or load_application_service_catalog())
    if not selected:
        raise ValueError("OpenAPI generation requires service definitions")
    example_catalog = validate_api_examples(
        load_api_examples() if examples is None else dict(examples),
        definitions=selected,
    )
    examples_by_route: dict[tuple[str, str], list[dict[str, Any]]] = {}
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, selected)
    registry.freeze()
    for item in example_catalog["examples"]:
        match = registry.resolve_route(item["method"], item["path"])
        if match is None:
            raise ValueError("validated example route disappeared")
        definition = registry.definition(match.capability_id)
        if definition is None:
            raise ValueError("validated example capability disappeared")
        template = next(
            route.path
            for route in definition.routes
            if route.method == item["method"]
            and registry.resolve_route(route.method, item["path"]) is not None
        )
        examples_by_route.setdefault((item["method"], template), []).append(item)

    paths: dict[str, Any] = {}
    for definition in sorted(selected, key=lambda item: item.capability_id):
        for route_index, route in enumerate(definition.routes):
            operation_examples = sorted(
                examples_by_route.get((route.method, route.path), []),
                key=lambda item: item["id"],
            )
            parameters: list[dict[str, Any]] = [
                {"$ref": "#/components/parameters/RequestId"},
                {"$ref": "#/components/parameters/Timestamp"},
                {"$ref": "#/components/parameters/Timeout"},
            ]
            for name in _PATH_PARAMETER.findall(route.path):
                parameters.append(
                    {
                        "name": name,
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string", "minLength": 1, "maxLength": 1024},
                    }
                )
            query_examples: dict[str, str] = {}
            for example in operation_examples:
                query_examples.update(example["query"])
            declared_query_names = {
                name
                for capability_id, name in _OPENAPI_QUERY_PARAMETER_SCHEMAS
                if capability_id == definition.capability_id
            }
            declared_query_names.update(
                name
                for capability_id, path, name in (
                    _OPENAPI_ROUTE_QUERY_PARAMETER_SCHEMAS
                )
                if capability_id == definition.capability_id and path == route.path
            )
            for name in sorted(set(query_examples) | declared_query_names):
                example_value = query_examples.get(name)
                parameter_type = APPLICATION_SERVICE_QUERY_PARAMETER_TYPES.get(
                    (definition.capability_id, name), "string"
                )
                declared_schema = _OPENAPI_ROUTE_QUERY_PARAMETER_SCHEMAS.get(
                    (definition.capability_id, route.path, name)
                ) or _OPENAPI_QUERY_PARAMETER_SCHEMAS.get(
                    (definition.capability_id, name)
                )
                schema: dict[str, Any] = (
                    {"type": "string", "maxLength": 4096}
                    if declared_schema is None
                    else dict(declared_schema)
                )
                projected_example: Any = None
                if example_value is not None and parameter_type == "integer":
                    if not example_value.isascii() or not example_value.isdecimal():
                        raise ValueError("integer query example is not decimal")
                    if declared_schema is None:
                        schema = {"type": "integer", "minimum": 0}
                    projected_example = int(example_value, 10)
                    minimum = schema.get("minimum")
                    maximum = schema.get("maximum")
                    if (isinstance(minimum, int) and projected_example < minimum) or (
                        isinstance(maximum, int) and projected_example > maximum
                    ):
                        raise ValueError("integer query example is outside its schema")
                elif example_value is not None and parameter_type == "boolean":
                    if example_value not in {"true", "false"}:
                        raise ValueError("boolean query example is invalid")
                    if declared_schema is None:
                        schema = {"type": "boolean"}
                    projected_example = example_value == "true"
                elif example_value is not None and parameter_type == "string_array":
                    if declared_schema is None:
                        schema = {
                            "type": "array",
                            "maxItems": 128,
                            "items": {"type": "string", "maxLength": 4096},
                        }
                    projected_example = [example_value]
                elif example_value is not None:
                    projected_example = example_value
                parameter = {
                    "name": name,
                    "in": "query",
                    "required": (
                        definition.capability_id,
                        name,
                    )
                    in _REQUIRED_QUERY_PARAMETERS,
                    "schema": schema,
                }
                if example_value is not None:
                    parameter["example"] = projected_example
                parameters.append(parameter)
            operation: dict[str, Any] = {
                "operationId": (
                    definition.capability_id.replace(".", "_").replace("-", "_")
                    + "_"
                    + route.method.lower()
                    + "_"
                    + str(route_index + 1)
                ),
                "summary": definition.summary,
                "tags": [definition.capability_id.split(".", 1)[0]],
                "security": [{"BearerAuth": []}],
                "parameters": parameters,
                "responses": {
                    "200": {
                        "description": "Normalized application-service result",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": (
                                        "#/components/schemas/"
                                        "ProductStateServiceEnvelope"
                                        if definition.capability_id == "product.state"
                                        else (
                                            "#/components/schemas/"
                                            "ProductStateSupplementalServiceEnvelope"
                                            if definition.capability_id
                                            == "product.state.supplemental"
                                            else "#/components/schemas/ServiceEnvelope"
                                        )
                                    )
                                }
                            }
                        },
                    },
                    "default": {
                        "description": "Safe normalized rejection",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/ServiceEnvelope"
                                }
                            }
                        },
                    },
                },
                "x-agent-rocko-capability": definition.as_dict(),
                "x-agent-rocko-examples": operation_examples,
            }
            if "streaming" in definition.operation_modes:
                operation["responses"]["200"]["content"]["text/event-stream"] = {
                    "schema": {"type": "string"},
                    "x-event-schema": {
                        "$ref": (
                            "#/components/schemas/ProductStateStreamEvent"
                            if definition.capability_id == "product.state"
                            else "#/components/schemas/StreamEvent"
                        )
                    },
                }
            if route.method != "GET":
                body_examples = {
                    item["id"]: {
                        "summary": item["title"],
                        "value": item["payload"],
                    }
                    for item in operation_examples
                }
                media: dict[str, Any] = {
                    "schema": {"$ref": "#/components/schemas/ServicePayload"}
                }
                if body_examples:
                    media["examples"] = body_examples
                operation["requestBody"] = {
                    "required": False,
                    "content": {"application/json": media},
                }
            paths.setdefault(route.path, {})[route.method.lower()] = operation

    document = {
        "openapi": "3.1.0",
        "jsonSchemaDialect": "https://json-schema.org/draft/2020-12/schema",
        "info": {
            "title": "Agent Rocko native application-service API",
            "version": API_CONTRACT_PACKAGE_VERSION,
            "description": (
                "Generated from the same application-service definitions used by "
                "direct callers and authenticated ingress. Capability discovery "
                "remains the live availability authority."
            ),
        },
        "servers": [{"url": "http://127.0.0.1:10190"}],
        "paths": paths,
        "components": {
            "securitySchemes": {"BearerAuth": {"type": "http", "scheme": "bearer"}},
            "parameters": {
                "RequestId": {
                    "name": "X-Agent-Rocko-Request-Id",
                    "in": "header",
                    "required": True,
                    "schema": {"type": "string", "minLength": 1, "maxLength": 256},
                },
                "Timestamp": {
                    "name": "X-Agent-Rocko-Timestamp-Ns",
                    "in": "header",
                    "required": True,
                    "schema": {"type": "integer", "minimum": 1},
                },
                "Timeout": {
                    "name": "X-Agent-Rocko-Timeout-Ms",
                    "in": "header",
                    "required": False,
                    "schema": {"type": "integer", "minimum": 1},
                },
            },
            "schemas": _openapi_schemas(),
        },
        "x-agent-rocko-source": {
            "application_service_schema_version": 1,
            "application_service_api_version": "v1",
            "definition_sha256": _sha256(
                _canonical_bytes([item.as_dict() for item in selected])
            ),
            "examples_sha256": _sha256(_canonical_bytes(example_catalog)),
        },
    }
    encoded = _canonical_bytes(document)
    if len(encoded) > API_DOCUMENT_MAX_BYTES:
        raise ValueError("generated OpenAPI document exceeds its bound")
    return document


def _openapi_schemas() -> dict[str, Any]:
    base = {
        "type": "object",
        "additionalProperties": False,
        "required": ["request_id", "capability_id", "ok", "status"],
        "properties": {
            "request_id": {"type": ["string", "null"], "maxLength": 256},
            "capability_id": {"type": "string", "maxLength": 128},
            "ok": {"type": "boolean"},
            "status": {"type": "integer", "minimum": 100, "maximum": 599},
            "result": {"type": "object"},
            "error": {"$ref": "#/components/schemas/SafeError"},
        },
    }
    product_state_envelope = {
        **base,
        "properties": {
            **base["properties"],
            "result": {"$ref": "product-state-snapshot.schema.json"},
        },
    }
    product_state_supplemental_envelope = {
        **base,
        "properties": {
            **base["properties"],
            "result": {"$ref": "product-state-supplemental-snapshot.schema.json"},
        },
    }
    return {
        "ServicePayload": {
            "type": "object",
            "maxProperties": 128,
            "description": (
                "Capability-native payload. Discover the capability and use its "
                "versioned schema/example; unknown fields fail instead of being dropped."
            ),
        },
        "SafeError": {
            "type": "object",
            "additionalProperties": False,
            "required": ["code", "message"],
            "properties": {
                "code": {"type": "string", "maxLength": 128},
                "message": {"type": "string", "maxLength": 1024},
            },
        },
        "ServiceEnvelope": base,
        "ProductStateServiceEnvelope": product_state_envelope,
        "ProductStateSupplementalServiceEnvelope": (
            product_state_supplemental_envelope
        ),
        "StreamEvent": {
            "type": "object",
            "additionalProperties": False,
            "required": ["sequence", "event_type", "data"],
            "properties": {
                "sequence": {"type": "integer", "minimum": 1},
                "event_type": {"type": "string", "maxLength": 128},
                "data": {"type": "object"},
            },
        },
        "ProductStateStreamEvent": {
            "type": "object",
            "additionalProperties": False,
            "required": ["sequence", "event_type", "data"],
            "properties": {
                "sequence": {"const": 1},
                "event_type": {"const": "product_state.snapshot"},
                "data": {"$ref": "product-state-snapshot.schema.json"},
            },
        },
    }


def generate_api_manifest(
    openapi: Mapping[str, Any],
    examples: Mapping[str, Any],
    *,
    contract_root: str | Path | None = None,
) -> dict[str, Any]:
    root = product_contract_root() if contract_root is None else Path(contract_root)
    schemas = []
    for path in sorted(root.glob("*.schema.json"), key=lambda item: item.name):
        data = path.read_bytes()
        if len(data) > API_SCHEMA_MAX_BYTES:
            raise ValueError(f"public schema exceeds its bound: {path.name}")
        schemas.append(
            {
                "schema_id": path.name,
                "media_type": "application/schema+json",
                "size_bytes": len(data),
                "sha256": _sha256(data),
            }
        )
    if not schemas:
        raise ValueError("API manifest requires public schemas")
    return {
        "schema_version": API_CONTRACT_SCHEMA_VERSION,
        "package_version": API_CONTRACT_PACKAGE_VERSION,
        "api_version": "v1",
        "product_id": "agent-rocko",
        "openapi": {
            "document_id": OPENAPI_FILENAME,
            "media_type": "application/vnd.oai.openapi+json;version=3.1",
            "size_bytes": len(_canonical_bytes(openapi)),
            "sha256": _sha256(_canonical_bytes(openapi)),
        },
        "examples": {
            "document_id": EXAMPLES_FILENAME,
            "media_type": "application/json",
            "size_bytes": len(_canonical_bytes(examples)),
            "sha256": _sha256(_canonical_bytes(examples)),
        },
        "schemas": schemas,
    }


def write_api_contract_package(output_root: str | Path) -> dict[str, Any]:
    root = Path(output_root)
    if not root.is_dir():
        raise ValueError("API contract output root must already be a directory")
    from .harness_request_schemas import harness_request_schemas

    for name, schema in harness_request_schemas().items():
        (root / name).write_bytes(_canonical_bytes(schema) + b"\n")
    # Startup controls are runtime-owned. Derive their schema from the same
    # catalog rather than silently publishing a closed launch schema without them.
    from .comfy_start_options import startup_options_schema
    launch_name = "comfy-launch.schema.json"
    launch_path = root / launch_name
    launch_source = launch_path if launch_path.is_file() else product_contract_root() / launch_name
    launch_schema = json.loads(launch_source.read_text(encoding="utf-8"))
    launch_schema["properties"]["startup_options"] = startup_options_schema()
    launch_path.write_bytes(_canonical_bytes(launch_schema) + b"\n")
    definitions = load_application_service_catalog()
    examples = load_api_examples()
    openapi = generate_openapi_document(definitions, examples)
    manifest = generate_api_manifest(openapi, examples, contract_root=root)
    for name, value in (
        (OPENAPI_FILENAME, openapi),
        (MANIFEST_FILENAME, manifest),
    ):
        (root / name).write_bytes(_canonical_bytes(value) + b"\n")
    return manifest


def _load_generated_document(name: str) -> dict[str, Any]:
    path = _require_data_file(Path("contracts/product") / name)
    maximum = (
        API_DOCUMENT_MAX_BYTES if name == OPENAPI_FILENAME else API_EXAMPLES_MAX_BYTES
    )
    value = read_bounded_json(path, max_bytes=maximum)
    if not isinstance(value, dict):
        raise ValueError("generated API document must be an object")
    return value


def _openapi_components(components: Mapping[str, Any], paths: Mapping[str, Any]) -> dict[str, Any]:
    """Keep shared parameters and authentication, following schema references once."""
    prefix = "#/components/schemas/"
    schemas = components["schemas"]
    selected: dict[str, Any] = {}
    pending: list[Any] = [paths]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            pending.extend(node.values())
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith(prefix):
                name = ref.removeprefix(prefix).split("/", 1)[0]
                if name in schemas and name not in selected:
                    selected[name] = schemas[name]
                    pending.append(selected[name])
    return {**components, "schemas": selected}


def build_api_contract_application_service_binding() -> ApplicationServiceBinding:
    """Expose the generated package without adding another server or authority."""

    openapi = _load_generated_document(OPENAPI_FILENAME)
    manifest = _load_generated_document(MANIFEST_FILENAME)
    examples = load_api_examples()
    schema_names = {item["schema_id"] for item in manifest["schemas"]}
    services = {item.capability_id: item for item in load_application_service_catalog()}
    capability_ids = set(services)
    from .mediated_application_services import specialist_read_projection_inventory

    example_aliases = {alias: item["capability_id"]
        for item in specialist_read_projection_inventory()
        if item["tool_id"].endswith(".observe")
        for alias in (item["tool_id"], item["tool_id"].removeprefix("application."))}

    def handle(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        action = payload.get("action", "manifest")
        if action == "capabilities" and set(payload) == {"action"}:
            return {
                "schema_version": API_CONTRACT_SCHEMA_VERSION,
                "actions": [
                    "capabilities",
                    "manifest",
                    "openapi",
                    "examples",
                    "schema",
                    "guide",
                ],
                "generated": True,
                "api_version": "v1",
            }
        if action == "manifest" and set(payload) <= {"action"}:
            return manifest
        if action == "openapi":
            if set(payload) - {"action", "capability_id", "path_prefix", "summary_only"}:
                raise ApplicationServiceError(
                    "contracts.invalid_request",
                    "OpenAPI accepts only action, capability_id, path_prefix and summary_only.",
                    status=400,
                )
            routes = None
            if "capability_id" in payload:
                requested = payload["capability_id"]
                if not isinstance(requested, str) or not requested.strip() or len(requested) > 128:
                    raise ApplicationServiceError(
                        "contracts.invalid_request", "capability_id is invalid", status=400
                    )
                service = services.get(example_aliases.get(requested, requested))
                if service is None:
                    raise ApplicationServiceError(
                        "contracts.unknown_capability", "Unknown service capability_id.", status=400
                    )
                routes = {(route.path, route.method.lower()) for route in service.routes}
            prefix = payload.get("path_prefix", "")
            if "path_prefix" in payload and (
                not isinstance(prefix, str) or not prefix.startswith("/") or len(prefix) > 192
            ):
                raise ApplicationServiceError(
                    "contracts.invalid_request", "path_prefix must start with / and fit 192 characters",
                    status=400,
                )
            summary = payload.get("summary_only", False)
            if not isinstance(summary, bool):
                raise ApplicationServiceError(
                    "contracts.invalid_request", "summary_only must be boolean", status=400
                )
            if not summary and routes is None and not prefix:
                return openapi

            paths = {}
            for path, operations in openapi["paths"].items():
                if path.startswith(prefix):
                    methods = {
                        method: operation for method, operation in operations.items()
                        if routes is None or (path, method) in routes
                    }
                    if methods:
                        paths[path] = methods
            result = {key: openapi[key] for key in ("openapi", "jsonSchemaDialect", "info")}
            if summary:
                return {
                    **result,
                    "summary_only": True,
                    "path_count": len(paths),
                    "paths": {path: sorted(methods) for path, methods in paths.items()},
                    "available_capability_ids": sorted(capability_ids),
                    "guidance": (
                        "Use capability_id or path_prefix to fetch detailed OpenAPI operations "
                        "for one service without exceeding the model tool result limit."
                    ),
                }
            if "servers" in openapi:
                result["servers"] = openapi["servers"]
            return {
                **result,
                "filtered": True,
                "paths": paths,
                "components": _openapi_components(openapi["components"], paths),
            }
        if action == "guide":
            # Source189: task guidance read on demand instead of riding on every call; never permission.
            from .task_execution_authorization import GUIDES
            guide_id = payload.get("guide_id")
            if (
                set(payload) != {"action", "guide_id"}
                or not isinstance(guide_id, str)
                or guide_id not in GUIDES
            ):
                raise ApplicationServiceError(
                    "contracts.invalid_request",
                    'Guides accept only {"action":"guide","guide_id":<id>} with guide_id '
                    + " or ".join(f'"{name}"' for name in sorted(GUIDES)) + ".",  # Source213: two guides.
                    status=400,
                )
            return {"guide_id": payload["guide_id"], "authority": "guidance only; never permission",
                    "text": GUIDES[payload["guide_id"]]()}
        if action == "examples":
            if not set(payload) <= {"action", "capability_id", "example_id", "example_action"}:
                raise ApplicationServiceError(
                    "contracts.invalid_request",
                    "Examples accept only action, capability_id, example_id and example_action. "
                    "Remove unsupported fields: limit and offset are not supported. "
                    "Select one exact example_id or narrow by capability_id and example_action.",
                    status=400,
                )
            capability_id = payload.get("capability_id")
            if capability_id is not None and (not isinstance(capability_id, str) or len(capability_id) > 128):
                raise ApplicationServiceError(
                    "contracts.invalid_request", "capability_id is invalid"
                )
            capability_id = example_aliases.get(capability_id, capability_id)
            if capability_id is not None and capability_id not in capability_ids:
                raise ApplicationServiceError(
                    "contracts.unknown_capability",
                    "Unknown service capability_id. Use a service ID such as "
                    "orchestrators.manage, not an action such as orchestrators.create "
                    "or a model tool name. For a known tool, its supplied schema "
                    "already defines the accepted arguments.",
                    status=400,
                )
            filters = {key: payload[key] for key in ("example_id", "example_action") if key in payload}
            if any(not isinstance(value, str) or not value or len(value) > 192 for value in filters.values()):
                raise ApplicationServiceError("contracts.invalid_request", "Example filters must be nonempty strings of at most 192 characters")
            if "example_action" in filters and capability_id is None:
                raise ApplicationServiceError("contracts.invalid_request", "example_action requires a service capability_id")
            selected = [item for item in examples["examples"]
                if (capability_id is None or item["capability_id"] == capability_id)
                and ("example_id" not in filters or item["id"] == filters["example_id"])
                and ("example_action" not in filters or
                     item["payload"].get("action", item["query"].get("action")) == filters["example_action"])]
            result = {**examples, "examples": selected}
            if filters and not selected:
                available = [item for item in examples["examples"]
                    if capability_id is None or item["capability_id"] == capability_id]
                result.update(
                    available_examples=[{"id": item["id"], "capability_id": item["capability_id"],
                        "action": item["payload"].get("action", item["query"].get("action"))}
                        for item in available[:16]],
                    available_example_count=len(available),
                    guidance="No published example matches. Use an available example or the supplied tool schema; example coverage does not limit supported actions.",
                )
                if capability_id is not None and "example_id" in filters:
                    exact = next((item for item in examples["examples"]
                                  if item["id"] == filters["example_id"]), None)
                    if exact is not None and exact["capability_id"] != capability_id:
                        result.update(
                            example_capability_id=exact["capability_id"],
                            guidance="The exact example exists under a different service capability. "
                                "Use example_capability_id as the capability_id filter, or omit "
                                "capability_id. Reading an example does not grant execution permission.",
                        )
                if capability_id == "orchestrators.read" and "example_capability_id" not in result:
                    # The application-tool envelope is intentionally generic;
                    # an absent example does not enumerate supported actions.
                    result["action_discovery"] = {
                        "tool_id": "application.orchestrators.read",
                        "arguments": {"payload": {"action": "capabilities"}},
                    }
                    result["guidance"] += (
                        " Read action_discovery once for the service's supported actions; "
                        "do not keep guessing example names. This inspection grants no access."
                    )
            return result
        if action == "schema" and set(payload) == {"action", "schema_id"}:
            schema_id = payload.get("schema_id")
            if (
                not isinstance(schema_id, str)
                or _SCHEMA_NAME.fullmatch(schema_id) is None
                or schema_id not in schema_names
            ):
                raise ApplicationServiceError(
                    "contracts.schema_not_found",
                    "Public schema was not found. Use action manifest to find an exact "
                    "schema_id; do not invent a filename. For a service request, use action "
                    "examples with capability_id, or inspect its available model tool via tool.schema.",
                    status=404,
                )
            path = _require_data_file(Path("contracts/product") / schema_id)
            schema = read_bounded_json(path, max_bytes=API_SCHEMA_MAX_BYTES)
            if not isinstance(schema, dict):
                raise ApplicationServiceError(
                    "contracts.schema_invalid",
                    "Public schema is invalid",
                    status=500,
                )
            return {"schema_id": schema_id, "schema": schema}
        raise ApplicationServiceError(
            "contracts.invalid_request",
            "Contract read action or fields are unsupported. Supported actions: "
            "capabilities, manifest, openapi, examples, schema, guide. For service usage, "
            "use action examples with capability_id. The schema action requires "
            "only action and an exact schema_id from manifest, not capability_id.",
            status=400,
        )

    return ApplicationServiceBinding(
        "contracts.read",
        handle,
        lambda: ApplicationCapabilityStatus(
            "contracts.read",
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=(
                "OpenAPI, examples, manifest, and product schemas are generated "
                "from the versioned application-service package"
            ),
        ),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Agent Rocko API contracts")
    parser.add_argument("--output-root", required=True)
    args = parser.parse_args(argv)
    manifest = write_api_contract_package(args.output_root)
    print(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "API_CONTRACT_PACKAGE_VERSION",
    "API_CONTRACT_SCHEMA_VERSION",
    "EXAMPLES_FILENAME",
    "MANIFEST_FILENAME",
    "OPENAPI_FILENAME",
    "build_api_contract_application_service_binding",
    "generate_api_manifest",
    "generate_openapi_document",
    "load_api_examples",
    "product_contract_root",
    "validate_api_examples",
    "write_api_contract_package",
]
