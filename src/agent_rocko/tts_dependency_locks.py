"""Strict, no-effect TTS dependency and component-pack lock status.

The retained TTS installer is evidence, never an executable AR installer.  This
module exposes the locally provable source refs and dependency pins while
keeping local engines fail-closed until a complete component-pack lock and its
normal product driver exist. Network speech clients require qualified immutable
libraries and explicit installed state, but have no model content to acquire.
Shared Python roots are composed through the
same immutable graph used by the distro build; no venv, live pip, model load,
download, or process is involved.
"""

from __future__ import annotations

import hashlib
import json
import re
from importlib.metadata import PackageNotFoundError, files
from pathlib import Path
from sysconfig import get_path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from .bounded_json import read_bounded_json
from .component_packs import load_component_pack_locks
from .optional_components import OptionalComponentPlanner, load_optional_component_catalog
from .shared_dependency_graph import SharedPythonGraph, load_shared_python_graph
from .tts_engine_registry import ENGINE_IDS
from .tts_static_planning import TTS_NETWORK_BACKED_MODELS, TTS_STATIC_MODELS


TTS_ENGINE_LOCK_STATUS_SCHEMA_VERSION = "1.0.0"
MAX_TTS_ENGINE_LOCK_STATUS_BYTES = 2 * 1024 * 1024
MAX_TTS_LOCK_ENTRIES = len(ENGINE_IDS)
_SOURCE_PATH = (
    Path(__file__).resolve().parents[2]
    / "config"
    / "product"
    / "tts-engine-lock-status.json"
)
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_EXACT_REQUIREMENT = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9,._-]+\])?"
    r"==[A-Za-z0-9][A-Za-z0-9._+!-]{0,127}$"
)
_EXACT_VCS_REQUIREMENT = re.compile(
    r"^git\+https://[^\s@]+@[0-9a-f]{40}$"
)
_ROOT_FIELDS = frozenset(
    {"schema_version", "product_id", "python", "policy", "shared_base", "entries"}
)
_PYTHON_FIELDS = frozenset(
    {"version", "installation_mode", "virtual_environment_policy"}
)
_POLICY_FIELDS = frozenset(
    {
        "automatic_download",
        "live_python_mutation",
        "default_installable",
        "component_pack_lock_required",
        "retained_installer",
        "retained_base_installer",
    }
)
_SHARED_FIELDS = frozenset(
    {"group_id", "roots_lock", "roots_lock_sha256", "qualification_evidence"}
)
_ENTRY_FIELDS = frozenset(
    {
        "engine_id",
        "optional_component_id",
        "role",
        "donor_evidence",
        "sources",
        "exact_dependency_pins",
        "unresolved_dependency_specs",
        "component_pack_lock",
        "installable",
        "blockers",
    }
)
_SOURCE_FIELDS = frozenset({"kind", "locator", "ref", "file_selectors"})
_SOURCE_KINDS = frozenset(
    {
        "git_repository",
        "huggingface_repository",
        "https_file",
        "package_index",
        "cloud_service",
    }
)
_EXPECTED_SHARED_GROUPS = frozenset(
    {
        "python.accelerated-inference",
        "python.media-core",
        "python.service-core",
        "python.speech-transcription",
    }
)
_REQUIRED_BLOCKERS = frozenset(
    {
        "component_pack_lock_missing",
        "cp314_engine_runtime_unqualified",
        "exact_file_hashes_missing",
        "exact_file_sizes_missing",
        "license_review_missing",
        "sbom_missing",
    }
)


class TtsDependencyLockError(ValueError):
    """The TTS lock-status catalog or requested static plan is unsafe."""


def _default_path() -> Path:
    relative = Path("agent_rocko_config/product/tts-engine-lock-status.json")
    candidates = (
        _SOURCE_PATH,
        Path(__file__).resolve().parent.parent / relative,
        Path(get_path("data")) / relative,
    )
    for candidate in candidates:
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    try:
        distribution_files = files("agent-rocko") or ()
    except PackageNotFoundError:
        distribution_files = ()
    suffix = "agent_rocko_config/product/tts-engine-lock-status.json"
    for item in distribution_files:
        if str(item).replace("\\", "/").endswith(suffix):
            candidate = Path(item.locate())
            if candidate.is_file() and not candidate.is_symlink():
                return candidate
    return _SOURCE_PATH


DEFAULT_TTS_ENGINE_LOCK_STATUS_PATH = _default_path()


def _strict(value: Any, fields: frozenset[str], description: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise TtsDependencyLockError(f"{description} must be an object")
    missing = sorted(fields - set(value))
    unknown = sorted(set(value) - fields)
    if missing:
        raise TtsDependencyLockError(f"{description} is missing {missing[0]!r}")
    if unknown:
        raise TtsDependencyLockError(f"{description} has unknown field {unknown[0]!r}")
    return value


def _text(value: Any, description: str, *, maximum: int = 2048) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or "\x00" in value
        or len(value.encode("utf-8")) > maximum
    ):
        raise TtsDependencyLockError(f"{description} must be bounded nonempty text")
    return value


def _identifier(value: Any, description: str) -> str:
    text = _text(value, description, maximum=128)
    if _IDENTIFIER.fullmatch(text) is None:
        raise TtsDependencyLockError(f"{description} must be a stable identifier")
    return text


def _repository_path(value: Any, description: str) -> str:
    text = _text(value, description, maximum=512)
    if (
        "\\" in text
        or "$" in text
        or "%" in text
        or Path(text).is_absolute()
        or re.match(r"^[A-Za-z]:", text)
        or ".." in Path(text).parts
    ):
        raise TtsDependencyLockError(f"{description} must be a safe repository path")
    return text


def _text_array(
    value: Any,
    description: str,
    *,
    maximum_items: int = 256,
    require_items: bool = False,
) -> list[str]:
    if (
        isinstance(value, (str, bytes, bytearray))
        or not isinstance(value, list)
        or len(value) > maximum_items
        or (require_items and not value)
    ):
        raise TtsDependencyLockError(f"{description} must be a bounded array")
    result = [_text(item, f"{description}[{index}]") for index, item in enumerate(value)]
    if len(result) != len(set(result)):
        raise TtsDependencyLockError(f"{description} contains duplicates")
    return result


def _safe_https(value: str, description: str) -> None:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise TtsDependencyLockError(f"{description} must be credential-free HTTPS")


def _source(value: Any, description: str) -> dict[str, Any]:
    source = _strict(value, _SOURCE_FIELDS, description)
    kind = source["kind"]
    if kind not in _SOURCE_KINDS:
        raise TtsDependencyLockError(f"{description}.kind is unsupported")
    locator = _text(source["locator"], f"{description}.locator")
    ref = source["ref"]
    if ref is not None and (
        not isinstance(ref, str) or _COMMIT.fullmatch(ref) is None
    ):
        raise TtsDependencyLockError(f"{description}.ref must be a full commit or null")
    selectors = _text_array(source["file_selectors"], f"{description}.file_selectors")
    for selector in selectors:
        if (
            "\\" in selector
            or selector.startswith("/")
            or ".." in Path(selector).parts
            or "$" in selector
            or "%" in selector
        ):
            raise TtsDependencyLockError(f"{description} has an unsafe file selector")
    if kind in {"git_repository", "https_file"}:
        _safe_https(locator, f"{description}.locator")
    elif kind == "huggingface_repository":
        if re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", locator) is None:
            raise TtsDependencyLockError(
                f"{description}.locator must be a Hugging Face repository id"
            )
    elif kind == "package_index":
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9,._-]+\])?", locator) is None:
            raise TtsDependencyLockError(f"{description}.locator is not a package name")
    return {
        "kind": kind,
        "locator": locator,
        "ref": ref,
        "file_selectors": selectors,
    }


def validate_tts_engine_lock_status(value: Any) -> dict[str, Any]:
    """Validate the exact qualified/pending TTS engine lock inventory."""

    root = _strict(value, _ROOT_FIELDS, "TTS engine lock status")
    if root["schema_version"] != TTS_ENGINE_LOCK_STATUS_SCHEMA_VERSION:
        raise TtsDependencyLockError("TTS engine lock status version is unsupported")
    if root["product_id"] != "agent-rocko":
        raise TtsDependencyLockError("TTS engine lock status product is not Agent Rocko")
    python = _strict(root["python"], _PYTHON_FIELDS, "TTS lock Python policy")
    if python != {
        "version": "3.14.7",
        "installation_mode": "direct",
        "virtual_environment_policy": "forbidden_for_qualified_groups",
    }:
        raise TtsDependencyLockError("TTS locks must use direct CPython 3.14.7")
    policy = _strict(root["policy"], _POLICY_FIELDS, "TTS lock policy")
    if any(
        policy[field] is not expected
        for field, expected in (
            ("automatic_download", False),
            ("live_python_mutation", False),
            ("default_installable", False),
            ("component_pack_lock_required", True),
        )
    ):
        raise TtsDependencyLockError("TTS lock status must remain no-effect and fail-closed")
    _repository_path(policy["retained_installer"], "retained_installer")
    _repository_path(policy["retained_base_installer"], "retained_base_installer")

    shared = root["shared_base"]
    if not isinstance(shared, list) or not 1 <= len(shared) <= 16:
        raise TtsDependencyLockError("shared_base must be a bounded array")
    shared_ids: set[str] = set()
    for index, item in enumerate(shared):
        row = _strict(item, _SHARED_FIELDS, f"shared_base[{index}]")
        group_id = _identifier(row["group_id"], f"shared_base[{index}].group_id")
        if group_id in shared_ids:
            raise TtsDependencyLockError("shared_base repeats a group")
        shared_ids.add(group_id)
        _repository_path(row["roots_lock"], f"shared_base[{index}].roots_lock")
        if not isinstance(row["roots_lock_sha256"], str) or _SHA256.fullmatch(
            row["roots_lock_sha256"]
        ) is None:
            raise TtsDependencyLockError("shared_base has an invalid roots lock hash")
        _repository_path(
            row["qualification_evidence"],
            f"shared_base[{index}].qualification_evidence",
        )
    if shared_ids != _EXPECTED_SHARED_GROUPS:
        raise TtsDependencyLockError("shared_base does not name the exact TTS shared groups")

    entries = root["entries"]
    if not isinstance(entries, list) or len(entries) != MAX_TTS_LOCK_ENTRIES:
        raise TtsDependencyLockError(f"TTS lock status must contain exactly {MAX_TTS_LOCK_ENTRIES} entries")
    parsed_entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(entries):
        entry = _strict(item, _ENTRY_FIELDS, f"entries[{index}]")
        engine_id = _identifier(entry["engine_id"], f"entries[{index}].engine_id")
        if engine_id in seen:
            raise TtsDependencyLockError("TTS lock status repeats an engine")
        seen.add(engine_id)
        component_id = _identifier(
            entry["optional_component_id"],
            f"entries[{index}].optional_component_id",
        )
        if component_id != f"tts.{engine_id}":
            raise TtsDependencyLockError("TTS lock entry component identity differs")
        role = entry["role"]
        expected_role = (
            "synthesis_engine" if engine_id in TTS_STATIC_MODELS else "auxiliary_transcription"
        )
        if role != expected_role:
            raise TtsDependencyLockError("TTS lock entry role differs from runtime truth")
        evidence = _text_array(
            entry["donor_evidence"],
            f"entries[{index}].donor_evidence",
            require_items=True,
        )
        raw_sources = entry["sources"]
        if not isinstance(raw_sources, list) or not 1 <= len(raw_sources) <= 16:
            raise TtsDependencyLockError("TTS entry sources must be a bounded array")
        sources = [
            _source(source, f"entries[{index}].sources[{source_index}]")
            for source_index, source in enumerate(raw_sources)
        ]
        source_keys = {(item["kind"], item["locator"], item["ref"]) for item in sources}
        if len(source_keys) != len(sources):
            raise TtsDependencyLockError("TTS entry repeats a source identity")
        exact_pins = _text_array(
            entry["exact_dependency_pins"],
            f"entries[{index}].exact_dependency_pins",
            maximum_items=128,
        )
        for pin in exact_pins:
            if (
                _EXACT_REQUIREMENT.fullmatch(pin) is None
                and _EXACT_VCS_REQUIREMENT.fullmatch(pin) is None
            ):
                raise TtsDependencyLockError("exact_dependency_pins contains a non-exact spec")
        unresolved = _text_array(
            entry["unresolved_dependency_specs"],
            f"entries[{index}].unresolved_dependency_specs",
            maximum_items=128,
        )
        installable = entry["installable"]
        if not isinstance(installable, bool):
            raise TtsDependencyLockError("TTS entry installable must be boolean")
        component_pack_lock = entry["component_pack_lock"]
        blockers = _text_array(
            entry["blockers"],
            f"entries[{index}].blockers",
            maximum_items=32,
            require_items=not installable,
        )
        if any(_IDENTIFIER.fullmatch(item) is None for item in blockers):
            raise TtsDependencyLockError("TTS entry blocker must be an identifier")
        if installable:
            if engine_id in TTS_NETWORK_BACKED_MODELS:
                if component_pack_lock is not None:
                    raise TtsDependencyLockError("network speech has no model component pack")
                if not exact_pins or not any(source["kind"] == "cloud_service" for source in sources):
                    raise TtsDependencyLockError("network speech requires exact client pins and its service identity")
            else:
                _repository_path(
                    component_pack_lock,
                    f"entries[{index}].component_pack_lock",
                )
            if blockers or unresolved:
                raise TtsDependencyLockError(
                    "installable TTS entry cannot retain blockers or unresolved specs"
                )
        else:
            if component_pack_lock is not None:
                raise TtsDependencyLockError(
                    "pending TTS entry cannot name a component pack lock"
                )
            if not _REQUIRED_BLOCKERS <= set(blockers):
                raise TtsDependencyLockError(
                    "TTS entry omits a required fail-closed blocker"
                )
        parsed_entries.append(
            {
                "engine_id": engine_id,
                "optional_component_id": component_id,
                "role": role,
                "donor_evidence": evidence,
                "sources": sources,
                "exact_dependency_pins": exact_pins,
                "unresolved_dependency_specs": unresolved,
                "component_pack_lock": component_pack_lock,
                "installable": installable,
                "blockers": blockers,
            }
        )
    if seen != set(ENGINE_IDS):
        raise TtsDependencyLockError("TTS lock entries differ from the live engine inventory")
    if [item["engine_id"] for item in parsed_entries] != sorted(seen):
        raise TtsDependencyLockError("TTS lock entries must be sorted by engine_id")
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def load_tts_engine_lock_status(path: str | Path | None = None) -> dict[str, Any]:
    selected = DEFAULT_TTS_ENGINE_LOCK_STATUS_PATH if path is None else Path(path)
    if selected.is_symlink() or not selected.is_file():
        raise TtsDependencyLockError("TTS engine lock status must be a real file")
    return validate_tts_engine_lock_status(
        read_bounded_json(selected, max_bytes=MAX_TTS_ENGINE_LOCK_STATUS_BYTES)
    )


def _canonical(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def plan_tts_dependency_locks(
    engine_ids: Sequence[str],
    *,
    lock_status: Mapping[str, Any] | None = None,
    optional_catalog: Mapping[str, Any] | None = None,
    shared_python_graph: Mapping[str, Any] | None = None,
    component_pack_locks: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compose TTS status with the existing optional/shared graph authorities."""

    if isinstance(engine_ids, (str, bytes, bytearray)) or not isinstance(
        engine_ids, Sequence
    ):
        raise TtsDependencyLockError("engine_ids must be an array")
    status = validate_tts_engine_lock_status(
        lock_status if lock_status is not None else load_tts_engine_lock_status()
    )
    entries = {item["engine_id"]: item for item in status["entries"]}
    selected: list[str] = []
    for value in engine_ids:
        engine_id = _identifier(value, "engine_id")
        if engine_id not in entries:
            raise TtsDependencyLockError(f"unknown TTS engine: {engine_id}")
        if engine_id in selected:
            raise TtsDependencyLockError("engine_ids cannot contain duplicates")
        selected.append(engine_id)
    selected.sort()
    if not selected:
        raise TtsDependencyLockError("engine_ids cannot be empty")

    optional_value = (
        dict(optional_catalog)
        if optional_catalog is not None
        else load_optional_component_catalog()
    )
    optional_plan = OptionalComponentPlanner(optional_value).plan(
        [entries[item]["optional_component_id"] for item in selected],
        expensive_work_confirmed=True,
    )
    required_python_groups = sorted(
        {
            group["id"]
            for group in optional_plan["shared_dependency_groups"]
            if str(group["id"]).startswith("python.")
        }
    )
    graph_value = (
        dict(shared_python_graph)
        if shared_python_graph is not None
        else load_shared_python_graph()
    )
    graph = SharedPythonGraph(graph_value)
    graph_plan = graph.plan(required_python_groups)
    graph_groups = graph.groups
    for row in status["shared_base"]:
        graph_row = graph_groups.get(row["group_id"])
        if graph_row is None or graph_row["qualification_status"] != "qualified":
            raise TtsDependencyLockError("TTS shared base differs from shared graph truth")
        if (
            graph_row["roots_lock"] != row["roots_lock"]
            or graph_row["roots_lock_sha256"] != row["roots_lock_sha256"]
        ):
            raise TtsDependencyLockError("TTS shared lock identity differs from shared graph")

    pack_locks = dict(
        load_component_pack_locks()
        if component_pack_locks is None
        else component_pack_locks
    )
    rows = []
    components = {item["id"]: item for item in optional_value["components"]}
    for engine_id in selected:
        entry = entries[engine_id]
        pack_present = entry["optional_component_id"] in pack_locks
        pack_matches_status = pack_present and entry["component_pack_lock"] is not None
        row_installable = bool(entry["installable"] and pack_matches_status)
        row_blockers = list(entry["blockers"])
        network_client = engine_id in TTS_NETWORK_BACKED_MODELS
        if entry["installable"] and network_client:
            component = components[entry["optional_component_id"]]
            client_plan = OptionalComponentPlanner(optional_value).plan(
                [component["id"]], expensive_work_confirmed=True,
            )
            client_groups = [group["id"] for group in client_plan["shared_dependency_groups"]
                             if group["id"].startswith("python.")]
            client_graph = graph.plan(client_groups)
            target = component["target"]
            matching_roots = [
                graph.roots[group_id]
                for group_id in client_groups
                if graph.groups[group_id]["owners"] == [component["id"]]
                and graph.groups[group_id]["roots_lock"] == target["source"]
                and "sha256:" + graph.groups[group_id]["roots_lock_sha256"] == target["ref"]
            ]
            client_ready = (
                component["install_method"] == "python_package"
                and not client_plan["blocked"]
                and client_graph["execution_ready"]
                and len(matching_roots) == 1
                and len(matching_roots[0]) == 1
                and list(matching_roots[0].values()) == [target["version"]]
                and set(entry["exact_dependency_pins"]) <= set(client_graph["requirements"])
            )
            row_installable = bool(client_ready)
            if not client_ready:
                row_blockers.append("network_client_library_unqualified")
        elif entry["installable"] and not pack_present:
            row_blockers.append("component_pack_lock_unavailable")
        rows.append(
            {
                "engine_id": engine_id,
                "optional_component_id": entry["optional_component_id"],
                "role": entry["role"],
                "exact_source_ref_count": sum(
                    source["ref"] is not None for source in entry["sources"]
                ),
                "source_count": len(entry["sources"]),
                "exact_dependency_pin_count": len(entry["exact_dependency_pins"]),
                "unresolved_dependency_spec_count": len(
                    entry["unresolved_dependency_specs"]
                ),
                "component_pack_lock_present": pack_present,
                "installable": row_installable,
                "blockers": row_blockers,
            }
        )
    result: dict[str, Any] = {
        "schema_version": 1,
        "product_id": "agent-rocko",
        "python": dict(status["python"]),
        "selected_engine_ids": selected,
        "engines": rows,
        "optional_component_plan": optional_plan,
        "shared_python_plan": graph_plan,
        "component_pack_lock_count": sum(
            row["component_pack_lock_present"] for row in rows
        ),
        "execution_ready": False,
        "executes_commands": False,
        "downloads_dependencies": False,
        "loads_models": False,
        "uses_gpu": False,
        "spawns_processes": False,
        "live_python_mutation": False,
        "virtual_environment": False,
        "activation": graph.config["assembly"]["activation"],
    }
    result["plan_digest"] = "sha256:" + hashlib.sha256(_canonical(result)).hexdigest()
    return result


__all__ = [
    "DEFAULT_TTS_ENGINE_LOCK_STATUS_PATH",
    "MAX_TTS_ENGINE_LOCK_STATUS_BYTES",
    "TTS_ENGINE_LOCK_STATUS_SCHEMA_VERSION",
    "TtsDependencyLockError",
    "load_tts_engine_lock_status",
    "plan_tts_dependency_locks",
    "validate_tts_engine_lock_status",
]
