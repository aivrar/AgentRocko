"""Road line 5 (step 5a): Rocko's chat turn on its CLI's own tools.

When the setting "Rocko uses its CLI's own tools" is on, the chat is in Full auto now (the request's grant, not revoked,
not expired) and its route is a Claude login (the Claude SDK), the turn runs as one Claude session in AR's job sandbox:
- Claude's own Read, Glob and Grep, read-only over what AR's own read tool lets this chat read and nothing wider: a
  bound chat's one project copy, an unbound chat's private workspace, or, for the master chat on AR's product source,
  only its src and config folders, and only when neither AR's state nor its logs sit inside them (no shell, no
  writes, no web); each secret-looking file there (the copy-in's own looks_secret) reads as empty;
- AR's chat tools through line 4's bridge to this turn's ChatToolServer (chat_tool_server.py), every call through
  AR's executor as the chat's capsule, within the request's own tool call limit;
- AR's own tool loop is off for that turn; the job's progress watch and time limits cover the process.
In every other case `own_tools_turn` returns None and the turn runs exactly as before: no such view, a folder that is
not a plain folder, more entries than the scan looks at, or a scan that fails.
5afix1: the master chat's src is never bound where it lies (installed, it is under /mnt/, which the job sandbox refuses
as a copy): the turn starts in a read-only snapshot of it in AR's state (SOURCE_VIEW), made once per AR process and
replaced by the next process's; config is bound read-only at its own path as before. The view is put through the real
JobSandbox check before the turn. A view that cannot be made (none, a failed scan, the snapshot failing, the sandbox
refusing it) never fails the chat: the turn runs on AR's own loop, with one row (FALLBACK_ROW, a fixed reason token).
The calls that ran are kept in the turn's AR-private record. A CLI that fails after a call ran ends the turn with a
plain reply naming those calls, so no other route runs the turn blind; with no call run, the failure goes on as any
failed turn. A turn cut by a restart is closed by the person's Stop (orchestrator_fabric.cancel_chat); its closing
note then names the calls that ran (`cut_turn_note`). A rerun of a cut turn is refused today, so none is attempted.
Not in this step: Codex and Grok, cards held open inside a CLI's tool call, resuming the CLI's session.
"""
from __future__ import annotations

import os
import shutil
import stat
import threading
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from .log_failure_note import note_failure
from .model_provider import ModelExecutionCancelled, ModelExecutionResult, ModelProviderError

SETTING = "rocko_cli_own_tools"
ROW = "orchestrator.chat.own_tools_turn"
OWN_TOOLS_PROVIDERS = ("claude-sdk",)  # Codex after the proof; Grok not now.
SCAN_ENTRIES = 20_000  # Entries the secret scan looks at; a bigger folder runs the turn as today.
SCAN_SECONDS = 5.0
MAX_HIDDEN = 500  # Secret-looking files hidden from one turn; more runs the turn as today.
# 5afix1: the master chat's snapshot of AR's src, at <state>/SOURCE_VIEW/<this process's token>. Measured once in the
# distro: src/agent_rocko is 805 files, 24 MB, about 6 s to copy from /mnt/e (so once per process, never per turn).
SOURCE_VIEW = "own-tools-source"
SOURCE_MAX_BYTES = 256 * 1024 * 1024  # A bigger src runs the turn on AR's own loop (source_copy_failed).
_SOURCE_TOKEN = uuid.uuid4().hex[:16]  # This process's snapshot; another process's is removed when this one is made.
_SOURCE_LOCK = threading.Lock()
FALLBACK_ROW = "orchestrator.chat.own_tools_fallback"
FALLBACKS = ("no_view", "secret_scan", "source_copy_failed", "view_refused", "turn_setup_failed")
TURN_PREFIX = "t-"  # A turn's run folder: "t-" and 14 hex characters.
DONE_NAME = "done-{}.json"
CUT_ROW = "A turn cut off by a restart was closed; {count} recorded step(s) had run (named in details)."
CUT_SHORT = ("This turn was cut short: the Claude session ended before it could answer ({code}). These steps had "
             "already run and are recorded:\n{steps}\nNothing else was done. Ask again to continue from here.")


@dataclass(frozen=True)
class OwnToolsTurnOutcome:
    final_result: ModelExecutionResult


@dataclass(frozen=True)
class _Turn:
    cli: object
    folder: Path  # The folder the CLI starts in (bound read-only at its own path).
    extra: tuple  # More folders, each read-only at its own path (the master chat's config).
    seen_as: str  # What the turn sees, in plain words, for its prompt.
    hidden: tuple


def _setting_on(cli) -> bool:
    from .cli_job_fabric import _settings
    return _settings(cli).get(SETTING) is True


def _full_auto(fabric, capsule, request_id) -> bool:
    """Whether this request's turn is in Full auto now, by the checks the authority's own authorize makes for a
    person's turn: a Full auto grant for this request, not revoked, and not expired. A turn that is not a person's
    message (a workflow's notice) has no grant of its own and runs as before."""
    authority = getattr(fabric, "task_execution_authority", None)
    if authority is None:
        return False
    try:
        from .task_execution_authorization import _REVOKE, grant_expiry
        rows = authority._records(capsule, request_id)
        if not rows or rows[0].payload["options"]["mode"] != "full_auto":
            return False
        if any(row.event_type == _REVOKE for row in rows):
            return False
        value, now = rows[0].payload, time.time_ns()
        return value["granted_at_ns"] <= now < grant_expiry(value, None)
    except Exception as noted:
        note_failure("chat_native_turn.full_auto_read_failed",
                     "The chat request's Full auto grant could not be read; the turn ran on AR's own tool loop.",
                     component="chat_native_turn", error=noted, code="full_auto_unreadable",
                     correlation={"request_id": request_id})
        return False


def _plain_folder(root) -> Path | None:
    """`root` when it is a plain folder (never a link, no link above it), else None."""
    try:
        folder = Path(root).absolute()
        return folder if stat.S_ISDIR(os.lstat(folder).st_mode) and folder.resolve() == folder else None
    except (OSError, RuntimeError, ValueError):
        return None


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def _view(fabric, capsule_id):
    """(folder, extra folders, plain words) the turn may read: what the mediated read tool would let this chat read
    (workspace_session_bindings._capsule_workspace) and nothing wider, or a FALLBACKS token. 5afix1: the master chat
    starts in a snapshot of AR's src (_source_snapshot), never in the installed src itself."""
    from .workspace_session_bindings import _capsule_workspace_binding, bound_workspace_root, reads_product_source
    try:
        binding = _capsule_workspace_binding(fabric, capsule_id)
        if binding is not None:
            folder = _plain_folder(bound_workspace_root(fabric.workspace_experiments, binding))
            return "no_view" if folder is None else (folder, (), "this chat's project copy")
        if not reads_product_source(fabric._retained_capsule(capsule_id)):
            from .session_isolation import private_workspace
            folder = _plain_folder(private_workspace(fabric, capsule_id))
            return "no_view" if folder is None else (folder, (), "this chat's own workspace")
        source = Path(fabric.source_root)
        folders = [_plain_folder(source / name) for name in ("src", "config")]
        if None in folders:
            return "no_view"
        private = [Path(fabric.state_root).resolve(), Path(fabric.operation_log.log_root).resolve()]
        if any(_inside(root, folder) or _inside(folder, root) for root in private for folder in folders):
            return "no_view"  # AR's state or logs inside the source (source mode): no view.
        snapshot = _source_snapshot(fabric, folders[0])
        if snapshot is None:
            return "source_copy_failed"
        return snapshot, (folders[1],), "Agent Rocko's own source (its src and config folders)"
    except Exception:
        return "no_view"


def _source_snapshot(fabric, src: Path) -> Path | None:
    """5afix1: this process's read-only snapshot of AR's src in AR's state, made on the first master turn that needs
    it (into a partial folder, then renamed: the folder exists only complete) and kept for the process. Caches are
    left out, links are not followed, and secret-looking files are not copied. Another process's snapshot goes when
    this one is made. None when it cannot be made or src is past SOURCE_MAX_BYTES."""
    root = Path(fabric.state_root) / SOURCE_VIEW
    target = root / _SOURCE_TOKEN
    with _SOURCE_LOCK:
        if _plain_folder(target) is not None:
            return target
        partial = root / f".{_SOURCE_TOKEN}.partial"
        try:
            root.mkdir(mode=0o700, exist_ok=True)
            if not stat.S_ISDIR(os.lstat(root).st_mode):
                return None  # Fix round 1 (2): a link at the root is not AR's folder: nothing is removed through it.
        except Exception:
            return None
        try:
            for old in os.scandir(root):  # Earlier processes' snapshots and any partial copy.
                if old.name != _SOURCE_TOKEN:
                    _remove(Path(old.path))
            _copy_source(src, partial)
            os.replace(partial, target)
            return target
        except Exception:
            _remove(partial)
            return None


def _copy_source(src: Path, target: Path) -> None:
    from .workspace_experiments import _looks_secret
    total, pending = 0, [(src, target)]
    target.mkdir(mode=0o700)
    while pending:
        source, copy = pending.pop()
        with os.scandir(source) as listing:
            for entry in listing:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name != "__pycache__":
                        (copy / entry.name).mkdir(mode=0o700)
                        pending.append((Path(entry.path), copy / entry.name))
                elif entry.is_file(follow_symlinks=False) and not _looks_secret(entry.name):
                    total += entry.stat(follow_symlinks=False).st_size
                    if total > SOURCE_MAX_BYTES:
                        raise ValueError("AR's src is larger than its snapshot's bound")
                    shutil.copyfile(entry.path, copy / entry.name, follow_symlinks=False)


def _remove(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _fallback(fabric, capsule_id, request_id, reason) -> None:
    """5afix1: the turn runs on AR's own loop because its view could not be made; one row, a fixed token."""
    try:
        fabric.operation_log.emit(
            level="WARNING", event_type=FALLBACK_ROW, component="orchestrator.chat",
            message="Rocko's turn ran on AR's own loop: its CLI's own tools had no view it could read.",
            correlation={"capsule_id": capsule_id, "request_id": request_id},
            details={"reason": reason if reason in FALLBACKS else "no_view"}, outcome="fallback", durable=True)
    except Exception:  # A row is advisory: it never stops the turn.
        pass


def secret_files(folder: Path, *, entries: int = SCAN_ENTRIES, seconds: float = SCAN_SECONDS) -> tuple | None:
    """The regular files in `folder` with secret-looking names (the copy-in's own rule), or None when the scan looks
    at more than `entries` entries, runs past `seconds`, finds more than MAX_HIDDEN, or fails. Links are not followed."""
    from .workspace_experiments import _looks_secret
    found, pending, seen, ends = [], [folder], 0, time.monotonic() + seconds
    try:
        while pending:
            with os.scandir(pending.pop()) as listing:
                for entry in listing:
                    seen += 1
                    if seen > entries or time.monotonic() > ends:
                        return None
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False) and _looks_secret(entry.name):
                        found.append(Path(entry.path))
                        if len(found) > MAX_HIDDEN:
                            return None
    except OSError:
        return None
    return tuple(sorted(found))


def applies(fabric, capsule, request_id, provider) -> _Turn | None:
    """What this turn runs with on its CLI's own tools, or None when it runs as before."""
    from .cli_job_fabric import cli_route_executor
    from .cli_job_sandbox import JobSandbox
    cli, seen = None, 0
    while provider is not None and cli is None and seen < 4:  # A route wrapper (a backup's) holds the CLI route.
        cli, provider, seen = cli_route_executor(provider), getattr(provider, "_inner", None), seen + 1
    if cli is None or getattr(cli.adapter, "provider_name", None) not in OWN_TOOLS_PROVIDERS:
        return None
    try:
        if not _setting_on(cli) or not JobSandbox.available():
            return None
    except Exception as noted:
        note_failure("chat_native_turn.own_tools_check_failed",
                     "The CLI own-tools setting or the sandbox check could not be read; the turn ran on AR's own tool loop.",
                     component="chat_native_turn", error=noted, code="own_tools_check_failed",
                     correlation={"request_id": request_id})
        return None
    if not _full_auto(fabric, capsule, request_id):
        return None
    view = _view(fabric, capsule.capsule_id)
    if isinstance(view, str):
        _fallback(fabric, capsule.capsule_id, request_id, view)
        return None
    folder, extra, seen_as = view
    hidden = []
    for bound in (folder, *extra):  # The masking scan runs over exactly what is bound.
        found = secret_files(bound)
        if found is None:
            _fallback(fabric, capsule.capsule_id, request_id, "secret_scan")
            return None
        hidden.extend(found)
    if len(hidden) > MAX_HIDDEN:
        _fallback(fabric, capsule.capsule_id, request_id, "secret_scan")
        return None
    try:
        # 5afix1: the real sandbox's own checks on exactly this view, before the turn (they make nothing).
        JobSandbox(provider=cli.adapter.provider_name, copy=folder, job_root=turn_area(fabric, capsule.capsule_id),
                   read_only_copy=True, hidden_files=tuple(hidden), extra_read_only=extra)
    except (ValueError, OSError):
        _fallback(fabric, capsule.capsule_id, request_id, "view_refused")
        return None
    return _Turn(cli, folder, extra, seen_as, tuple(hidden))


def turn_prompt(request, turn: _Turn) -> str:
    """The chat request as one prompt: AR's own instructions and the conversation, then how this turn works and what
    it sees (the folders at the paths the sandbox shows them)."""
    parts, conversation = [], []
    for message in request.messages:
        content = message.content if isinstance(message.content, str) else str(message.content)
        if message.role == "system":
            parts.append(content)
        else:
            who = {"user": "Person", "assistant": "Rocko"}.get(message.role, message.role)
            conversation.append(f"{who}:\n{content}")
    where = " and ".join(str(path) for path in (turn.folder, *turn.extra))
    hidden = len(turn.hidden)
    secret = (f" {hidden} file(s) with secret-looking names read as empty to you;" if hidden else "")
    return ("<agent_rocko_instructions>\n" + "\n\n".join(parts) + "\n</agent_rocko_instructions>\n\n"
            "<conversation>\n" + "\n\n".join(conversation) + "\n</conversation>\n\n"
            "Answer the person's last message as Rocko. This turn you work with your own Read, Glob and Grep, which "
            f"see {turn.seen_as} ({where}) read-only and nothing else;{secret} and with Agent Rocko's tools (the "
            "ar "
            "server) for everything else: starting workflows, project copies, models and settings. A tool that is not "
            "listed is found with tool_catalog_page and read with tool_schema; it is then added. Your last message is "
            "the reply the person sees.")


def first_page(runner, request, cancellation=None):
    """The page AR's loop advertises on this request's first turn: the run's saved context policy and its task budget
    (made here as run() makes them, so the chat's backup and a later ordinary run of this request find them), then
    the same page call. Also returns the run's tool call limit."""
    from .mediated_context_rollover import POLICY_EVENT
    from .mediated_model_tools import _canonical_json, _sha256
    base = replace(request, tools=())
    base_sha = _sha256(_canonical_json(base.as_dict(), name="base model tool request"))
    version = runner._initialize_context_policy(base.request_id, base_sha)
    runner._load_task_budget(base.request_id, base_sha, cancellation)
    policy = runner._single_event(runner._events(base.request_id), POLICY_EVENT)
    saved = {} if policy is None else dict(policy.payload)
    limits = saved.get("run_limits") or {}
    limit = (limits["max_total_tool_calls"] if type(limits.get("max_total_tool_calls")) is int
             else runner.max_total_tool_calls)
    page = runner._turn_catalog(
        base, list(base.messages), set(), context_version=version,
        preferred_tool_ids=tuple(saved.get("preferred_tool_ids") or ()),
        ordered_tool_preferences=saved.get("ordered_tool_preferences") == 1,
        context_sized_tool_preferences=saved.get("context_sized_tool_preferences") == 1,
        completion_tool_page=saved.get("completion_tool_page") == 1,
        completion_tool_history=saved.get("completion_tool_history") == 1,
        recent_schema_page_bytes=saved.get("recent_schema_page_bytes", 24 * 1024),
        fit_leading_tool_schema=saved.get("fit_leading_tool_schema", 0),
        schema_lookup_choices=saved.get("schema_lookup_choices") in (1, 2),
        initial_self_inspection=saved.get("self_inspection_schema_version", 0) == 1,
        complete_research_tools=saved.get("public_research_complete_tools") == 1)
    return (*page, limit)


def _look_at_earlier_turns(area: Path, cli, current: Path) -> None:
    """The job path's later look (cli_job_fabric's recovery) over this area's earlier turn folders: a refreshed login
    copy goes back first; the private folders go, a home whose login could not go back stays; a folder with nothing
    private left goes with its records. Never raises."""
    from .cli_job_runner import PRIVATE_FOLDERS, installation_login_roots, login_back_after_restart
    try:
        earlier = [path for path in area.iterdir() if path.name.startswith(TURN_PREFIX) and path != current
                   and path.is_dir() and not path.is_symlink()]
    except OSError:
        return
    for folder in earlier:
        try:
            login = login_back_after_restart(cli.adapter.provider_name, folder,
                                             installation_login_roots(Path(cli.owner.root)))
            for name in PRIVATE_FOLDERS:
                if name == "home" and login == "failed":
                    continue  # Its refreshed login copy has not gone back yet.
                shutil.rmtree(folder / name, ignore_errors=True)
            _drop_if_settled(folder)
        except Exception:
            continue


def _close_orphaned_records(fabric, capsule_id: str, area: Path, current: Path) -> None:
    """A new turn of this chat starts only after its earlier ones closed, so another request's record left here is a
    cut turn's: its note goes in a row and the record goes. Never raises."""
    try:
        records = [path for path in area.glob(DONE_NAME.format("*")) if path != current and path.is_file()]
    except OSError:
        return
    for path in records:
        try:
            closed = _close_record(path)
            if closed is not None:
                fabric.operation_log.emit(
                    level="WARNING", event_type="orchestrator.chat.cut_turn_closed", component="orchestrator.chat",
                    message=CUT_ROW.format(count=len(closed["steps"])), correlation={"capsule_id": capsule_id},
                    details={"capsule_id": capsule_id, "record": path.name, "found_at": "next_turn",
                             "steps": closed["steps"]},
                    outcome="closed", durable=False)
        except Exception:
            continue


def _drop_if_settled(folder: Path) -> None:
    """The turn folder goes only when no private folder is left in it (a retained home keeps the whole folder)."""
    from .cli_job_fabric import _private_left
    if _private_left(folder):
        return
    shutil.rmtree(folder / "records", ignore_errors=True)
    try:
        os.rmdir(folder)
    except OSError:
        pass


def _answer_minutes(fabric) -> int:
    """5b: approve1's answer time (chat_approval_answer_minutes; unset or unreadable: its default)."""
    from .chat_approval_answer import DEFAULT_ANSWER_MINUTES, ApprovalAnswerSweep
    try:
        return ApprovalAnswerSweep(fabric)._limit_minutes()
    except Exception as noted:
        note_failure("chat_native_turn.answer_minutes_failed",
                     "The approval answer time could not be read; the default answer time was used.",
                     component="chat_native_turn", error=noted, code="answer_minutes_unreadable")
        return DEFAULT_ANSWER_MINUTES


# chat1 (C1): the kind of an own-tools turn's failure whose code the log's own reading has no kind for
# (log_failure.code_kind gives None: provider_unavailable is listed there as "say it from failure_kind", the others
# match no pattern). Declared on the row only when its reading would otherwise be "unknown".
_OWN_TOOLS_KINDS = {
    "provider_unavailable": "provider",  # The CLI's model connection retries ran out, the failure's own kind unknown.
    "cli_start_failed": "process", "cli_io_failed": "process", "cli_cleanup_failed": "process",
    "cli_identity_failed": "internal", "cli_sandbox_unavailable": "internal",
    "job_waiting_input": "clock",  # The CLI waited for an answer no one gives: the watch stopped it.
}


def _declared_failure(code, ended, row) -> dict:
    """chat1 (C1): {"failure": ...} declaring the kind of this row's failure when the log's reading has none (no words,
    no text); {} otherwise. Never raises."""
    try:
        from .log_failure import failure_fields, failure_of
        shape = {"event_type": ROW, "outcome": ended, "level": "WARNING"}
        # t1: the row read as before the exit facts were on it.
        block = failure_of({**shape, "details": {key: value for key, value in row.items() if key not in _EXIT_KEYS}})
        if block is None:
            return {}
        if block.get("kind") == "unknown":  # Declared as chat1 does; with no kind to declare, a real exit may say process.
            kind = _OWN_TOOLS_KINDS.get(code)
            return {} if kind is None else failure_fields(kind=kind, code=code)
        now = failure_of({**shape, "details": row})
        if now is not None and now.get("kind") != block["kind"]:  # t1 (R8): a kind already read stays that kind.
            return failure_fields(kind=block["kind"], code=code or block["code"])
        return {}
    except Exception:
        return {}


_EXIT_KEYS = ("returncode", "signal", "signal_from")  # t1: what cli_job_fabric.exit_facts gives.


def _process_exit(outcome) -> dict:
    """t1: how a failed turn's CLI process ended, as the job's own run rows say it (cli_job_fabric.exit_facts): the
    returncode, and the signal and how it was read when a signal ended it. {} with no outcome (the job raised) or no
    exit code. Integers and AR's own words only; never raises."""
    try:
        from .cli_job_fabric import exit_facts
        return {} if outcome is None else exit_facts(outcome.returncode)
    except Exception:
        return {}


def _counted_here(error, ended, row) -> None:
    """chat1 (C1): after the turn's row was written, the error it raises carries that row's counted failure (the
    failure_mark), so the chat's rows further out pass it on. Never raises."""
    try:
        from .failure_mark import written
        written(error, event_type=ROW, outcome=ended, details=row)
    except Exception:
        pass


def own_tools_turn(fabric, capsule, request_id, request, composition, *, cancellation=None, on_stream_event=None):
    """Run this chat turn on its CLI's own tools when it applies (an OwnToolsTurnOutcome), else None."""
    runner = composition.runner
    turn = applies(fabric, capsule, request_id, runner.provider)
    if turn is None:
        return None
    from .cli_job_fabric import _area_lock, _token
    # Fix round 1 (1): whatever fails before the CLI starts (here, or in _run before the job ran) runs the turn on
    # AR's own loop with one row (turn_setup_failed), never a failed chat.
    try:
        page_definitions, page_bindings, visibility, limit = first_page(runner, request, cancellation)
        area = turn_area(fabric, capsule.capsule_id)
        area.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = _area_lock(area)  # One own-tools turn of this chat at a time in this process, its look included.
    except ModelExecutionCancelled:
        raise
    except Exception:
        _fallback(fabric, capsule.capsule_id, request_id, "turn_setup_failed")
        return None
    with lock.lock:
        try:
            # A new folder per run, never over one; 16 characters like a job's, so its proxy socket fits Linux's limit.
            job_root = area / f"{TURN_PREFIX}{uuid.uuid4().hex[:14]}"
            _look_at_earlier_turns(area, turn.cli, job_root)
            done_path = area / DONE_NAME.format(_token(request_id))
            _close_orphaned_records(fabric, capsule.capsule_id, area, done_path)
            job_root.mkdir(mode=0o700)
        except Exception:
            _fallback(fabric, capsule.capsule_id, request_id, "turn_setup_failed")
            return None
        try:
            return _run(fabric, capsule, request_id, request, composition, turn, job_root,
                        done_path, (page_definitions, page_bindings), visibility, limit, cancellation,
                        on_stream_event)
        finally:
            _drop_if_settled(job_root)


def _run(fabric, capsule, request_id, request, composition, turn, job_root, done_path, page, visibility, limit,
         cancellation, on_stream_event=None):
    from .chat_tool_server import ChatToolServer, read_done
    from .cli_job_fabric import _job_settings, _result, _run_job
    from .cli_job_runner import run_cli_job
    from .owner_turn_record import unbacked_claim
    runner, cli, folder, hidden = composition.runner, turn.cli, turn.folder, turn.hidden
    settings = replace(_job_settings(cli), internet=False)
    servers = []

    def make(socket_path, copy, deadline):
        del copy
        # 5b: a card is held in the CLI's call for the page's Approve or Decline, at most approve1's answer time, the
        # job's end (`deadline`) and the turn's budget (read from the control).
        server = ChatToolServer(socket_path, capsule_id=capsule.capsule_id, request_id=request.request_id,
                                executor=composition.executor, routing_binding=runner.routing_binding,
                                workload=runner.workload, page=page, catalog=runner.catalog,
                                cancellation=cancellation, max_calls=limit, done_path=done_path,
                                control=composition.control, answer_seconds=60.0 * _answer_minutes(fabric),
                                ends_at=deadline, on_stream_event=on_stream_event,
                                record=lambda kind, row: fabric.operation_log.emit(
                                    level="INFO", event_type=kind, component="orchestrator.chat",
                                    message="An AR tool call from Rocko's turn on its CLI's own tools.",
                                    correlation={"capsule_id": capsule.capsule_id, "request_id": request_id,
                                                 # Slice 5 (c): ties the row to the tool executor's own rows.
                                                 **({"invocation_id": row["invocation_id"]}
                                                    if row.get("invocation_id") else {})},
                                    details=row, outcome=row.get("outcome"), durable=False))
        servers.append(server)
        return server

    started_ns, started = time.time_ns(), time.monotonic()
    earlier = read_done(done_path)  # Only a cut earlier run of this request leaves one; it stays for its close.
    prompt = turn_prompt(request, turn)
    outcome, failure = None, None
    try:
        outcome = _run_job(cli, lambda adapter, cancel: run_cli_job(
            adapter, copy=folder, prompt=prompt, job_root=job_root, settings=settings, cancellation=cancel,
            chat_tools=make, hidden_files=hidden, extra_read_only=turn.extra), cancellation)
    except ModelExecutionCancelled:
        raise
    except Exception as error:
        # Fix round 1 (1): the CLI never started (run_cli_job marks an error after the start `job_ran`) and no AR
        # tool call ran: nothing happened, so the turn runs on AR's own loop.
        if (not getattr(error, "job_ran", False) and not earlier
                and not (servers and servers[0].counts.get("calls"))):
            _fallback(fabric, capsule.capsule_id, request_id, "turn_setup_failed")
            return None
        if not isinstance(error, ModelProviderError):
            raise
        failure = error
    server = servers[0] if servers else None
    counts = dict(server.counts) if server is not None else {}
    done = server.done if server is not None else earlier
    ok = outcome is not None and outcome.ok
    code = None if ok else failure.code if failure is not None else outcome.code
    stopped = cancellation is not None and cancellation.is_set()
    context = (outcome.context if outcome is not None else None) or {}
    usage = context.get("usage") or {}
    # session_text is the whole reply. final_text is the last 20,000, for handoffs and job records.
    text = (outcome.session_text.strip() or "(Rocko's turn ended without a reply.)") if ok else ""
    claim = bool(ok and server is not None and unbacked_claim(text, server.turn_record,
                                                             getattr(runner, "work_state", None)))
    ended = "replied" if ok else "stopped" if stopped else "cut_short" if done else "failed"
    from .cli_job_watch import failure_fields
    # failfact1: why the model connection failed, from the job's watch (or the error the job raised).
    failure_facts = (((outcome.watch or {}).get("failure") if outcome is not None else None)
                     or getattr(failure, "failure_facts", None))
    row = {"provider": cli.adapter.provider_name, "ok": ok, "ended": ended, "code": code,
                 "stopped_by": None if outcome is None else outcome.stopped_by,
                 **failure_fields(failure_facts),
                 **({} if ok else _process_exit(outcome)),  # t1: how the CLI's process ended.
                 "seconds": round(time.monotonic() - started, 3),
                 "tools_listed": len(page[0]), "catalog_tools": visibility.get("catalog_tool_count"),
                 "call_limit": limit, "hidden_files": len(hidden), "earlier_calls": len(earlier),
                 "calls": counts.get("calls", 0), "succeeded": counts.get("succeeded", 0),
                 "failed": counts.get("failed", 0), "needs_card": counts.get("needs_card", 0),
                 "not_confirmed": counts.get("not_confirmed", 0), "replayed": counts.get("replayed", 0),
                 "held": counts.get("held", 0),
                 "over_limit": counts.get("over_limit", 0), "promoted": counts.get("promoted", 0),
                 "unbacked_claim": claim, "largest_prompt_tokens": context.get("largest_prompt_tokens"),
                 "own_tool_calls": 0 if outcome is None else sum(
                     1 for row in outcome.steps if isinstance(row, dict) and row.get("kind") == "tool"),
                 **{key: usage.get(key) for key in ("input_tokens", "cache_creation_input_tokens",
                                                    "cache_read_input_tokens", "output_tokens")
                    if type(usage.get(key)) is int}}
    if not ok and not stopped and not done and failure is None and code is None:
        row["code"] = "cli_job_failed"  # chat1 (M4): the code of the error this turn raises (never "unstated").
    if not ok:
        row.update(_declared_failure(row["code"], ended, row))  # chat1 (C1)
    fabric.operation_log.emit(
        level="INFO" if ok else "WARNING", event_type=ROW, component="orchestrator.chat",
        message="Rocko's turn ran on its CLI's own tools.",
        correlation={"capsule_id": capsule.capsule_id, "request_id": request_id},
        details=row,
        outcome="completed" if ok else ended, durable=False)
    if not ok:
        if stopped:
            raise ModelExecutionCancelled()
        if not done:  # Nothing ran: a failed turn as any other, so the chat's backup may take it.
            if failure is not None:
                if failure_facts and not getattr(failure, "failure_facts", None):
                    failure.failure_facts = failure_facts  # failfact1: the backup's row reads them.
                _counted_here(failure, ended, row)  # chat1 (C1)
                raise failure
            unfinished = ModelProviderError(code or "cli_job_failed", "Rocko's turn on its CLI's own tools did not "
                                            "finish (" + str(code or "no reply") + "): " + (outcome.message or "")[:300])
            unfinished.failure_facts = failure_facts  # failfact1: the backup's row reads them.
            _counted_here(unfinished, ended, row)  # chat1 (C1)
            raise unfinished
        text = CUT_SHORT.format(code=code or "no reply", steps="\n".join("- " + step for step in steps(done)))
    result = _result(cli, request, text, started_ns, outcome if outcome is not None else _NoOutcome(),
                     0 if outcome is None else len(outcome.steps))
    if claim:
        fabric.operation_log.emit(
            level="WARNING", event_type="harness.model_tools.unbacked_claim", component="orchestrator.chat",
            message="A reply claims work the host has no record of", outcome="delivered_with_record",
            correlation={"capsule_id": capsule.capsule_id, "request_id": request_id},
            details={"own_tools": True}, durable=False)
    if server is not None:
        result = server.turn_record.marked(result, quiet=getattr(runner, "workflow_completion", False))
    try:
        os.unlink(done_path)  # The turn ended with a reply: its record of completed calls is done with.
    except OSError:
        pass
    return OwnToolsTurnOutcome(result)


def turn_area(fabric, capsule_id: str) -> Path:
    """The one folder of a chat's own-tools turns and their records, for the turn and for Stop alike. It is under AR's
    state root, the same root the CLI routes are made with (cli.py: GatewayCliRoutes and OrchestratorFabric both get
    composition.state_root)."""
    from .cli_job_fabric import _token
    return Path(fabric.state_root) / "cli-jobs" / _token("chat-own-tools") / _token(capsule_id)


def steps(done: list) -> list[str]:
    """Each recorded call as "tool (action)", or the tool alone: never its arguments."""
    return [row["tool"] + (f" ({row['action']})" if row.get("action") else "") for row in done]


def cut_turn_note(fabric, capsule_id: str, request_id: str) -> dict | None:
    """When the person's Stop closes an own-tools turn a restart cut: {"note", "steps"} from the turn's record, which
    then goes. None when there is no record (nothing ran, or not an own-tools turn)."""
    from .cli_job_fabric import _token
    return _close_record(turn_area(fabric, capsule_id) / DONE_NAME.format(_token(request_id)))


def _close_record(path: Path) -> dict | None:
    """The closing note and steps from one turn record, which then goes; None when it held no call."""
    from .chat_tool_server import read_done
    done = read_done(path)
    try:
        os.unlink(path)
    except OSError:
        pass
    if not done:
        return None
    named = steps(done)
    return {"steps": named,
            "note": ("This turn was cut off by a restart and is now closed. These steps had already run and are "
                     "recorded:\n" + "\n".join("- " + step for step in named)
                     + "\nNothing else was done. Ask again to continue from here.")}


class _NoOutcome:
    context: dict = {}
