"""Fail-closed runtime-content policy for the private AR TTS engine.

This module performs no acquisition, package import, model load, device probe,
or process launch.  The gateway and worker both call the same policy before a
model runtime can execute.  Optional-component installed state is the
authorization authority; explicit owned-file checks are a second line of
defence against deleted, partial, or substituted managed content.
"""

from __future__ import annotations

import re
import stat
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    optional_component_catalog_fingerprint,
    validate_optional_component_catalog,
    validate_optional_component_state,
)
from agent_rocko.tts_engine_registry import asr_backend_ids, engine_table
from agent_rocko.asr_choices import WHISPER_CHOICES, recognizer_component_model
from agent_rocko.tts_static_planning import (
    TTS_NETWORK_BACKED_MODELS,
    validate_tts_voice_identifier,
)

from config import (
    AR_STATE_ROOT,
    COMPONENT_PACK_VIEW_ROOT,
    MODELS_DIR,
    MODEL_SETUP,
)


class TtsRuntimeContentError(RuntimeError):
    """Raised when optional-component or managed-content readiness fails."""


NETWORK_BACKED_MODELS = TTS_NETWORK_BACKED_MODELS
ASR_BACKEND_IDS = frozenset(asr_backend_ids())
MODEL_COMPONENT_IDS = {
    model_id: f"tts.{model_id}" for model_id in MODEL_SETUP
}
MODEL_COMPONENT_IDS.update({recognizer_component_model(size): row['component_id']
                            for size, row in WHISPER_CHOICES.items()})


def component_content_root(
    model: str, *, view_root: str | Path = COMPONENT_PACK_VIEW_ROOT
) -> Path:
    """Return the isolated managed-content view owned by one TTS component."""

    try:
        component_id = MODEL_COMPONENT_IDS[model]
    except KeyError as exc:
        raise TtsRuntimeContentError(f"unknown TTS model {model!r}") from exc
    root = Path(view_root).expanduser().absolute()
    candidate = root / component_id
    try:
        candidate.resolve(strict=False).relative_to(root.resolve(strict=False))
    except (OSError, ValueError) as exc:
        raise TtsRuntimeContentError("TTS component content root escaped") from exc
    return candidate

# Files without a MODEL_SETUP.required_weight_files declaration in the
# transferred runtime.  These names come from the retained installer and the
# live loader's exercised paths; they are readiness sentinels, not install
# locks and do not make a pending component installable.
_SPECIAL_MODEL_FILES: dict[str, tuple[str, ...]] = {
    model: tuple(files) for model, files in engine_table("sentinel_files").items()
}

# Additional runtime files outside each entry's primary weights directory.
# A directory alone is never treated as proof of managed-content readiness.
_ADDITIONAL_MODEL_FILES: dict[str, tuple[str, ...]] = {
    model: tuple(files) for model, files in engine_table("additional_files").items()
}

# AR-managed source trees injected by tts_worker._activate_ar_runtime().  The
# optional-component transaction authorizes them; these regular-file checks
# ensure a deleted or symlink-substituted tree cannot be executed afterward.
_REQUIRED_SOURCE_FILES: dict[str, tuple[str, ...]] = {
}

WHISPER_MODEL_FILES = {size: row['checkpoint'] for size, row in WHISPER_CHOICES.items()}
_WHISPER_COMPONENT_FILES = {recognizer_component_model(size): f"whisper/{row['checkpoint']}"
                            for size, row in WHISPER_CHOICES.items()}

_KOKORO_VOICE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")

def _safe_relative_file(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        raise TtsRuntimeContentError("TTS content policy contains an unsafe file path")
    relative = PurePosixPath(value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise TtsRuntimeContentError("TTS content policy contains an unsafe file path")
    return relative


def _regular_owned_file(root: Path, relative: str) -> tuple[bool, str]:
    """Require a non-empty regular file below a real, non-symlink root."""

    relative_path = _safe_relative_file(relative)
    # Keep the caller-visible path for lstat: resolving it first would turn a
    # symlinked root into its target and accidentally bless the substitution.
    owned_root = Path(root).expanduser().absolute()
    cursor = owned_root
    try:
        root_mode = cursor.lstat().st_mode
    except OSError:
        return False, f"content root is missing for required file: {relative}"
    if stat.S_ISLNK(root_mode) or not stat.S_ISDIR(root_mode):
        return False, f"content root is not a real directory for: {relative}"

    try:
        trusted_root = owned_root.resolve(strict=True)
    except OSError:
        return False, f"content root cannot be resolved safely for: {relative}"
    candidate = owned_root.joinpath(*relative_path.parts)
    try:
        candidate.resolve(strict=False).relative_to(trusted_root)
    except (OSError, ValueError):
        return False, f"content path escapes its AR-owned root: {relative}"

    for part in relative_path.parts[:-1]:
        cursor = cursor / part
        try:
            mode = cursor.lstat().st_mode
        except OSError:
            return False, f"required content file is missing: {relative}"
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            return False, f"content parent is not a real directory for: {relative}"

    try:
        file_stat = candidate.lstat()
    except OSError:
        return False, f"required content file is missing: {relative}"
    if stat.S_ISLNK(file_stat.st_mode) or not stat.S_ISREG(file_stat.st_mode):
        return False, f"required content is not a regular file: {relative}"
    if file_stat.st_size <= 0:
        return False, f"required content file is empty: {relative}"
    return True, ""


def required_model_files(model: str) -> tuple[str, ...]:
    """Return deterministic model-root-relative readiness files."""

    if model in _WHISPER_COMPONENT_FILES:
        return (_WHISPER_COMPONENT_FILES[model],)
    if model not in MODEL_SETUP:
        raise TtsRuntimeContentError(f"unknown TTS model {model!r}")
    if model in NETWORK_BACKED_MODELS:
        return ()
    setup = MODEL_SETUP[model]
    files: list[str] = []
    weights_dir = setup.get("weights_dir")
    primary = tuple(setup.get("required_weight_files", ()))
    if not primary:
        primary = _SPECIAL_MODEL_FILES.get(model, ())
    if weights_dir:
        files.extend(f"{weights_dir}/{item}" for item in primary)
    elif primary:
        raise TtsRuntimeContentError(
            f"TTS content policy for {model!r} has files without a weights root"
        )
    files.extend(_ADDITIONAL_MODEL_FILES.get(model, ()))
    if not files:
        raise TtsRuntimeContentError(
            f"TTS content policy for local model {model!r} has no regular-file sentinels"
        )
    for item in files:
        _safe_relative_file(item)
    return tuple(files)


def required_source_files(model: str) -> tuple[str, ...]:
    if model not in MODEL_COMPONENT_IDS:
        raise TtsRuntimeContentError(f"unknown TTS model {model!r}")
    files = _REQUIRED_SOURCE_FILES.get(model, ())
    for item in files:
        _safe_relative_file(item)
    return files


def owned_model_file(
    relative: str, *, models_root: str | Path = MODELS_DIR
) -> Path:
    """Return one already-present AR-owned model file or fail closed."""

    relative_path = _safe_relative_file(relative)
    root = Path(models_root)
    ready, blocker = _regular_owned_file(root, relative)
    if not ready:
        raise TtsRuntimeContentError(blocker)
    return root.resolve(strict=True).joinpath(*relative_path.parts)


def kokoro_voice_path(
    voice: Any, *, models_root: str | Path = MODELS_DIR
) -> Path:
    """Resolve a public Kokoro voice ID to its exact owned local ``.pt`` file."""

    try:
        identifier = validate_tts_voice_identifier("kokoro", voice)
    except ValueError as exc:
        raise TtsRuntimeContentError("Kokoro voice must be a managed voice identifier") from exc
    if not identifier or _KOKORO_VOICE_ID.fullmatch(identifier) is None:
        raise TtsRuntimeContentError("Kokoro voice must be a managed voice identifier")
    return owned_model_file(
        f"kokoro/voices/{identifier}.pt", models_root=models_root
    )


def whisper_model_path(size: str, *, models_root: str | Path | None = None) -> Path:
    """Return an already-present owned Whisper checkpoint or fail closed.

    Registry ASR backends (selectable like a Whisper size) live in their own
    component; their primary weight file is checked there instead, and
    ``models_root`` is ignored for them.
    """

    if size in ASR_BACKEND_IDS:
        require_observed_runtime_content(size)
        return owned_model_file(required_model_files(size)[0],
                                models_root=component_content_root(size))
    filename = WHISPER_MODEL_FILES.get(size)
    if filename is None:
        choices = ", ".join(WHISPER_MODEL_FILES)
        raise TtsRuntimeContentError(
            f"unsupported Whisper model size {size!r}; choose from {choices}"
        )
    relative = f"whisper/{filename}"
    if models_root is None:
        model = recognizer_component_model(size)
        require_observed_runtime_content(model)
        models_root = component_content_root(model)
    return owned_model_file(relative, models_root=models_root)


def load_speecht5_speaker_bank(*, models_root: str | Path = MODELS_DIR):
    """Map the exact, offline-derived speaker bank without a PyArrow runtime."""

    import numpy as np

    path = owned_model_file(
        "speecht5-xvectors/speakers.npy", models_root=models_root
    )
    try:
        # NPY v1: 128-byte header plus all 7,931 original 512-float vectors.
        if path.stat().st_size != 128 + 7931 * 512 * 4:
            raise ValueError("unexpected speaker bank size")
        bank = np.load(path, mmap_mode="r", allow_pickle=False, max_header_size=1024)
        if (
            not isinstance(bank, np.memmap)
            or bank.shape != (7931, 512)
            or bank.dtype != np.dtype("<f4")
            or not bank.flags.c_contiguous
            or bank.offset != 128
            or not np.isfinite(bank).all()
        ):
            raise ValueError("invalid speaker bank")
        return bank
    except (OSError, ValueError, EOFError) as exc:
        raise TtsRuntimeContentError(
            "SpeechT5 speaker bank is invalid; repair the qualified tts.speecht5 component"
        ) from exc


def _target_ready(
    entry_id: str,
    *,
    target: Mapping[str, Any],
    state_entry: Mapping[str, Any] | None,
) -> str | None:
    if target.get("qualification_status") != "qualified":
        return f"optional target {entry_id!r} is not qualified"
    if state_entry is None or state_entry.get("status") != "installed":
        return f"optional target {entry_id!r} is not installed"
    version = target.get("version")
    ref = target.get("ref")
    if version is not None and state_entry.get("installed_version") != version:
        return f"optional target {entry_id!r} installed version is stale"
    if ref is not None and state_entry.get("installed_ref") != ref:
        return f"optional target {entry_id!r} installed ref is stale"
    return None


def assess_runtime_content(
    model: str,
    *,
    catalog: Mapping[str, Any],
    state: Mapping[str, Any],
    models_root: str | Path | None = None,
    source_root: str | Path | None = None,
) -> dict[str, Any]:
    """Pure readiness assessment shared by gateway preflight and worker load."""

    if model not in MODEL_COMPONENT_IDS:
        raise TtsRuntimeContentError(f"unknown TTS model {model!r}")
    content_root = component_content_root(model)
    selected_models_root = content_root if models_root is None else Path(models_root)
    selected_source_root = content_root if source_root is None else Path(source_root)
    validated_catalog = validate_optional_component_catalog(catalog)
    detached_state = {
        key: value
        for key, value in state.items()
        if key not in {"catalog_changed", "change_token"}
    }
    validated_state = validate_optional_component_state(detached_state)
    expected_fingerprint = optional_component_catalog_fingerprint(validated_catalog)

    blockers: list[str] = []
    if state.get("catalog_changed") is True or (
        validated_state["catalog_fingerprint"] != expected_fingerprint
    ):
        blockers.append("optional-component state does not match the active catalog")

    components = {item["id"]: item for item in validated_catalog["components"]}
    groups = {
        item["id"]: item for item in validated_catalog["shared_dependency_groups"]
    }
    component_id = MODEL_COMPONENT_IDS[model]
    component = components.get(component_id)
    resolved_components: list[str] = []
    if component is None:
        blockers.append(f"optional component {component_id!r} is absent from the catalog")
    else:
        visited: set[str] = set()

        def visit(candidate_id: str) -> None:
            if candidate_id in visited:
                return
            candidate = components.get(candidate_id)
            if candidate is None:
                blockers.append(
                    f"optional dependency {candidate_id!r} is absent from the catalog"
                )
                return
            for dependency_id in candidate["depends_on"]:
                visit(dependency_id)
            visited.add(candidate_id)
            resolved_components.append(candidate_id)

        visit(component_id)

    required_groups: list[str] = []
    for candidate_id in resolved_components:
        candidate = components[candidate_id]
        blocker = _target_ready(
            candidate_id,
            target=candidate["target"],
            state_entry=validated_state["components"].get(candidate_id),
        )
        if blocker:
            blockers.append(blocker)
        component_state = validated_state["components"].get(candidate_id)
        if component_state is not None and component_state.get(
            "shared_dependency_groups"
        ) != candidate["shared_dependency_groups"]:
            blockers.append(
                f"optional target {candidate_id!r} dependency-group state is stale"
            )
        for group_id in candidate["shared_dependency_groups"]:
            if group_id not in required_groups:
                required_groups.append(group_id)

    for group_id in required_groups:
        group = groups.get(group_id)
        if group is None:
            blockers.append(
                f"shared dependency group {group_id!r} is absent from the catalog"
            )
            continue
        blocker = _target_ready(
            group_id,
            target=group["target"],
            state_entry=validated_state["shared_dependency_groups"].get(group_id),
        )
        if blocker:
            blockers.append(blocker)

    model_files = required_model_files(model)
    source_files = required_source_files(model)
    if not blockers:
        for relative in model_files:
            ready, blocker = _regular_owned_file(selected_models_root, relative)
            if not ready:
                blockers.append(blocker)
        for relative in source_files:
            ready, blocker = _regular_owned_file(selected_source_root, relative)
            if not ready:
                blockers.append(blocker)

    return {
        "schema_version": 1,
        "model": model,
        "optional_component_id": component_id,
        "ready": not blockers,
        "network_required": model in NETWORK_BACKED_MODELS,
        "network_reachability": (
            "not_probed" if model in NETWORK_BACKED_MODELS else "not_applicable"
        ),
        "required_model_files": list(model_files),
        "required_source_files": list(source_files),
        "blockers": blockers,
    }


def observed_runtime_content(
    model: str,
    *,
    state_root: str | Path = AR_STATE_ROOT,
    models_root: str | Path | None = None,
    source_root: str | Path | None = None,
) -> dict[str, Any]:
    """Read AR's optional state without creating it and assess one model."""

    authority = OptionalComponentStateAuthority(state_root)
    return assess_runtime_content(
        model,
        catalog=authority.catalog,
        state=authority.observe(),
        models_root=models_root,
        source_root=source_root,
    )


def require_observed_runtime_content(
    model: str,
    *,
    state_root: str | Path = AR_STATE_ROOT,
    models_root: str | Path | None = None,
    source_root: str | Path | None = None,
) -> dict[str, Any]:
    assessment = observed_runtime_content(
        model,
        state_root=state_root,
        models_root=models_root,
        source_root=source_root,
    )
    if not assessment["ready"]:
        raise TtsRuntimeContentError(
            f"TTS model {model!r} is not runtime-ready: "
            + "; ".join(assessment["blockers"])
        )
    return assessment


__all__ = [
    "MODEL_COMPONENT_IDS",
    "NETWORK_BACKED_MODELS",
    "TtsRuntimeContentError",
    "WHISPER_MODEL_FILES",
    "assess_runtime_content",
    "component_content_root",
    "kokoro_voice_path",
    "load_speecht5_speaker_bank",
    "observed_runtime_content",
    "owned_model_file",
    "required_model_files",
    "required_source_files",
    "require_observed_runtime_content",
    "whisper_model_path",
]
