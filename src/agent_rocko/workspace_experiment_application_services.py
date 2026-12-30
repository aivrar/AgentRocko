"""Unified application-service bindings for managed workspace experiments."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .workspace_experiments import (
    MAX_WORKSPACE_PAGE,
    WorkspaceExperimentAuthority,
    WorkspaceExperimentCancellationError,
    WorkspaceExperimentConflict,
    WorkspaceExperimentIntegrityError,
)
from .product_artifacts import ProductArtifactCancellationError, ProductArtifactConflict, ProductArtifactIntegrityError


# Shared with the pure mediated pre-approval validator. This is the canonical
# service action namespace; typed tool names are never accepted as action aliases.
WORKSPACE_MANAGE_ACTIONS = frozenset({
    'experiment_file_write', 'experiment_file_append', 'experiment_file_replace',
    'experiment_run', 'experiment_run_remove', 'experiment_release',
    'experiment_remove', 'experiment_materialize', 'checkpoint_capture',
    'promotion_prepare', 'promotion_review',
})
# Source181: adds a folder to Folders Rocko may copy from. No task grant covers it, so it always waits for the person's
# approval of this exact call in chat. Kept out of WORKSPACE_MANAGE_ACTIONS so older catalogs keep their tool digest.
FOLDER_ALLOW_ACTION = 'folder_allow'
# Source185: writes a project's changes as one patch file in AR's own copy folder; the person's folder is untouched.
# Also kept out of WORKSPACE_MANAGE_ACTIONS (discovery 101 accepts it).
PATCH_ACTION = 'patch'
# Source192: a project's changes as a new branch in the git repo they came from (discovery 102). Prepare writes nothing;
# write_back and write_back_undo are in no grant's table, so each waits for the person's approval of that exact call.
# imgtool1: a worker's own picture in its project copy (discovery 128). Compiled, checked as Full auto, run and saved by
# the service; the write counts against the worker's workspace grant like any other. Also kept out of
# WORKSPACE_MANAGE_ACTIONS so older catalogs keep their digest.
IMAGE_ACTION = 'experiment_image_generate'
# imgnodes1: the job tool image_nodes' read for a mediated worker (discovery 129), a workspaces.read action.
NODES_ACTION = 'experiment_image_nodes'
WORKSPACE_NODES_ROW = 'workspace_tools.image_nodes'
WRITE_BACK_ACTIONS = frozenset({'write_back_prepare', 'write_back', 'write_back_undo'})


def _why(row, code, error=None) -> None:
    """Slice 5 (e): a workspace image call that did not make its image says why on its row: the service's fixed code,
    else the error's class (never its text or the plan). Never raises."""
    try:
        from .log_failure import failure_fields
        row.update(failure_fields(error, code=code if isinstance(code, str) and code else None,
                                  words="A workspace image call did not make its image"))
    except Exception:
        pass


def image_nodes_for(fabric, context, payload):
    """imgnodes1: the live ComfyUI node schemas, by the job tool's own read (job_tool_server.read_nodes) and the same
    shared start as image_generate: a ComfyUI that is not running is started inside the step's workflow, asked as
    the step's own invocation (Full auto). read() checked the caller's right to the copy first."""
    from . import job_tool_server as jobs
    from .cli_job_fabric import _tool_row, workspace_image_hooks

    def refuse(words):
        raise ApplicationServiceError('workspaces.image_refused', words, status=409)

    if context.tool_argument_names is None:
        # Fix round (1): only the typed tool application.workspaces.image_nodes, which a step is offered only with
        # the picture tool (workspace_task_tools.excluded_workspace_task_tools, from its own workspace grant). The
        # generic workspaces.read tool (payload_json), a page or any other caller has no such grant: never a start.
        raise PermissionError('The ComfyUI node read is the tool application.workspaces.image_nodes, offered to a '
                              'worker whose workspace grant can make a picture; it is not a workspaces.read action.')
    hooks = workspace_image_hooks(fabric, context, payload['experiment_id'])
    if hooks is None:
        refuse(jobs.NEEDS_FULL_AUTO)
    _authorize, service, _mark, _unmark, end, comfy = hooks
    now = time.monotonic()
    limit = now + jobs.SERVICE_CALL_SECONDS + (jobs.START_SECONDS if comfy else 0.0)
    if context.deadline_monotonic_ns is not None:
        limit = min(limit, now + (context.deadline_monotonic_ns - time.monotonic_ns()) / 1e9)
    images = jobs.ComfyJobImages(service, context.principal.principal_id)
    row = {'outcome': 'refused', 'seconds': 0.0, 'nodes': None}

    def ready(timeout):
        return jobs.ready_instance(images, timeout, row, start_comfy=None if comfy is None else comfy[0],
                                   claim_comfy=None if comfy is None else comfy[1],
                                   stopping=jobs.CancelledEvent(context.cancelled), deadline=limit,
                                   clock=time.monotonic)
    arguments = {key: payload[key] for key in ('query', 'exact') if key in payload}
    try:
        found = jobs.read_nodes(images, arguments, row, ready=ready, clock=time.monotonic, deadline=limit,
                                stopped=context.cancelled)  # Fix round (2): the step's end sets it too.
    except jobs.ImageRefused as refused:
        row['outcome'] = refused.outcome
        refuse(refused.words)
    except Exception as error:
        row.update(outcome='failed', error=type(error).__name__[:64])
        refuse(jobs.TOOL_FAILED)
    finally:
        end()
        row['seconds'] = round(time.monotonic() - now, 1)
        _tool_row(WORKSPACE_NODES_ROW, row)  # Never fails.
    return {**found, **({'message': jobs.MORE_NODES} if found['more_matched'] else {})}


def image_generate_for(authority, fabric, context, payload):
    """Make one picture with the plan and save it at path in the caller's own project copy.

    The steps are the job tool's (job_tool_server.workspace_image), so every refusal is in its words: compile, Full
    auto check, submit and wait. The check and the services are a job's own (cli_job_fabric.workspace_image_hooks): the
    submit is asked as a model's tool call of this step, with the step's routing binding, lease and fence. The image
    is marked before its submit, so a restart's recovery cancels it."""
    # Imported here, as this file does its other service helpers: cli_job_fabric and the job tool are only needed by
    # this action, and both import far more than the workspace services do.
    from . import job_tool_server as jobs
    from .cli_job_fabric import plain_json, record_workspace_image, workspace_image_hooks
    from .workspace_file_edits import read_image, write_image
    actor = context.principal.principal_id

    def refuse(words):
        raise ApplicationServiceError('workspaces.image_refused', words, status=409)

    try:  # A service payload is frozen (mappings read-only, lists tuples); the compiler reads plain values.
        plan, path, kind = jobs.image_request(plain_json(payload['plan']), payload['path'])
    except jobs.ImageRefused as refused:
        refuse(refused.words)
    current = read_image(authority, fabric, payload['experiment_id'], path, principal_id=actor,
                         cancel_check=context.cancelled)  # The copy, the caller's right to it and the path, first.
    hooks = workspace_image_hooks(fabric, context, payload['experiment_id'])
    if hooks is None:
        refuse(jobs.NEEDS_FULL_AUTO)  # No step to check the submit against: never a submit unchecked.
    authorize, service, mark, unmark, end, comfy = hooks
    now = time.monotonic()
    # imgstart1 (Codex): the call's own end; a start may add only the time it took (jobs.call_end), and never past
    # `limit`, the step's own end (or the start's bound when the step has none).
    deadline = now + jobs.CALL_LIMIT_SECONDS + jobs.SERVICE_CALL_SECONDS
    limit = deadline + (jobs.START_SECONDS if comfy else 0.0)
    row = {'outcome': 'refused', 'seconds': 0.0}
    if context.deadline_monotonic_ns is not None:
        limit = min(limit, now + (context.deadline_monotonic_ns - time.monotonic_ns()) / 1e9)
        deadline = min(deadline, limit)
    try:
        data = jobs.workspace_image(jobs.ComfyJobImages(service, actor), plan, kind, deadline, clock=time.monotonic,
                                    cancelled=context.cancelled, authorize=authorize, mark=mark, unmark=unmark,
                                    start_comfy=None if comfy is None else comfy[0],
                                    claim_comfy=None if comfy is None else comfy[1], row=row, limit=limit)
        row['outcome'] = 'made'
    except jobs.ImageRefused as refused:
        row['outcome'] = refused.outcome
        _why(row, getattr(refused, 'code', None))  # Slice 5 (e): the service's own code (the compiler's, a refusal's).
        refuse(refused.words)
    except OSError as error:
        _why(row, 'image_mark_unwritten', error)
        refuse(jobs.FAILED)  # The mark could not be written: never a submit AR could not write down first.
    except Exception as error:
        _why(row, None, error)
        refuse(jobs.TOOL_FAILED)
    finally:
        end()  # Fix round (1): nothing of this call stays live; a mark left by a failed cancel is the recovery's.
        row['seconds'] = round(time.monotonic() - now, 1)
        record_workspace_image(row)  # imgstart1: never fails the call.

    deadline = jobs.call_end(deadline, limit, row)  # imgstart1 (Codex): the save's end is the image's own.

    def over():  # Fix round (3): stopped, or past the call's own end.
        return context.cancelled() or time.monotonic() >= deadline
    if over():
        refuse(jobs.STOPPED if context.cancelled() else jobs.TIME_UP)  # A late image is never written.
    saved = write_image(authority, fabric, payload['experiment_id'], path, principal_id=actor,
                        expected_sha256=current['sha256'], data=data, cancel_check=over)
    return {**saved, 'kind': jobs.IMAGE_TYPES[kind], 'size_bytes': len(data),
            'message': f'Saved a {jobs.IMAGE_TYPES[kind]} image ({max(1, len(data) // 1024)} KB) at {path}.'}


def _copy_lease(fabric, experiment_id, cancel_check=None):
    """The copy's one execution lease, waited for briefly, so no run or edit changes the files meanwhile. Without an
    event store there are no agents, so no run or edit to exclude."""
    if getattr(fabric, 'event_store', None) is None:
        return nullcontext()
    from .workspace_commands import _read_execution
    return _read_execution(fabric, experiment_id, cancel_check=cancel_check)


def project_patch_for(authority, fabric, capsule_id, *, actor_id, cancel_check=None):
    """The patch of the project that capsule belongs to; the caller must be allowed to read that capsule."""
    from .workspace_materialization import project_patch
    experiment_id = _project_experiment(fabric, capsule_id, actor_id=actor_id)
    with _copy_lease(fabric, experiment_id, cancel_check):
        return project_patch(authority, experiment_id, cancel_check=cancel_check)


def _project_experiment(fabric, capsule_id, *, actor_id):
    """The project copy that capsule works in; the caller must be allowed to read that capsule."""
    from .workspace_session_bindings import _capsule_workspace_binding
    capsule_id = _text(capsule_id, 'capsule_id')
    if fabric is None:
        raise ValueError('Project patches need the orchestrator fabric')
    fabric.require_capsule_permission(principal_id=actor_id, capsule_id=capsule_id, permission='read_content')
    binding = _capsule_workspace_binding(fabric, capsule_id)
    if binding is None:
        raise ValueError(f'{capsule_id} has no project copy; name the capsule_id of the project owner you created')
    return binding['experiment_id']


def write_back_for(authority, fabric, action, payload, *, actor_id, cancel_check=None):
    """Source192: the three write-back actions, each naming the project by a capsule the caller may read."""
    from .workspace_materialization import write_back, write_back_prepare, write_back_undo
    _fields(payload, {'write_back_prepare': {'action', 'capsule_id'},
                      'write_back': {'action', 'capsule_id', 'plan_sha256', 'branch', 'files', 'summary'},
                      'write_back_undo': {'action', 'capsule_id', 'branch', 'commit'}}[action])
    experiment_id = _project_experiment(fabric, payload['capsule_id'], actor_id=actor_id)
    with _copy_lease(fabric, experiment_id, cancel_check):
        if action == 'write_back_prepare':
            return write_back_prepare(authority, experiment_id, capsule_id=payload['capsule_id'],
                                      cancel_check=cancel_check)
        if action == 'write_back':
            files = _paths(payload['files'])
            if not all(isinstance(path, str) for path in files):
                raise TypeError('files must be the paths write_back_prepare returned')
            return write_back(authority, experiment_id, capsule_id=payload['capsule_id'],
                              plan_sha256=_text(payload['plan_sha256'], 'plan_sha256'),
                              branch=_text(payload['branch'], 'branch'), files=files,
                              summary=_text(payload['summary'], 'summary'), cancel_check=cancel_check)
        return write_back_undo(authority, experiment_id, branch=_text(payload['branch'], 'branch'),
                               commit=_text(payload['commit'], 'commit'), cancel_check=cancel_check)


_WINDOWS_MOUNT = Path("/mnt")  # Where the distro mounts Windows drives (drive letter folders beneath).


def copy_folder_authority(authority: WorkspaceExperimentAuthority, root: Any) -> tuple[str, WorkspaceExperimentAuthority]:
    """Source179: one folder the person listed, resolved through links and junctions and checked again, as its own
    read root. The same state and artifact store; nothing is written to the folder."""
    from .harness_settings import HarnessSettingsStore, copy_folder
    folder = copy_folder(root)
    listed = HarnessSettingsStore(authority.database_path.parents[1]).snapshot()["settings"].get("copy_from_folders", [])
    if folder.lower() not in {item.lower() for item in listed}:
        raise PermissionError(
            f"{folder} is not in Folders Rocko may copy from ("
            + ("; ".join(listed) if listed else "the list is empty")
            + "). Ask with workspaces.manage folder_allow and this folder: the person approves that call once in "
            + "chat, or adds it in Connections, Harness startup.")
    resolved, real = _resolve_folder(folder)
    return resolved, WorkspaceExperimentAuthority(authority.database_path, workspace_root=real,
        artifact_store=authority.artifact_store, operation_log=authority.operation_log, clock_ns=authority.clock_ns)


def _resolve_folder(folder: str) -> tuple[str, Path]:
    """The folder resolved through links and junctions, checked again; it must exist outside any AR tree."""
    from .harness_settings import copy_folder
    real = Path(os.path.realpath(_WINDOWS_MOUNT / folder[0].lower() / Path(*folder[3:].split("\\"))))
    relative = real.relative_to(_WINDOWS_MOUNT) if real.is_relative_to(_WINDOWS_MOUNT) else None
    if relative is None or len(relative.parts) < 2 or len(relative.parts[0]) != 1:
        raise PermissionError(f"{folder} resolves outside the Windows drives; Rocko never copies from it")
    resolved = copy_folder(relative.parts[0].upper() + ":\\" + "\\".join(relative.parts[1:]))
    for path in (real, *real.parents):
        if path == _WINDOWS_MOUNT:
            break
        if (path / "src" / "agent_rocko").is_dir():
            raise PermissionError(f"{folder} is inside an Agent Rocko folder; copy AR's own files without root")
    if not real.is_dir():
        raise ValueError(f"{folder} was not found")
    return resolved, real


def allow_copy_folder(authority: WorkspaceExperimentAuthority, value: Any, *, actor_id: str,
                      command_id: str) -> dict[str, Any]:
    """Source181: add one checked folder to the person's list. Runs only after their approval of this exact call."""
    from .harness_settings import MAX_COPY_FOLDERS, HarnessSettingsStore, copy_folder
    folder = copy_folder(value)
    store = HarnessSettingsStore(authority.database_path.parents[1])
    current = store.snapshot()
    listed = list(current["settings"].get("copy_from_folders", []))
    added = folder.lower() not in {item.lower() for item in listed}
    resolved = None  # Already listed: nothing to save; each capture resolves the folder again.
    if added:
        resolved, _ = _resolve_folder(folder)  # Refuse a link into AppData or an AR tree before anything is saved.
        if len(listed) >= MAX_COPY_FOLDERS:
            raise ValueError(f"Folders Rocko may copy from is full ({MAX_COPY_FOLDERS}); the person removes one in "
                             "Connections first")
        saved = store.save({**current["settings"], "copy_from_folders": [*listed, folder]},
                           expected_revision=current["revision"], command_id=command_id, actor_id=actor_id)
        # set1 (S1): the save's own row, as on the settings route; command_id here is the request's own id.
        from .harness_settings_saved import saved_row
        saved_row({"request_id": command_id}, current, saved)
        listed = saved["settings"]["copy_from_folders"]
    return {"folder": folder, "resolved": resolved, "added": added, "copy_from_folders": listed}


_CHOICE_SCAN_ENTRIES = 20000  # How much of a too-big folder the refusal counts, so it stays quick on a cold disk.
_CHOICES_SHOWN = 40


def folder_choices(root: Path) -> str:
    """Source179 (auditor 060800): the top level of a listed folder with file counts and sizes, an agent's
    exclusions applied, so a too-big whole-folder copy costs one more call, not guessing."""
    from .workspace_experiments import _AGENT_SKIPPED_DIRECTORY_NAMES, _EXCLUDED_DIRECTORY_NAMES, _looks_secret
    skipped = _EXCLUDED_DIRECTORY_NAMES | _AGENT_SKIPPED_DIRECTORY_NAMES
    budget, rows = _CHOICE_SCAN_ENTRIES, []
    for entry in sorted(os.scandir(root), key=lambda item: item.name.lower()):
        if entry.is_symlink() or entry.name in skipped or (entry.is_file() and _looks_secret(entry.name)):
            continue
        if entry.is_file():
            rows.append(f"{entry.name} ({entry.stat().st_size // 1024 + 1} KB)")
            continue
        if not entry.is_dir():
            continue
        files = size = 0
        for directory, names, filenames in os.walk(entry.path):
            names[:] = [name for name in names if name not in skipped]
            for name in filenames:
                if budget <= 0:
                    break
                budget -= 1
                if _looks_secret(name):
                    continue
                files += 1
                try:
                    size += os.lstat(os.path.join(directory, name)).st_size
                except OSError:
                    pass
            if budget <= 0:
                break
        rows.append(f"{entry.name}/ ({files}{'+' if budget <= 0 else ''} files, {size // (1024 * 1024) + 1} MB)")
    more = f"; and {len(rows) - _CHOICES_SHOWN} more" if len(rows) > _CHOICES_SHOWN else ""
    return "; ".join(rows[:_CHOICES_SHOWN]) + more


def capture_from_folder(source: WorkspaceExperimentAuthority, folder: str, selected_paths: Sequence[str], *,
                        created_by: str, cancel_check=None) -> dict[str, Any]:
    """Source179: capture from a listed folder; a whole folder over the bounds is refused with its top level."""
    started = time.monotonic()
    try:
        captured = source.capture_checkpoint(selected_paths, created_by=created_by, cancel_check=cancel_check)
    except ValueError as error:
        whole = all(str(path).replace("\\", "/").strip("/") == "." for path in selected_paths)
        if not whole or "bound" not in str(error):
            raise
        raise ValueError(f"{folder} is too big to copy whole ({error}; at most 512 files and 64 MiB). Name the paths "
                         f"you need, up to 64, relative to it. Its top level: {folder_choices(source.workspace_root)}"
                         ) from None
    return {**captured, "root": folder, "capture_seconds": round(time.monotonic() - started, 2)}


def _fields(payload: Mapping[str, Any], expected: set[str]) -> None:
    # A stray `limit` on a read that doesn't page changes nothing, so it isn't worth a round.
    if not isinstance(payload, Mapping) or set(payload) - {"limit"} != expected - {"limit"}:
        raise ValueError("request fields are invalid")


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be nonempty text")
    return value


def _paths(value: Any) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError("selected_paths must be an array")
    return tuple(value)


def _limit(value: Any) -> int:
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError as exc:
            raise ValueError("limit must be an integer") from exc
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_WORKSPACE_PAGE:
        raise ValueError("limit is outside the workspace page bound")
    return value


def _translate(error: BaseException) -> ApplicationServiceError:
    if isinstance(error, (ProductArtifactCancellationError, WorkspaceExperimentCancellationError)):
        return ApplicationServiceError("capability.cancelled", "Workspace artifact capture cancelled", status=409)
    if isinstance(error, KeyError):
        # Source148: a KeyError's str() quotes its message.
        text = error.args[0] if len(error.args) == 1 and isinstance(error.args[0], str) else str(error)
        return ApplicationServiceError("workspaces.not_found", text, status=404)
    if isinstance(error, PermissionError):
        return ApplicationServiceError("workspaces.forbidden", str(error), status=403)
    if isinstance(error, (WorkspaceExperimentConflict, ProductArtifactConflict)):
        return ApplicationServiceError("workspaces.conflict", str(error), status=409)
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError("workspaces.invalid_request", str(error), status=400)
    if isinstance(error, (WorkspaceExperimentIntegrityError, ProductArtifactIntegrityError, sqlite3.Error, OSError)):
        return ApplicationServiceError(
            "workspaces.integrity_failed",
            "Managed workspace experiment state could not be safely processed",
            status=500,
        )
    return ApplicationServiceError(
        "workspaces.internal_failure", "Managed workspace experiment processing failed", status=500
    )


_WORKSPACE_STORE_UNAVAILABLE_REASON = (
    "The saved workspace experiment store could not be opened at start; workspace "
    "experiments are unavailable until the store is repaired or removed"
)


def _workspace_store_unavailable() -> ApplicationServiceError:
    return ApplicationServiceError(
        "workspaces.store_unavailable", _WORKSPACE_STORE_UNAVAILABLE_REASON, status=503
    )


def build_workspace_experiment_application_service_bindings(
    authority: WorkspaceExperimentAuthority | None, *, fabric=None, native_runner=None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Bind workspace experiment reads and changes.

    authority is None when the saved workspace experiment store could not be
    opened at start (open_workspace_experiment_authority): both capabilities
    then report unavailable and their handlers fail closed with
    workspaces.store_unavailable (HTTP 503).
    """
    if authority is not None and not isinstance(authority, WorkspaceExperimentAuthority):
        raise TypeError("authority must be WorkspaceExperimentAuthority or null")

    def owns_staged_receipt(actor, ident, receipt=None):
        # A creator must be able to recover its own interrupted preparation.
        # Once bound, the live session grants take precedence over authorship.
        from .workspace_materialization import read_experiment
        if receipt is None:
            receipt = read_experiment(authority, ident)
        if receipt.get('created_by') != actor:
            return False
        connection = authority._connect()
        try:
            return connection.execute(
                'SELECT 1 FROM workspace_session_bindings WHERE experiment_id=?',
                (ident,)).fetchone() is None
        finally:
            connection.close()

    def read(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if authority is None:
            raise _workspace_store_unavailable()
        try:
            action = payload.get("action")
            supported_read_actions = [
                "capabilities",
                "checkpoint_compare",
                "experiment",
                "experiment_baseline_file",
                "experiment_changes",
                "experiment_cleanup_review",
                "experiment_compare",
                "experiment_file",
                "experiment_files",
                "experiment_release_review",
                "experiment_run_result",
                "experiment_runs",
                "experiments",
                "integrity",
                "list",
                "promotion_compare",
                "promotion_review",
                "snapshot",
                *([] if fabric is None else [NODES_ACTION]),
            ]
            actor = context.principal.principal_id
            if actor.startswith('capsule/'):
                if fabric is None:
                    raise PermissionError('Agent workspace reads require their session authority')
                caller = actor.removeprefix('capsule/')
                fabric._retained_capsule(caller)
                if action == "capabilities":
                    _fields(payload, {"action"})
                    return {"actions": supported_read_actions}
                from .workspace_commands import _binding
                if action == 'experiments':
                    _fields(payload, {'action'})
                    from .workspace_materialization import list_experiments
                    inventory = list_experiments(authority)
                    visible = {}
                    for group in ('experiments', 'pending_experiments'):
                        visible[group] = []
                        for row in inventory[group]:
                            if owns_staged_receipt(actor, row['experiment_id'], row):
                                visible[group].append(row)
                                continue
                            try:
                                _binding(authority, fabric, row['experiment_id'], actor)
                            except (PermissionError, WorkspaceExperimentConflict):
                                continue
                            visible[group].append(row)
                    return {**visible, 'limit': inventory['limit']}
                if 'experiment_id' in payload:
                    # Metadata/comparison/cleanup reads must obey the same
                    # project boundary as exact file and command-log reads.
                    if not (action == 'experiment' and owns_staged_receipt(
                            actor, payload['experiment_id'])):
                        _binding(authority, fabric, payload['experiment_id'], actor)
                elif fabric.capsule_workspace_root(caller) != authority.workspace_root:
                    raise PermissionError('This agent can read assigned project files and results, not the application-wide snapshot catalog. Use its experiment_id.')
            if action == "capabilities":
                _fields(payload, {"action"})
                return {"actions": supported_read_actions}
            if action == 'experiment_files':
                from .workspace_file_listing import list_files
                optional = {'directory', 'after_path', 'limit'} & set(payload)
                _fields(payload, {'action', 'experiment_id'} | optional)
                options = {key: payload[key] for key in optional}
                if 'limit' in options:
                    options['limit'] = _limit(options['limit'])
                return list_files(authority, fabric, payload['experiment_id'],
                                  principal_id=context.principal.principal_id,
                                  cancel_check=context.cancelled, **options)
            if action == 'experiment_baseline_file':
                from .workspace_commands import baseline_file
                optional = {'start_line', 'line_count'} & set(payload)
                _fields(payload, {'action', 'experiment_id', 'path'} | optional)
                return baseline_file(authority, fabric, payload['experiment_id'], payload['path'],
                    principal_id=context.principal.principal_id, cancel_check=context.cancelled,
                    **{key:int(payload[key]) if isinstance(payload[key], str) and payload[key].isdecimal()
                       else payload[key] for key in optional})
            if action == 'experiment_changes':
                from .workspace_commands import compare_changes
                _fields(payload, {'action', 'experiment_id'})
                return compare_changes(authority, fabric, payload['experiment_id'],
                    principal_id=context.principal.principal_id, cancel_check=context.cancelled)
            if action == 'experiment_file':
                from .workspace_file_edits import read_file
                optional={'start_line','line_count','find_text'} & set(payload)
                pages = optional & {'start_line','line_count'}
                if (pages and pages != {'start_line','line_count'}) or ('find_text' in optional and pages != {'start_line','line_count'}):
                    raise ValueError('Provide both start_line and line_count; find_text also requires this exact page range')
                _fields(payload, {'action','experiment_id','path'} | optional)
                if 'find_text' in optional and not isinstance(payload['find_text'], str):
                    raise ValueError('find_text must be literal text')
                def line_number(key):
                    value=payload[key]
                    return int(value) if key != 'find_text' and isinstance(value,str) and value.isdecimal() else value
                return read_file(authority, fabric, payload['experiment_id'], payload['path'],
                                 principal_id=context.principal.principal_id, cancel_check=context.cancelled,
                                 **{key:line_number(key) for key in optional})
            if action == 'experiment_runs':
                from .workspace_commands import command_history
                _fields(payload, {'action', 'experiment_id'})
                return command_history(authority, fabric, payload['experiment_id'],
                                       principal_id=context.principal.principal_id)
            if action == 'experiment_run_result':
                from .workspace_commands import command_result
                _fields(payload, {'action', 'experiment_id', 'run_id'})
                return command_result(authority, fabric, payload['experiment_id'], payload['run_id'],
                                      principal_id=context.principal.principal_id)
            if action == 'experiment_release_review':
                from .workspace_session_release import release_session_workspace
                _fields(payload, {'action', 'experiment_id'})
                return release_session_workspace(authority, fabric, payload['experiment_id'],
                    principal_id=context.principal.principal_id, cancel_check=context.cancelled)
            if action == 'experiment_cleanup_review':
                from .workspace_materialization import experiment_cleanup_review
                _fields(payload, {'action', 'experiment_id', 'pending'})
                pending = payload['pending']
                if isinstance(pending, str) and pending in {'true', 'false'}:
                    pending = pending == 'true'
                return experiment_cleanup_review(authority,
                    _text(payload['experiment_id'], 'experiment_id'),
                    pending=pending, cancel_check=context.cancelled, native_runner=native_runner)
            if action == 'experiments':
                from .workspace_materialization import list_experiments
                _fields(payload, {'action'})
                return list_experiments(authority)
            if action in {'experiment', 'experiment_compare'}:
                from .workspace_materialization import read_experiment, experiment_root
                _fields(payload, {'action', 'experiment_id'})
                ident = _text(payload['experiment_id'], 'experiment_id')
                receipt = read_experiment(authority, ident)
                if action == 'experiment':
                    return receipt
                with _copy_lease(fabric, ident, context.cancelled):
                    branch = WorkspaceExperimentAuthority(authority.database_path,
                        workspace_root=experiment_root(authority, ident), artifact_store=authority.artifact_store)
                    checkpoint_id = receipt['checkpoint_id']
                    if receipt.get('file_modes') != 'owner_read_write_preserve_execute':
                        comparison = branch.compare_checkpoint(checkpoint_id, cancel_check=context.cancelled)
                    else:
                        from .workspace_experiments import _agent_capture

                        checkpoint = branch.get_snapshot(checkpoint_id)
                        if checkpoint['snapshot_kind'] != 'checkpoint':
                            raise ValueError('comparison source must be a checkpoint')
                        # Compare permissions against the mode used to restore the copy.
                        baseline = [
                            {**row, 'mode': 0o666 if os.name == 'nt' else 0o600 | (row['mode'] & 0o111)}
                            for row in checkpoint['files']
                        ]
                        files, _ = branch._scan(
                            tuple(checkpoint['selected_paths']), store_artifacts=False, owner_id=None,
                            cancel_check=context.cancelled, agent=_agent_capture(checkpoint['created_by']),
                            compare=bool(baseline),
                        )
                        branch.require_deleted_means_gone(baseline, files)
                        comparison = branch._comparison({**checkpoint, 'files': baseline}, files,
                                                        observed_snapshot_id=None)
                return {'experiment_id': ident, 'comparison': comparison}
            if action == "list":
                if not set(payload) <= {"action", "after_snapshot_id", "limit"}:
                    raise ValueError("request fields are invalid")
                after = payload.get("after_snapshot_id")
                if after is not None:
                    after = _text(after, "after_snapshot_id")
                return authority.list_snapshots(
                    after_snapshot_id=after,
                    limit=_limit(payload.get("limit", 50)),
                )
            if action == "snapshot":
                _fields(payload, {"action", "snapshot_id"})
                return authority.get_snapshot(_text(payload["snapshot_id"], "snapshot_id"))
            if action == "checkpoint_compare":
                _fields(payload, {"action", "checkpoint_id"})
                return authority.compare_checkpoint(
                    _text(payload["checkpoint_id"], "checkpoint_id"),
                    cancel_check=context.cancelled,
                )
            if action == "promotion_compare":
                _fields(payload, {"action", "checkpoint_id", "candidate_id"})
                return authority.compare_snapshots(
                    _text(payload["checkpoint_id"], "checkpoint_id"),
                    _text(payload["candidate_id"], "candidate_id"),
                )
            if action == "promotion_review":
                _fields(payload, {"action", "review_id"})
                return authority.get_review(_text(payload["review_id"], "review_id"))
            if action == "integrity":
                _fields(payload, {"action"})
                return authority.integrity_check()
            if action == NODES_ACTION and fabric is not None:
                _fields(payload, {'action', 'experiment_id', 'query'} | ({'exact'} & set(payload)))
                _text(payload['experiment_id'], 'experiment_id')
                return image_nodes_for(fabric, context, payload)
            raise ValueError(
                "workspace read action is unsupported. Supported actions: "
                + ", ".join(supported_read_actions)
            )
        except ApplicationServiceError:
            raise
        except (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError):
            raise
        except Exception as exc:
            raise _translate(exc) from None

    def manage(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if authority is None:
            raise _workspace_store_unavailable()
        try:
            action = payload.get("action")
            if not isinstance(action, str) or (action not in WORKSPACE_MANAGE_ACTIONS
                                               and action not in {FOLDER_ALLOW_ACTION, PATCH_ACTION, IMAGE_ACTION}
                                               and action not in WRITE_BACK_ACTIONS):
                raise ValueError("workspace manage action is unsupported")
            actor = context.principal.principal_id
            if fabric is not None and actor.startswith('capsule/'):
                caller_id = actor.removeprefix('capsule/')
                caller_root = fabric.capsule_workspace_root(caller_id)
                if caller_root != authority.workspace_root:
                    from .workspace_materialization import experiment_root
                    from .workspace_session_bindings import capsule_workspace_reference
                    unbound_external = (
                        (action == FOLDER_ALLOW_ACTION or (action == 'checkpoint_capture' and 'root' in payload))
                        and capsule_workspace_reference(fabric, caller_id) is None
                        and fabric._retained_capsule(caller_id).capsule_kind in {'master', 'master_orchestrator', 'sub_orchestrator'}
                    )
                    if not unbound_external and (
                            action not in {IMAGE_ACTION, 'experiment_run', 'experiment_run_remove', 'experiment_file_write', 'experiment_file_replace', 'experiment_file_append'}
                            or caller_root != experiment_root(authority, payload.get('experiment_id'))):
                        raise PermissionError('This conversation can work only in its own workspace copy; source management is separate')
            if action == 'experiment_file_write':
                from .workspace_file_edits import write_file
                _fields(payload, {'action','experiment_id','path','expected_sha256','content'})
                return write_file(authority, fabric, payload['experiment_id'], payload['path'],
                                  principal_id=actor, expected_sha256=payload['expected_sha256'],
                                  content=payload['content'], cancel_check=context.cancelled)
            if action == IMAGE_ACTION:
                _fields(payload, {'action', 'experiment_id', 'plan', 'path'})
                _text(payload['experiment_id'], 'experiment_id')
                return image_generate_for(authority, fabric, context, payload)
            if action == 'experiment_file_append':
                from .workspace_file_edits import append_text
                _fields(payload, {'action','experiment_id','path','expected_sha256','content'})
                return append_text(authority, fabric, payload['experiment_id'], payload['path'],
                    principal_id=actor, expected_sha256=payload['expected_sha256'],
                    content=payload['content'], cancel_check=context.cancelled)
            if action == 'experiment_file_replace':
                from .workspace_file_edits import replace_text
                _fields(payload, {'action','experiment_id','path','expected_sha256','find','replacement'})
                return replace_text(authority, fabric, payload['experiment_id'], payload['path'],
                    principal_id=actor,expected_sha256=payload['expected_sha256'],find=payload['find'],
                    replacement=payload['replacement'],cancel_check=context.cancelled)
            if action == 'experiment_run':
                from .workspace_commands import run_command
                _fields(payload, {'action','experiment_id','run_id','runtime','arguments','timeout_seconds'})
                return run_command(authority, fabric, native_runner, context,
                                   **{key:value for key,value in payload.items() if key != 'action'})
            if action == 'experiment_run_remove':
                from .workspace_commands import remove_command
                _fields(payload, {'action','experiment_id','run_id','record_sha256'})
                return remove_command(authority, fabric, native_runner, payload['experiment_id'],payload['run_id'],
                                      principal_id=actor, record_sha256=payload['record_sha256'])
            if action == 'experiment_release':
                from .workspace_session_release import release_session_workspace
                _fields(payload, {'action', 'experiment_id', 'review_sha256'})
                return release_session_workspace(authority, fabric, payload['experiment_id'],
                    principal_id=actor, review_sha256=payload['review_sha256'], cancel_check=context.cancelled)
            if action == 'experiment_remove':
                from .workspace_materialization import remove_experiment
                _fields(payload, {'action', 'experiment_id', 'pending', 'review_sha256'})
                return remove_experiment(authority,
                    _text(payload['experiment_id'], 'experiment_id'),
                    pending=payload['pending'],
                    review_sha256=_text(payload['review_sha256'], 'review_sha256'),
                    cancel_check=context.cancelled, native_runner=native_runner)
            if action == 'experiment_materialize':
                from .workspace_materialization import materialize_checkpoint
                _fields(payload, {'action', 'checkpoint_id', 'experiment_id'})
                return materialize_checkpoint(authority,
                    _text(payload['checkpoint_id'], 'checkpoint_id'),
                    experiment_id=_text(payload['experiment_id'], 'experiment_id'),
                    created_by=actor, cancel_check=context.cancelled)
            if action in WRITE_BACK_ACTIONS:
                return write_back_for(authority, fabric, action, payload, actor_id=actor,
                                      cancel_check=context.cancelled)
            if action == PATCH_ACTION:
                _fields(payload, {"action", "capsule_id"})
                return project_patch_for(authority, fabric, payload["capsule_id"], actor_id=actor,
                                         cancel_check=context.cancelled)
            if action == FOLDER_ALLOW_ACTION:
                _fields(payload, {"action", "folder"})
                return allow_copy_folder(authority, payload["folder"], actor_id=actor,
                                         command_id=context.request_id)
            if action == "checkpoint_capture" and "root" in payload:
                # Source179: a folder the person listed; read-only, an agent's filters apply.
                _fields(payload, {"action", "selected_paths", "root"})
                folder, source = copy_folder_authority(authority, payload["root"])
                return capture_from_folder(source, folder, _paths(payload["selected_paths"]), created_by=actor,
                                           cancel_check=context.cancelled)
            if action == "checkpoint_capture":
                _fields(payload, {"action", "selected_paths"})
                return authority.capture_checkpoint(
                    _paths(payload["selected_paths"]),
                    created_by=actor,
                    cancel_check=context.cancelled,
                )
            if action == "promotion_prepare":
                _fields(payload, {"action", "checkpoint_id"})
                return authority.prepare_promotion(
                    _text(payload["checkpoint_id"], "checkpoint_id"),
                    created_by=actor,
                    cancel_check=context.cancelled,
                )
            if action == "promotion_review":
                _fields(
                    payload,
                    {
                        "action",
                        "candidate_id",
                        "expected_candidate_sha256",
                        "expected_comparison_sha256",
                        "review_id",
                        "decision",
                        "reason",
                    },
                )
                return authority.review_promotion(
                    _text(payload["candidate_id"], "candidate_id"),
                    expected_candidate_sha256=_text(
                        payload["expected_candidate_sha256"], "expected_candidate_sha256"
                    ),
                    expected_comparison_sha256=_text(
                        payload["expected_comparison_sha256"], "expected_comparison_sha256"
                    ),
                    review_id=_text(payload["review_id"], "review_id"),
                    reviewer_id=actor,
                    decision=_text(payload["decision"], "decision"),
                    reason=_text(payload["reason"], "reason"),
                )
            raise ValueError("workspace manage action is unsupported")
        except ApplicationServiceError:
            raise
        except (KeyboardInterrupt, SystemExit, GeneratorExit, MemoryError):
            raise
        except Exception as exc:
            raise _translate(exc) from None

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        if authority is None:
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "degraded",
                "blocked",
                False,
                reason=_WORKSPACE_STORE_UNAVAILABLE_REASON,
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "verified",
            True,
            reason=(
                "Bounded content-addressed workspace checkpoints, comparisons, and "
                "independent review are composed; apply remains a separate authority"
            ),
        )

    return (
        ApplicationServiceBinding("workspaces.read", read, lambda: status("workspaces.read")),
        ApplicationServiceBinding(
            "workspaces.manage", manage, lambda: status("workspaces.manage")
        ),
    )


__all__ = ["build_workspace_experiment_application_service_bindings"]
