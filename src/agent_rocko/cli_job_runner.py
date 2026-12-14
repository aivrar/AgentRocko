"""Source291 (Phase 1): run one CLI for a whole job with its own tools, sandboxed, watched live.

The job's copy is a local clone with its own .git (`make_job_copy`): no worktree, so nothing points outside it. It
holds the user's working state (uncommitted and untracked work) as its base commit; a folder that isn't a git
repository is copied and given one.
The CLI sees only that copy (cli_job_sandbox) and reaches the internet only through AR's proxy (cli_job_proxy).
Its event stream and processes feed the job watch (cli_job_watch), which stops a wrong job at once.

Records kept for each job: the assignment's digest, the steps, the diff (a patch beside the copy), the watch's
summary, the proxy's hosts and refusals, and how the login was handled. The copy is never removed here: after a
stop, a backup worker continues from it (auditor 160500 fix 6), and write-back is the caller's, after the user's yes.
Windows `.exe` CLIs have no sandbox, so own-tools mode refuses them; they stay in brain mode.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from . import log_detail
from .bounded_json import loads_bounded_json
from .cli_job_proxy import JobProxy
from .cli_job_sandbox import (LOGIN_FILES, LOGIN_LIVE, PROXY_PORT, JobSandbox,
                              SandboxUnavailable, ToolDiscoveryRefused, bridge_stdio, job_program, login_back, login_temporary,
                              login_verdict, system_python)
from .cli_job_watch import JobLimits, JobWatch, failure_kind, step_key
from .log_failure_note import note_failure
from .model_provider import ModelExecutionCancelled, ModelProviderError
from .native_cli_diagnostics import _summary as diagnostic_summary

MAX_STEPS_KEPT = 200
MAX_LABEL = 200
# A Codex or Grok error naming one of these stops the job at once (native_cli_diagnostics codes).
IMMEDIATE = {
    "rate_limit_exceeded": ("provider_rate_limited", "rate_limited"),
    "insufficient_quota": ("provider_account_unavailable", "quota"),
    "invalid_api_key": ("provider_account_unavailable", "signed_out"),
    "authentication_error": ("provider_account_unavailable", "signed_out"),
    "context_length_exceeded": ("context_budget_exhausted", "context_full"),
    "model_access_denied": ("provider_failed", "model_access_refused"),
    "model_permission_denied": ("provider_failed", "model_access_refused"),
    "model_not_found": ("provider_failed", "model_unavailable"),
}
CLAUDE_ERRORS = {
    "model_access_denied": ("provider_failed", "model_access_refused"),
    "model_permission_denied": ("provider_failed", "model_access_refused"),
    "rate_limit": ("provider_rate_limited", "rate_limited"),
    "authentication_failed": ("provider_account_unavailable", "signed_out"),
    "billing_error": ("provider_account_unavailable", "quota"),
    "context_full": ("context_budget_exhausted", "context_full"),
}
# Tools a headless job must not have: they wait for a person, post outside, or start paid media. Each with the other
# names the installed CLI answers to (its alias table, as brain mode lists them in native_cli_provider).
GROK_JOB_DISALLOWED = ("spawn_subagent", "Agent", "ask_user_question", "send_feedback",
                       "scheduler_create", "scheduler_delete", "scheduler_list",
                       "image_gen", "image_edit", "image_to_video", "reference_to_video")
# The stream boundary also refuses the retired alias names (native_cli_provider.GROK_RETIRED_TOOL_NAMES), which argv
# no longer lists because the CLI warns on each.
GROK_JOB_STREAM_DISALLOWED = frozenset(GROK_JOB_DISALLOWED + ("AskUserQuestion", "CronCreate", "CronDelete",
                                                              "DeployApp"))
# Off: no web tool at all, under any of its names.
GROK_READ_TOOLS = frozenset(("read_file", "list_dir", "grep", "LS", "hashline_read", "hashline_grep",
                             "search_tool", "use_tool"))
GROK_WEB_TOOLS = ("web_search", "web_fetch", "WebSearch", "WebFetch")


def grok_tool_refused(name, settings, reviewer: bool) -> bool:
    """Whether a Grok stream tool_call under this name is outside the job's role: never a job-disallowed tool, no web
    tool with the internet off, and a reviewer only its read tools (and web ones with the internet on)."""
    from .native_cli_provider import GROK_STREAM_BLOCKLIST
    if not isinstance(name, str):
        return False  # As before: only a named tool is checked (a list or object name is not hashable).
    web = name in GROK_WEB_TOOLS
    return bool(name in GROK_JOB_STREAM_DISALLOWED or not settings.internet and web
                or reviewer and name in GROK_STREAM_BLOCKLIST and name not in GROK_READ_TOOLS
                and not (settings.internet and web))


# Antigravity built-in tools restricted by headless/role/internet boundaries.
ANTIGRAVITY_JOB_DISALLOWED = frozenset((
    "ask_question", "ask_permission", "ask_custom_permission",
    "invoke_subagent", "define_subagent", "manage_subagents",
    "run_workflow", "schedule", "generate_image",
    "browser_subagent", "search_marketplace", "delete_knowledge",
))
ANTIGRAVITY_MUTATING_TOOLS = frozenset((
    "write_to_file", "replace_file_content", "multi_replace_file_content",
    "sed_file", "notebook_edit", "notebook_execution", "run_command",
    "send_command_input",
))
ANTIGRAVITY_WEB_TOOLS = frozenset((
    "search_web", "read_url_content", "open_browser_url", "read_browser_page",
    "list_browser_pages", "browser_click_element", "browser_drag_pixel_to_pixel",
    "browser_get_dom", "browser_get_network_request", "browser_input",
    "browser_list_network_requests", "browser_mouse_down", "browser_mouse_up",
    "browser_move_mouse", "browser_press_key", "browser_refresh_page",
    "browser_resize_window", "browser_scroll", "browser_scroll_dom",
    "browser_select_option", "capture_browser_console_logs",
    "capture_browser_screenshot", "click_browser_pixel", "execute_browser_javascript",
))
# Off (auditor 174500): each CLI reaches only its own model and login hosts. Seeded from the hosts Phase 1's real
# runs reached, minus telemetry (api.mixpanel.com, ab.chatgpt.com) and Codex's oaiusercontent.com content hosts,
# plus each CLI's token-refresh host named in its own program: Codex auth.openai.com/oauth/token, Claude
# platform.claude.com/v1/oauth/token, Grok auth.x.ai and accounts.x.ai, Antigravity Google OAuth + Cloud Code.
LOGIN_HOSTS = {
    "codex": frozenset({"auth.openai.com"}),
    "grok": frozenset({"auth.x.ai", "accounts.x.ai"}),
    "claude-sdk": frozenset({"platform.claude.com"}),
    "antigravity": frozenset({"accounts.google.com", "oauth2.googleapis.com", "antigravity.google", "www.googleapis.com"}),
}
OFF_HOSTS_SEED = {
    "codex": LOGIN_HOSTS["codex"] | {"chatgpt.com"},
    "grok": LOGIN_HOSTS["grok"] | {"cli-chat-proxy.grok.com", "grok.com", "api.x.ai"},
    "claude-sdk": LOGIN_HOSTS["claude-sdk"] | {"api.anthropic.com"},
    "antigravity": LOGIN_HOSTS["antigravity"] | {
        "daily-cloudcode-pa.googleapis.com",
        "cloudcode-pa.googleapis.com",
        "cloudcode-pa.mtls.googleapis.com",
    },
}
INTERNET_OFF_HELP = ("Internet off: the CLI's web tools are off, and its commands reach only that CLI's own model "
                     "and sign-in hosts (an editable list per CLI).")
INTERNET_ON_HELP = "Internet on: the CLI's web tools are on, and its commands can reach any public site."


@dataclass(frozen=True)
class JobSettings:
    internet: bool = False  # On: any public host. Off: web tools off, and only the CLI's own hosts.
    limits: JobLimits = field(default_factory=JobLimits)
    # The user's list of this CLI's own hosts; None means OFF_HOSTS_SEED. With Internet off they are the only hosts a
    # job reaches; on or off, only their bytes count as model progress. A list saved empty means none at all.
    allowed_hosts: frozenset[str] | None = None
    tools_providers: tuple[str, ...] | None = None  # codextools1 (C): tools_providers(settings); None: TOOLS_PROVIDERS.
    discovery_seconds: int = 20

    @property
    def vendor_startup_seconds(self) -> int:
        return self.discovery_seconds + 10

    def off_hosts(self, provider: str) -> frozenset[str]:
        return OFF_HOSTS_SEED[provider] if self.allowed_hosts is None else frozenset(self.allowed_hosts)


@dataclass
class JobOutcome:
    provider: str
    ok: bool
    code: str | None
    stopped_by: str | None
    message: str | None
    final_text: str
    returncode: int | None
    watch: dict
    steps: list
    proxy: dict
    diff: dict
    login: str
    records: str
    tools: str = "own"  # Which tools ran: this runner is the own-tools path (auditor: every record says which).
    context: dict = field(default_factory=dict)  # The window the CLI reported (or "not reported") and usage.
    role: str = "worker"
    copy_seconds: float | None = None  # How long AR took to make the copy, from its own record.
    # Source339a (d): that time's parts (COPY_PARTS), from the same record; empty for a record of before this build.
    copy_parts: dict = field(default_factory=dict)
    cancel_reason: str | None = None  # Source317a: why a cancelled job was cancelled (model_cancellation.CANCEL_CAUSES).
    # Source332a: Claude's rate-limit facts in this job (account_facts.clean_limit): each limit kind's last, shown, and
    # (review F1) the facts of the REJECTED event that refused it, whose reset an out mark waits for.
    limits: tuple = ()
    refused_limit: dict | None = None
    # Chat jobs keep the whole reply here. final_text is the last 20,000 characters.
    session_text: str = field(default="", repr=False)


def _saved_outcome(outcome: JobOutcome) -> dict:
    """The fields the job record stores. session_text stays on the outcome for the chat and is left out here."""
    saved = dict(outcome.__dict__)
    saved.pop("session_text", None)
    return saved


_GIT_SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "user.name=Agent Rocko",
             "-c", "user.email=agent-rocko@localhost.invalid", "-c", "commit.gpgsign=false",
             # sw24b (the auditor's point 10): with the system and user configuration shut out (_git_env), the
             # ownership check would lose any safe.directory entry kept there; as workspace_materialization's git does.
             "-c", "safe.directory=*")


def _git_env() -> dict:
    """sw24b (the auditor's point 10): AR's own git on job copies (and its reads of the person's repo) reads no system
    or user configuration, so a filter, hook or other command named there never runs as AR (a captured .gitattributes
    can name a filter; only a definition of it in a configuration git reads would run). The repo's own configuration
    in a copy AR made is the clone's, and the -c settings above (user.name, user.email and the rest) still apply."""
    from .python_environment_use import environment_without_selection
    env = dict(environment_without_selection() or os.environ)
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"})
    return env


# Source306 (item 5, auditor 110500): a git step of the job copy (clone, add, commit, apply) is watched live: the CPU
# time and I/O of its process tree, and its output. Nothing moving for _GIT_QUIET_SECONDS is a stall, so it stops then
# rather than at its 600-second timeout. The copy took 17 s and 45 s in the trials.
_GIT_QUIET_SECONDS = 60.0
_GIT_SAMPLE_SECONDS = 2.0


def _tree_usage(pid: int) -> tuple[int, int] | None:
    """CPU ticks and read+write characters of a process and its descendants; None when the process can't be read."""
    ticks = io = 0
    todo, walked = [pid], 0
    while todo and walked < 256:
        current = todo.pop()
        try:
            fields = Path(f"/proc/{current}/stat").read_bytes().rsplit(b")", 1)[1].split()
            ticks += int(fields[11]) + int(fields[12])
            io += sum(int(line.split()[1]) for line in Path(f"/proc/{current}/io").read_text().splitlines()
                      if line.startswith(("rchar:", "wchar:")))
            for task in Path(f"/proc/{current}/task").iterdir():
                todo.extend(int(child) for child in (task / "children").read_text().split())
        except (OSError, ValueError, IndexError):
            if walked == 0:
                return None  # The root is gone or unreadable: nothing to judge.
        walked += 1
    return ticks, io


def _git(cwd: Path, *args: str, input_bytes: bytes | None = None, timeout: float = 600) -> bytes:
    command = ["git", *_GIT_SAFE, "-C", str(cwd), *args]
    if input_bytes is not None:  # sw24b: the project's paths for the base commit (_add_project_paths).
        done = subprocess.run(command, input=input_bytes, capture_output=True, timeout=timeout, env=_git_env())
        if done.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed: {done.stderr[-300:].decode(errors='replace')}")
        return done.stdout
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        # Baby step 8 (F6): git hooks run the user's own scripts; inside an AR Python environment they never see its
        # packages. sw24b: the inherited environment otherwise, with no system or user git configuration (_git_env).
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True,
                                   env=_git_env())
        try:
            ends = time.monotonic() + timeout
            sampled = moved = time.monotonic()
            last = None
            while process.poll() is None:
                now = time.monotonic()
                if now >= ends:
                    raise subprocess.TimeoutExpired(command, timeout)
                if now - sampled >= _GIT_SAMPLE_SECONDS:
                    sampled = now
                    usage = _tree_usage(process.pid)
                    seen = (usage, os.fstat(out.fileno()).st_size, os.fstat(err.fileno()).st_size)
                    if usage is None or seen != last:
                        last, moved = seen, now
                    elif now - moved >= _GIT_QUIET_SECONDS:
                        raise RuntimeError(f"git {args[0]} made no progress for {_GIT_QUIET_SECONDS:.0f} seconds: "
                                           "no output, and no CPU or I/O in its processes")
                time.sleep(0.02)
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read(), err.read()
    if process.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {stderr[-300:].decode(errors='replace')}")
    return stdout


def job_copy_record(copy: Path) -> Path:
    """AR's own record of a copy (its start commit and how long the copy took), beside the copy, outside the job."""
    copy = Path(copy).absolute()
    return copy.parent / (copy.name + ".ar-copy.json")


def read_job_copy_record(copy: Path) -> dict:
    path = job_copy_record(copy)
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
        raise ValueError("AR's record of the job copy is not a small regular file")
    record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", str(record.get("base"))):
        raise ValueError("AR's record of the job copy has no start commit")
    return record


# --- merge1: the job's base, saved by AR before any job runs in the copy, and the merge at capture -------------------

BASE_FILE_LIMIT = 512 * 1024  # The same bound as a file AR's edit tools and the capture take.
MARK_PROJECT, MARK_BASE, MARK_STEP = "AR-merge:project", "AR-merge:base", "AR-merge:"


def job_base_folder(copy: Path) -> Path:
    """AR's own record of what the copy's files held at its start, beside the copy, outside the job."""
    copy = Path(copy).absolute()
    return copy.parent / ("ar-base-" + copy.name)  # Not "copy-*": nothing takes it for a copy.


def save_job_base(copy: Path, paths) -> dict:
    """merge1: right after AR made the copy and laid the project into it (sw24), before any job runs there, AR saves
    the bytes of each named path (the step's files) as the copy's base commit holds them: "absent", or "other" for a
    link, a folder or a file over 512 KiB. The base commit is the project as AR laid it; a continued copy's carried
    patch is on top of it, uncommitted, and is not the start. Each file is checked against AR's own record of the
    lay (project_record). The capture merges against this saved record, never against the copy's .git, which a job
    can rewrite."""
    started = read_project_record(copy)
    folder = job_base_folder(copy)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(mode=0o700)
    try:
        return _save_base_files(copy, folder, paths, started)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # A half-saved start is no record: the copy has none (review a).
        raise


def _save_base_files(copy: Path, folder: Path, paths, started) -> dict:
    wanted, held = set(paths), {}
    base = read_job_copy_record(copy)["base"]
    for row in _git(copy, "ls-tree", "-r", "-z", "--full-tree", base).split(b"\0"):
        meta, _, name = row.partition(b"\t")
        path = name.decode("utf-8", "surrogateescape")
        if row and path in wanted:
            mode, _, oid = meta.decode("ascii").split(" ")
            held[path] = (mode, oid)
    files = {}
    for path in sorted(wanted):
        mode, oid = held.get(path, (None, None))
        if mode is None:
            entry = {"absent": True}
        elif mode not in ("100644", "100755") or int(_git(copy, "cat-file", "-s", oid)) > BASE_FILE_LIMIT:
            entry = {"other": True}
        else:
            data = _git(copy, "cat-file", "blob", oid)
            name = hashlib.sha256(path.encode("utf-8", "surrogateescape")).hexdigest()
            (folder / name).write_bytes(data)
            entry = {"sha256": hashlib.sha256(data).hexdigest(), "file": name}
        if started is not None and path in started and "other" not in entry and (
                started[path] != entry.get("sha256")):  # "absent" has no sha256: it matches a start of None.
            raise ValueError("a file of the job copy's start did not hold what AR laid there")
        files[path] = entry
    record = {"files": files}
    part = folder / "base.json.part"
    part.write_text(json.dumps(record), encoding="utf-8")
    os.replace(part, folder / "base.json")
    return record


def read_job_base(copy: Path) -> dict | None:
    """The record save_job_base wrote for this copy; None for a copy made before merge1 (or one never recorded)."""
    path = job_base_folder(copy) / "base.json"
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > 64 * 1024 * 1024:
        raise ValueError("AR's record of the job copy's start is not a regular file")
    record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or not isinstance(record.get("files"), dict):
        raise ValueError("AR's record of the job copy's start is malformed")
    return record


def base_bytes(copy: Path, entry: dict) -> bytes:
    """One saved file of a copy's start, checked against the hash saved with it."""
    data = (job_base_folder(copy) / entry["file"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError("a saved file of the copy's start changed")
    return data


def merge_three(project: bytes, base: bytes, job: bytes, *, scratch: Path, step: str) -> tuple[int, bytes]:
    """merge1: `git merge-file` on three scratch files in a new folder of AR's own (never in a repository: the project
    copy, the job's clone and the person's repo are not touched), with no system, global or repository git config.
    (0, merged text) for a clean merge; (n, text) with n > 0 clash regions, each between "<<<<<<< AR-merge:project"
    and ">>>>>>> AR-merge:<step>" lines; RuntimeError when git can't merge them (a binary file, say)."""
    scratch = Path(scratch).absolute()
    scratch.mkdir(mode=0o700, parents=True)
    try:
        for name, data in (("project", project), ("base", base), ("job", job)):
            (scratch / name).write_bytes(data)
        env = {"PATH": os.environ.get("PATH") or "/usr/bin:/bin", "HOME": str(scratch), "LC_ALL": "C",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
               "GIT_CEILING_DIRECTORIES": str(scratch.parent)}
        try:
            done = subprocess.run(["git", "merge-file", "-p", "-L", MARK_PROJECT, "-L", MARK_BASE,
                                   "-L", MARK_STEP + step, "project", "base", "job"], cwd=scratch, env=env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("git took too long to merge the file") from error
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if not 0 <= done.returncode <= 127:  # git: the number of clashes, at most 127; negative (255) on an error.
        raise RuntimeError("git could not merge the file: " + done.stderr[-200:].decode(errors="replace"))
    return done.returncode, done.stdout


# Source339a (d): the parts of making a job's copy, in seconds, in AR's record of the copy beside "seconds" (which
# stays what it was: the copy without the ignored-files count). Clock reads only.
COPY_PARTS = ("clone_s", "list_s", "carry_s", "lay_s", "commit_s", "ignored_s")
# copycache1: how the clone was made (cli_job_copy_cache.COPY_CACHE_TOKENS), one fixed token, no path.
COPY_CACHE_PART = "cache"


def copy_parts(record) -> dict:
    """The copy's parts from AR's record of it: numbers only, the known names only; {} for an older record."""
    parts = record.get("parts") if isinstance(record, dict) else None
    if not isinstance(parts, dict):
        return {}
    found = {name: parts[name] for name in COPY_PARTS
             if type(parts.get(name)) in (int, float) and 0 <= parts[name] < 1e9}
    from .cli_job_copy_cache import COPY_CACHE_TOKENS
    if parts.get(COPY_CACHE_PART) in COPY_CACHE_TOKENS:  # copycache1: the end row carries it (copy_cache).
        found[COPY_CACHE_PART] = parts[COPY_CACHE_PART]
    laid = record.get("laid")  # sw24: how many project paths the lay changed; the end row carries it (copy_laid).
    if type(laid) is int and 0 <= laid < 1e9:
        found["laid"] = laid
    return found


@dataclass(frozen=True)
class ProjectLay:
    """sw24 (the auditor's decision A of 11-18): what a job copy's base holds at the project's paths. root is AR's
    project copy; every regular file in it is laid into the job's copy, and every path the project's checkpoint knew
    that AR's copy no longer has is removed. held lays given bytes (None: no file) at a path instead of AR's file:
    a reviewer's base holds the candidate's paths as the checkpoint had them. Paths outside the project stay as the
    source has them."""
    root: Path
    known: frozenset = frozenset()
    held: dict = field(default_factory=dict)  # path -> (bytes or None, executable)


def project_record(copy: Path) -> Path:
    """sw24: AR's record of the project's files a copy's base holds, {path: sha256 or None}, beside the copy."""
    copy = Path(copy).absolute()
    return copy.parent / (copy.name + ".ar-project.json")


def read_project_record(copy: Path) -> dict | None:
    """The project's files a copy started from; None for a copy made without a lay-over (before sw24)."""
    try:
        record = json.loads(project_record(copy).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(record, dict):
        raise ValueError("AR's record of the project a job copy started from is not readable")
    return record


def _lay_skipped() -> frozenset:
    """sw24b (the auditor's point 6): only the folder names no project path can hold (canonical_task_path refuses
    them). AR's copy can hold files under node_modules, .venv and the other dependency names: a person's own capture
    keeps them, and a job may be given such a path."""
    from .workspace_experiments import _EXCLUDED_DIRECTORY_NAMES
    return _EXCLUDED_DIRECTORY_NAMES


def _clear_way(copy: Path, relative: str, *, keep_folder: bool) -> int:
    """sw24b (the auditor's point 6): at a project path AR's file wins, in a fresh copy AR made (no job has run in
    it). A link on the way or at the path is removed, never followed; a file where AR's path needs a folder is
    removed; a folder at the path is removed unless keep_folder (AR has no file there). 1 when it removed anything."""
    current, parts = Path(copy), Path(relative).parts
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return 0
        last = index == len(parts) - 1
        if stat.S_ISLNK(info.st_mode) or (not last and not stat.S_ISDIR(info.st_mode)):
            current.unlink()
            return 1
        if last and stat.S_ISDIR(info.st_mode) and not keep_folder:
            shutil.rmtree(current)
            return 1
    return 0


def _lay_file(copy: Path, relative: str, data: bytes | None, executable: bool) -> int:
    """One project path in a fresh copy AR made (no job has run in it): the file AR holds, or none. 1 when it
    changed the copy."""
    cleared = _clear_way(copy, relative, keep_folder=data is None)
    if data is None and not os.path.lexists(Path(copy) / relative):  # No link is on the way any more.
        return cleared
    try:
        target = safe_copy_target(copy, relative)
    except ValueError as error:
        raise ValueError(f"the project's files can't be laid in the job's copy: {error}") from None
    existing = os.lstat(target) if os.path.lexists(target) else None
    if existing is not None and stat.S_ISDIR(existing.st_mode):
        return cleared  # AR has no file here; the clone's folder is not a project file.
    if data is None:
        target.unlink()
        return 1
    if existing is not None and stat.S_ISREG(existing.st_mode) and existing.st_size == len(data) and bool(
            existing.st_mode & 0o111) == executable and target.read_bytes() == data:
        return cleared
    if existing is not None:
        target.unlink()
    target.write_bytes(data)
    target.chmod(0o755 if executable else 0o644)
    return 1


def _add_project_paths(copy: Path, started: dict) -> None:
    """sw24b (the auditor's point 5): every project file the base holds is in the base commit, also one the repo's
    ignore rules match, so a job's edit to it shows in its diff and is captured, and a reviewer's git diff shows a
    candidate there. Added by name, forced and literal, from a NUL-separated list, in the fresh copy before any job.
    Files a job creates that the ignore rules match stay out, as before."""
    names = [path for path, sha in sorted(started.items()) if sha is not None]
    if names:
        _git(copy, "--literal-pathspecs", "add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul",
             input_bytes=b"".join(os.fsencode(name) + b"\0" for name in names))


def _lay_project(copy: Path, lay: ProjectLay) -> tuple[dict, int]:
    """The project as AR's copy holds it, laid into the job's copy before its base commit. Returns AR's record of
    what the base holds at each project path (sha256, or None for no file) and how many paths it changed."""
    root, skipped = Path(lay.root), _lay_skipped()
    started, changed, seen = {}, 0, set()
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                path = Path(entry.path)
                relative = path.relative_to(root).as_posix()
                info = path.lstat()
                if stat.S_ISDIR(info.st_mode):
                    if entry.name not in skipped:
                        pending.append(path)
                    continue
                seen.add(relative)
                if relative in lay.held or not stat.S_ISREG(info.st_mode) or ".git" in Path(relative).parts:
                    continue
                data = path.read_bytes()
                changed += _lay_file(copy, relative, data, bool(info.st_mode & 0o111))
                started[relative] = hashlib.sha256(data).hexdigest()
    for relative in sorted(set(lay.known) - seen - set(lay.held)):
        if not skipped.intersection(Path(relative).parts):
            changed += _lay_file(copy, relative, None, False)
            started[relative] = None
    for relative, (data, executable) in sorted(lay.held.items()):
        changed += _lay_file(copy, relative, data, bool(executable))
        started[relative] = None if data is None else hashlib.sha256(data).hexdigest()
    return started, changed


def make_job_copy(project: Path, copy: Path, *, lay: ProjectLay | None = None, cache_root: Path | None = None) -> Path:
    """copycache1: with `cache_root` (cli_job_copy_cache.cache_root_of the state root) the clone comes from the
    project's cache when it can; without it, today's clone."""
    if os.path.lexists(copy):
        raise ValueError("the job copy already exists")  # Never removed below: not one this call made.
    started = time.monotonic()
    parts: dict = {}
    try:
        made = _make_job_copy(project, copy, parts, lay, cache_root)
        base = _git(made, "rev-parse", "HEAD").decode().strip()  # A fresh copy AR made; no job has touched it yet.
        tree = _git(made, "rev-parse", "HEAD^{tree}").decode().strip()  # The project's content, whatever the commit.
        seconds = round(time.monotonic() - started, 3)
        counted = time.monotonic()
        ignored = _ignored_count(made)
        parts["ignored_s"] = time.monotonic() - counted
        laid = parts.pop("laid", None)
        job_copy_record(made).write_text(json.dumps({"base": base, "tree": tree, "seconds": seconds,
                                                     "project": str(Path(project).absolute()), "ignored": ignored,
                                                     **({} if laid is None else {"laid": laid}),
                                                     "parts": {name: round(value, 3) if type(value) is float
                                                               else value for name, value in parts.items()}}),
                                         encoding="utf-8")
    except BaseException:
        _remove_made_copy(copy)
        raise
    return made


def _remove_made_copy(copy: Path) -> None:
    """sw24b (the auditor's point 7): a copy this call began and could not finish (a lay, clone or commit that
    failed) goes, with both of AR's records beside it, as continue_copy does on a refusal."""
    shutil.rmtree(copy, ignore_errors=True)
    for record in (job_copy_record(copy), project_record(copy)):
        record.unlink(missing_ok=True)
        record.with_name(record.name + ".part").unlink(missing_ok=True)


IGNORED_COUNT_SECONDS = 120.0


def _ignored_count(copy: Path) -> int | None:
    """Source327a (item 12, review F1): how many files in the copy the project's ignore rules keep out of a patch,
    before any job ran in it. A clone starts with none; a folder that is not a git repository is copied whole, so
    it starts with every file its own .gitignore names. The capture reports only what was added since. None when
    the count cannot be taken ("not known"): it never fails the copy."""
    try:
        listing = _git(copy, "ls-files", "-z", "--others", "--ignored", "--exclude-standard",
                       timeout=IGNORED_COUNT_SECONDS)
        return listing.count(b"\0")
    except Exception:
        return None


def _note_ignored(copy: Path, **facts) -> None:
    """A continued copy is ready (an earlier job's patch is in it): its count is taken again, since that patch may
    have changed what the project ignores. The record is replaced whole; on any failure it stays as it was."""
    try:
        path = job_copy_record(copy)
        record = json.loads(path.read_text(encoding="utf-8"))
        record["ignored"] = _ignored_count(copy)
        record.update(facts)
        part = path.with_name(path.name + ".part")
        part.write_text(json.dumps(record), encoding="utf-8")
        os.replace(part, path)
    except Exception:
        pass


def _make_job_copy(project: Path, copy: Path, parts: dict | None = None, lay: ProjectLay | None = None,
                   cache_root: Path | None = None) -> Path:
    """A local clone with its own .git, holding the user's working state as its base commit: tracked changes
    (staged or not) and untracked files that git doesn't ignore. Its origin is cleared so nothing in it names the
    real project. A folder that isn't a git repository is copied as it is and given one base commit. `parts` gets
    each part's seconds (Source339a (d)); a part not done has none. sw24: with `lay`, the project's paths are then
    set to the project as AR's copy holds it (ProjectLay), before the base commit, and AR's record of them is kept
    beside the copy (project_record)."""
    parts = {} if parts is None else parts
    project, copy = Path(project).absolute(), Path(copy).absolute()
    if copy.exists():
        raise ValueError("the job copy already exists")
    if not project.is_dir():
        raise ValueError("the project must be a folder")
    copy.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not (project / ".git").exists():
        mark = time.monotonic()
        shutil.copytree(project, copy, symlinks=True)
        parts["carry_s"], mark = time.monotonic() - mark, time.monotonic()
        _git(copy, "init", "-q")  # sw24b: before the lay, which adds the project's paths by name (point 5).
        _lay_into(copy, lay, parts)
        mark = time.monotonic()
        _git(copy, "add", "-A")
        _git(copy, "commit", "-q", "--allow-empty", "-m", "AR job base: the project as it was")
        parts["commit_s"] = time.monotonic() - mark
        return copy
    mark = time.monotonic()
    # copycache1: through the project's cache in the state root (cli_job_copy_cache), else today's clone.
    from .cli_job_copy_cache import clone_via_cache, note_plain_clone
    try:
        parts[COPY_CACHE_PART] = clone_via_cache(project, copy, cache_root, git=_git)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):  # copycache1 fix 1: a git past its limit.
        shutil.rmtree(copy, ignore_errors=True)  # Never a copy half made through the cache.
        parts[COPY_CACHE_PART] = "fell_back_error"
    if parts[COPY_CACHE_PART] not in {"used", "built"}:
        plain = time.monotonic()
        _git(copy.parent, "clone", "-q", "--no-hardlinks", "--", str(project), str(copy))
        _git(copy, "remote", "remove", "origin")
        note_plain_clone(cache_root, project, time.monotonic() - plain)
    parts["clone_s"], mark = time.monotonic() - mark, time.monotonic()
    # The user's own repository, read only, as files: every path its index or the copy's checkout tracks, then the
    # untracked files git doesn't ignore. `git diff` in their repository would run a filter from its config as AR
    # (Phase 2 fix; the write-back reads the same way), so the bytes are compared and copied here instead.
    tracked = set(_names(_git(project, "ls-files", "-z"))) | set(_names(_git(copy, "ls-files", "-z")))
    untracked = _names(_git(project, "ls-files", "--others", "--exclude-standard", "-z"))
    modes = _index_exec_bits(project)  # carry1 (A)
    parts["list_s"], mark = time.monotonic() - mark, time.monotonic()
    for relative in sorted(tracked):
        _carry(project, copy, relative, tracked=True, modes=modes)
    for relative in untracked:
        _carry(project, copy, relative, tracked=False, modes=modes)
    parts["carry_s"], mark = time.monotonic() - mark, time.monotonic()
    _lay_into(copy, lay, parts)
    mark = time.monotonic()
    if _git(copy, "status", "--porcelain").strip():
        _git(copy, "add", "-A")
        _git(copy, "commit", "-q", "-m", "AR job base: the user's uncommitted work")
    parts["commit_s"] = time.monotonic() - mark
    return copy


def _lay_into(copy: Path, lay: ProjectLay | None, parts: dict) -> None:
    if lay is None:
        return
    mark = time.monotonic()
    started, parts["laid"] = _lay_project(copy, lay)
    _add_project_paths(copy, started)
    record = project_record(copy)
    part = record.with_name(record.name + ".part")
    part.write_text(json.dumps(started), encoding="utf-8")
    os.replace(part, record)
    parts["lay_s"] = time.monotonic() - mark


def _names(listing: bytes) -> list[str]:
    """Plain relative paths from a NUL-separated git listing; anything absolute, upward or inside .git is dropped."""
    names = []
    for raw in filter(None, listing.split(b"\0")):
        relative = os.fsdecode(raw)
        parts = Path(relative).parts
        if not Path(relative).is_absolute() and ".." not in parts and ".git" not in parts and parts:
            names.append(Path(*parts).as_posix())
    return names


def safe_copy_target(copy: Path, relative: str) -> Path:
    """`copy/relative` once no part of it inside the copy is a link (a tracked link could point outside the copy).
    Missing folders are made; the last part may not exist yet."""
    current = Path(copy)
    parts = Path(relative).parts
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            if index < len(parts) - 1:
                current.mkdir(mode=0o755)
            continue
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"{relative}: a link inside the copy is on the way")
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"{relative}: a file inside the copy is on the way")
    return current


def _index_exec_bits(project: Path) -> dict[str, bool] | None:
    """carry1 (A): None when the project's own git trusts its folder's exec bit (core.filemode true, or not set: git's
    default). When the project's git says false (git sets that itself where the folder can't hold modes, as a Windows
    drive under /mnt, where every file reads as 777), each tracked path's exec bit as the project's index holds it.
    Only that one key of the repository's own config file is read (--local --no-includes: no included file is opened),
    by AR's git, which reads no system or user config (_git_env); nothing of the person's config runs. The index
    listing hashes no file, so no filter runs either."""
    try:
        value = _git(project, "config", "--local", "--no-includes", "--bool", "--get", "core.filemode")
    except RuntimeError:
        return None  # Not set (git's default, true), or not readable: today's way.
    if value.decode(errors="replace").strip() != "false":
        return None
    modes: dict[str, bool] = {}
    for entry in filter(None, _git(project, "ls-files", "-s", "-z").split(b"\0")):
        meta, _, name = entry.partition(b"\t")
        names = _names(name + b"\0")
        if names and names[0] not in modes:
            modes[names[0]] = meta.split(b" ", 1)[0] == b"100755"
    return modes


def _open_project_file(source: Path) -> tuple[int | None, os.stat_result | None]:
    """carry1 (B): the project's file opened once (no link followed, a FIFO never waited on) with its stat from the open
    file: one trip across the mount instead of a stat and then an open. (None, None): nothing there. (None, lstat): a
    link (ELOOP) or anything AR could not open, known by its lstat as before. A descriptor only for a regular file."""
    try:
        opened = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC)
    except FileNotFoundError:
        return None, None
    except OSError:
        try:
            return None, os.lstat(source)
        except FileNotFoundError:
            return None, None
    try:
        info = os.fstat(opened)
    except BaseException:
        os.close(opened)
        raise
    if not stat.S_ISREG(info.st_mode):
        os.close(opened)
        return None, info
    return opened, info


def _same_bytes_open(opened: int, right: Path) -> bool:
    os.lseek(opened, 0, os.SEEK_SET)
    with open(right, "rb") as b:
        while True:
            one = b""
            while len(one) < (1 << 20):
                piece = os.read(opened, (1 << 20) - len(one))
                if not piece:
                    break
                one += piece
            if one != b.read(1 << 20):
                return False
            if not one:
                return True


def _write_from_open(opened: int, target: Path) -> None:
    os.lseek(opened, 0, os.SEEK_SET)
    out = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        while True:
            piece = os.read(opened, 1 << 20)
            if not piece:
                break
            view = memoryview(piece)
            while view:
                view = view[os.write(out, view):]
    finally:
        os.close(out)


def _carry(project: Path, copy: Path, relative: str, *, tracked: bool,
           modes: dict[str, bool] | None = None) -> None:
    """One path of the user's working state into the copy: the file, the link, or (tracked and gone) its removal.
    carry1: (A) with `modes` (_index_exec_bits) the folder's exec bit is not used: a tracked path's comes from the
    project's index (a path only the copy tracks keeps the copy's), an untracked one is not executable, as git would add
    it there. (B) the project's file is opened once (_open_project_file); what is carried is the same bytes."""
    source = project / relative
    try:
        target = safe_copy_target(copy, relative)
    except ValueError as noted:
        note_failure("cli_job.project_file_carry_failed",
                     "A project file could not be placed into the job's copy; the copy keeps what it had.",
                     component="cli_job_runner", error=noted, code="copy_path_blocked")
        return  # A link on the way in the clone: that path keeps the committed state, and nothing is opened.
    opened, info = _open_project_file(source)
    try:
        _carry_one(source, target, relative, tracked, modes, opened, info)
    finally:
        if opened is not None:
            os.close(opened)


def _with_exec(mode: int, executable: bool) -> int:
    """carry1 fix 2: the permission bits as they are, with only the exec bits set by `executable`: the owner's always
    (fix round 2: a file the owner can't read is still executable), the others' where their read bits are."""
    mode = stat.S_IMODE(mode) & ~0o111
    return mode | 0o100 | ((mode & 0o044) >> 2) if executable else mode


def _copy_xattrs_from_open(opened: int, target: Path) -> None:
    """copy2's extended attributes, read from the open file (not by path), with the same errors let pass."""
    import errno
    passing = (errno.ENOTSUP, errno.ENODATA, errno.EINVAL, errno.EPERM)
    try:
        names = os.listxattr(opened)
    except OSError as error:
        if error.errno in passing:
            return
        raise
    for name in names:
        try:
            os.setxattr(target, name, os.getxattr(opened, name), follow_symlinks=False)
        except OSError as error:
            if error.errno not in passing:
                raise


def _carry_one(source: Path, target: Path, relative: str, tracked: bool, modes: dict[str, bool] | None,
               opened: int | None, info: os.stat_result | None) -> None:
    existing = os.lstat(target) if os.path.lexists(target) else None
    if info is None:
        if tracked and existing is not None and not stat.S_ISDIR(existing.st_mode):
            target.unlink()
        return
    if stat.S_ISLNK(info.st_mode):
        link = os.readlink(source)
        if existing is not None and stat.S_ISLNK(existing.st_mode) and os.readlink(target) == link:
            return
        if existing is not None and not stat.S_ISDIR(existing.st_mode):
            target.unlink()
        if existing is None or not stat.S_ISDIR(existing.st_mode):
            os.symlink(link, target)
        return
    if not stat.S_ISREG(info.st_mode) or (existing is not None and stat.S_ISDIR(existing.st_mode)):
        return
    regular = existing is not None and stat.S_ISREG(existing.st_mode)
    if modes is None:  # Today's way: the folder's exec bit is the project's.
        if regular and existing.st_size == info.st_size and (existing.st_mode & 0o111) == (info.st_mode & 0o111) and (
                _same_bytes(source, target) if opened is None else _same_bytes_open(opened, target)):
            return
    else:
        executable = modes.get(relative) if tracked else False
        if executable is None:  # Tracked only by the copy (removed from the project's index): the copy's own.
            executable = regular and bool(existing.st_mode & 0o111)
        if regular and existing.st_size == info.st_size and (
                _same_bytes(source, target) if opened is None else _same_bytes_open(opened, target)):
            if bool(existing.st_mode & 0o111) != executable:
                target.chmod(_with_exec(existing.st_mode, executable))
            return
    if existing is not None:
        target.unlink()
    if opened is None:
        shutil.copy2(source, target, follow_symlinks=False)
        if modes is not None:
            target.chmod(_with_exec(info.st_mode, executable))
        return
    # copy2's metadata, from the file that was opened and read (fix 3): a path swapped since lends nothing.
    _write_from_open(opened, target)
    _copy_xattrs_from_open(opened, target)
    target.chmod(stat.S_IMODE(info.st_mode) if modes is None else _with_exec(info.st_mode, executable))
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns), follow_symlinks=False)


def _same_bytes(left: Path, right: Path) -> bool:
    with open(left, "rb") as a, open(right, "rb") as b:
        while True:
            one, two = a.read(1 << 20), b.read(1 << 20)
            if one != two:
                return False
            if not one:
                return True


class ProjectChangedSinceFirstJob(ValueError):
    """The project's content is not what the first job started from, so its patch would land on another base."""


class PatchRefused(Exception):
    """Source319a: git itself would not apply a kept patch to a fresh copy of the same project, while the sandbox and
    git both work there. Not a RuntimeError on purpose: the worker step takes its own branch for it (a fresh copy,
    the worker told to start from scratch); a sandbox, disk or project-changed failure stays what it was."""


PATCH_REFUSED = "git would not apply its kept patch to a fresh copy of the project"


def continue_copy(project: Path, copy: Path, *, patch: Path, provider: str, job_root: Path,
                  expected_tree: str | None = None, cancellation=None, lay: ProjectLay | None = None,
                  cache_root: Path | None = None) -> Path:
    """Auditor 183000 item 9: a backup starts from a fresh copy of the same project with the first job's patch (already
    captured, no .git) applied by git inside the job sandbox, never from the first job's tree (its .git config, hooks,
    ignored files and installs stay behind, in the first job's records). The fresh copy's own base is its start, so
    the backup's diff holds both jobs' work."""
    info = os.lstat(patch)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("the first job's patch is not a regular file")
    made = make_job_copy(project, copy, lay=lay, cache_root=cache_root)
    # sw24 (the auditor's decision D of 11-18, replacing 203000 item 5): a base that moved since the stopped job (the
    # project took other work meanwhile) is no stop by itself. git is asked below whether the patch applies to it;
    # when it does not, the patch is refused as any patch git won't take (PatchRefused), and the record says so.
    moved = expected_tree is not None and read_job_copy_record(made).get("tree") != expected_tree
    if info.st_size == 0:
        _note_ignored(made, base_moved=moved)
        return made
    box = JobSandbox(provider=provider, copy=made, job_root=job_root)
    refused = cancelled = False
    try:
        box.prepare()
        shutil.rmtree(box.after_dir, ignore_errors=True)
        box.after_dir.mkdir(mode=0o700)
        shutil.copyfile(patch, box.after_dir / "patch")
        apply = [*box.bwrap_prefix(after_job=True), "git", "-c", "core.hooksPath=/dev/null", "apply"]
        options = ["--binary", "--whitespace=nowarn", AFTER_PATCH]
        try:
            # Source319a (review 2, fix 3): first asked without writing. `git apply --check`, same options, same
            # sandbox, says whether git takes the patch (it does not fit: exit 1; corrupt or cut short: 128).
            checked, _, stderr = _watched_step([*apply, "--check", *options], env=box.environment(),
                                               far_seconds=JobLimits().ceiling_seconds, cancellation=cancellation)
            if checked != 0:
                # A step that was cancelled is cancelled, whatever git said: never refused.
                cancelled = cancellation is not None and cancellation.is_set()
                # Refused only when git then answers a plain question in this same sandbox, so a sandbox that
                # cannot run git at all is never taken for a refused patch.
                refused = not cancelled and _git_answers(box, cancellation)
                if not cancelled and not refused:
                    raise RuntimeError("the first job's patch did not apply to a fresh copy: "
                                       + stderr[-300:].decode(errors="replace"))
            else:
                # git takes it. A real apply that then fails (a full disk, a write error, a signal) is a failed
                # copy, as before, and the kept work stays for the next try.
                returncode, _, stderr = _watched_step([*apply, *options], env=box.environment(),
                                                      far_seconds=JobLimits().ceiling_seconds,
                                                      cancellation=cancellation)
                if returncode != 0:
                    raise RuntimeError("the first job's patch did not apply to a fresh copy: "
                                       + stderr[-300:].decode(errors="replace"))
        except (StepStalled, subprocess.TimeoutExpired) as error:
            raise RuntimeError("the first job's patch could not be applied to a fresh copy: " + step_words(error))
    finally:
        box.remove()
        # Source328a (item l): and the folder those were in. Before, every continued copy left its empty
        # prepare-<n>-... folder in the step's area. Only an empty folder goes (rmdir), whatever the outcome.
        try:
            os.rmdir(job_root)
        except OSError:
            pass
    if cancelled or refused:
        shutil.rmtree(made, ignore_errors=True)  # The copy this call made, as for a changed project above.
        job_copy_record(made).unlink(missing_ok=True)
        project_record(made).unlink(missing_ok=True)
        if cancelled:
            raise ModelExecutionCancelled()  # No fresh copy, no new job.
        refusal = PatchRefused(PATCH_REFUSED)
        refusal.base_moved = moved
        raise refusal
    _note_ignored(made, base_moved=moved)
    return made


def _git_answers(box, cancellation=None) -> bool:
    """Whether git runs in this job sandbox on this copy: `git rev-parse HEAD` ends with 0."""
    try:
        returncode, _, _ = _watched_step(
            [*box.bwrap_prefix(after_job=True), "git", "-c", "core.hooksPath=/dev/null", "rev-parse", "--verify",
             "--quiet", "HEAD"], env=box.environment(), far_seconds=JobLimits().ceiling_seconds,
            cancellation=cancellation)
    except (StepStalled, subprocess.TimeoutExpired, OSError):
        return False
    return returncode == 0


AFTER_PATCH = "/run/ar-job/after/patch"
# Source318a (baby step 5, build 2): AR's own step on a job's copy has no fixed limit. Nothing moving for this long is
# a stall; a step that keeps moving goes on (a finished job doesn't lose its work to a clock).
STEP_QUIET_SECONDS = _GIT_QUIET_SECONDS
STEP_AFTER_STOP_SECONDS = 300.0  # After a Stop or cancel a step that still moves gets this long (the old limit).


class StepStalled(RuntimeError):
    """An after-job step made no progress: no output, and no CPU or I/O in its processes."""


def step_words(error) -> str:
    """Why a watched step did not finish, in plain words."""
    if isinstance(error, StepStalled):
        return f"it made no progress for {STEP_QUIET_SECONDS:.0f} seconds and was stopped"
    if getattr(error, "after_stop", False):
        return f"it was still running {getattr(error, 'timeout', 0):.0f} seconds after the stop and was ended"
    return f"it was still running after {getattr(error, 'timeout', 0):.0f} seconds and was stopped"


def _watched_step(command: list[str], *, env: dict, far_seconds: float,
                  cancellation=None) -> tuple[int, bytes, bytes]:
    """AR's own step on a job's copy, in the job's sandbox, watched the way a copy's git step is (Source306): the CPU
    time and I/O of its process tree (a file it writes counts there) and its output. Nothing moving for
    STEP_QUIET_SECONDS raises StepStalled. `far_seconds` (the job watch's own period) is only where a step that moves
    and never finishes ends: subprocess.TimeoutExpired. After a Stop or cancel (`cancellation` is set) the step gets
    STEP_AFTER_STOP_SECONDS more at most, so a Stop never waits a whole period behind it."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                   start_new_session=True)
        try:
            ends = time.monotonic() + far_seconds
            sampled = moved = time.monotonic()
            last, stop_seen, after_stop = None, False, False
            while process.poll() is None:
                now = time.monotonic()
                if not stop_seen and cancellation is not None and cancellation.is_set():
                    stop_seen = True
                    if now + STEP_AFTER_STOP_SECONDS < ends:  # Else its own far end is nearer and it ends there.
                        ends, far_seconds, after_stop = now + STEP_AFTER_STOP_SECONDS, STEP_AFTER_STOP_SECONDS, True
                if now >= ends:
                    late = subprocess.TimeoutExpired(command, far_seconds)
                    late.after_stop = after_stop
                    raise late
                if now - sampled >= _GIT_SAMPLE_SECONDS:
                    sampled = now
                    usage = _tree_usage(process.pid)
                    seen = (usage, os.fstat(out.fileno()).st_size, os.fstat(err.fileno()).st_size)
                    if usage is None or seen != last:
                        last, moved = seen, now
                    elif now - moved >= STEP_QUIET_SECONDS:
                        raise StepStalled(f"no output and no CPU or I/O for {STEP_QUIET_SECONDS:.0f} seconds")
                time.sleep(0.02)
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        out.seek(0)
        err.seek(0)
        return process.returncode, out.read(), err.read()


MAX_NAMES_BYTES = 1 << 20  # The changed-names list AR reads back (Phase 2 capture).
# Source328a (item h): the names list ends with one more pair, this status and the sha256 of the patch it was read
# with. git never gives this status. NAMES_NEXT is the list on its way in: put in the records before the patch,
# given its own name after it, and read in its place while it is there and is the patch's (cli_job_fabric).
NAMES_OF_PATCH = "="
NAMES_NEXT = "diff.names.next"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unlink_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _settle_names(records: Path) -> None:
    """A names list an earlier reading left on its way in (AR ended before it got its name): when it is the list of
    the patch that stands, it gets its name now; otherwise its patch never came and it goes. So a new reading that
    fails leaves the standing patch with its own names. Never raises.
    (Review R5) A list that is the standing patch's and cannot be given its name stays where it is: it is read
    there (cli_job_fabric._changed_names) and is the only list of that patch."""
    coming = records / NAMES_NEXT
    try:
        with open(coming, "rb") as handle:
            handle.seek(max(0, os.fstat(handle.fileno()).st_size - 67))
            tail = handle.read()
        own = tail == NAMES_OF_PATCH.encode() + b"\0" + _file_sha256(records / "diff.patch").encode() + b"\0"
    except FileNotFoundError:
        own = False  # No list on its way in, or no patch for it to be of.
    except OSError:
        return  # Not known: it stays; a reader takes it only when it is the patch's own.
    if own:
        try:
            os.replace(coming, records / "diff.names")
        except OSError:
            pass
        return
    _unlink_quietly(coming)


_DIFF_SCRIPT = (
    'set -e; base="$1"; export GIT_INDEX_FILE=/run/ar-job/after/index; git read-tree HEAD; git add -A; '
    'git diff --cached --binary --no-ext-diff --no-textconv "$base" --output=/run/ar-job/after/patch; '
    'git diff --cached -z --name-status --no-renames "$base" --output=/run/ar-job/after/names; '
    'git diff --cached --stat=200 --stat-count=100 --no-ext-diff --no-textconv "$base"; '
    'printf "\n@@commits %s\n" "$(git rev-list --count "$base"..HEAD)"; '
    # Source327a (item 12): how many files in the copy the project's ignore rules keep out of the patch. Counted,
    # never kept. (Review F1) What the job added is this count less the one taken when the copy was made
    # (job_diff). A listing git could not make is "?", not known, and never fails the reading.
    'if git ls-files -z --others --ignored --exclude-standard > /run/ar-job/after/ignored 2>/dev/null; '
    'then printf "@@ignored %s\n" "$(tr -cd "\\000" < /run/ar-job/after/ignored | wc -c)"; '
    'else printf "@@ignored ?\n"; fi; rm -f /run/ar-job/after/ignored')


def job_diff(box: JobSandbox, records: Path, base: str, *, far_seconds: float | None = None,
             cancellation=None) -> dict:
    """Everything the job changed since `base`, commits and new files included, as one patch, without touching the
    copy's own index. The job wrote the copy's git config and attributes, so the git commands run in the job's
    sandbox (`after_job`), never as AR; the patch goes to a file, never into memory whole.
    Source318a: the step is watched (_watched_step): it ends early only when nothing moves, and `detail` says in
    plain words why it did not finish."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base or ""):
        return {"base": base, "error": "no_start_commit",
                "detail": "AR's record of the job's copy has no start commit to compare with"}
    shutil.rmtree(box.after_dir, ignore_errors=True)
    box.after_dir.mkdir(mode=0o700)
    far = JobLimits().ceiling_seconds if far_seconds is None else far_seconds
    try:
        returncode, stdout, stderr = _watched_step(
            [*box.bwrap_prefix(after_job=True), "/bin/sh", "-c", _DIFF_SCRIPT, "sh", base], env=box.environment(),
            far_seconds=far, cancellation=cancellation)
    except StepStalled as error:
        note_failure("cli_job.diff_read_failed",
                     "The step that reads the job's changes did not finish; nothing new was kept.",
                     component="cli_job_runner", error=error, code="diff_stalled",
                     correlation={"job_run": os.path.basename(os.path.dirname(str(records)))})
        return {"base": base, "error": "diff_stalled",
                "detail": "the step that reads the job's changes did not finish: " + step_words(error)}
    except subprocess.TimeoutExpired as error:
        note_failure("cli_job.diff_read_failed",
                     "The step that reads the job's changes did not finish; nothing new was kept.",
                     component="cli_job_runner", error=error, code="diff_timeout",
                     correlation={"job_run": os.path.basename(os.path.dirname(str(records)))})
        return {"base": base, "error": "diff_timeout",
                "detail": "the step that reads the job's changes did not finish: " + step_words(error)}
    done = subprocess.CompletedProcess((), returncode, stdout, stderr)
    patch = box.after_dir / "patch"
    info = os.lstat(patch) if os.path.lexists(patch) else None
    if done.returncode != 0 or info is None or not stat.S_ISREG(info.st_mode):
        return {"base": base, "error": "diff_failed", "returncode": done.returncode,
                "stderr_tail": done.stderr[-500:].decode(errors="replace"),
                "detail": "the step that reads the job's changes failed"}
    # Source328a (item h): the patch and its names go in as one. Before, the patch was renamed in and then the
    # names: AR ended between the two left the new patch beside the names of the reading before, read as its own.
    # Now the names say which patch they are of (its sha256, their last pair), they are put in the records under a
    # name of their own first, then the patch, then the names get their name. Whenever AR ends, the patch that is
    # there has its own names beside it, under one of the two names, and a list of another patch is never read as
    # this one's (cli_job_fabric._changed_names).
    try:
        patch_sha256 = _file_sha256(patch)
    except OSError as noted:
        note_failure("cli_job.diff_read_failed",
                     "The job's changes were read but could not be put with its records; nothing new was kept.",
                     component="cli_job_runner", error=noted, code="patch_hash_failed",
                     correlation={"job_run": os.path.basename(os.path.dirname(str(records)))})
        return {"base": base, "error": "diff_failed", "returncode": done.returncode,
                "detail": "the job's changes were read but could not be put with its records"}
    names = box.after_dir / "names"
    names_info = os.lstat(names) if os.path.lexists(names) else None
    named = False
    _settle_names(records)
    if names_info is not None and stat.S_ISREG(names_info.st_mode) and names_info.st_size <= MAX_NAMES_BYTES:
        try:
            # A file of AR's own (the job's sandbox made `names`): the list, then the pair that names the patch.
            with open(names, "rb") as source, open(box.after_dir / "names-of-patch", "xb") as whole:
                shutil.copyfileobj(source, whole)
                whole.write(NAMES_OF_PATCH.encode() + b"\0" + patch_sha256.encode() + b"\0")
                whole.flush()
                os.fsync(whole.fileno())
            os.replace(box.after_dir / "names-of-patch", records / NAMES_NEXT)
            named = True
        except OSError:
            _unlink_quietly(records / NAMES_NEXT)
    if not named:
        # (Review R4) This reading has no names to put beside its patch. The names of the patch before go now,
        # before the patch is replaced: after it they would be a list of another patch, and a list of before this
        # build says no patch, so a reader would take it as the new patch's if AR ended in between. If they
        # cannot be removed, this capture failed and the earlier patch and its names stand.
        try:
            (records / "diff.names").unlink(missing_ok=True)
        except OSError as noted:
            note_failure("cli_job.diff_read_failed",
                         "The job's changes were read but could not be put with its records; the earlier patch stands.",
                         component="cli_job_runner", error=noted, code="names_remove_failed",
                         correlation={"job_run": os.path.basename(os.path.dirname(str(records)))})
            return {"base": base, "error": "diff_failed", "returncode": done.returncode,
                    "detail": "the job's changes were read but could not be put with its records"}
    # Source323a (A2): one rename, never a copy over the earlier file (shutil.move falls back to a copy when the
    # rename fails, and a copy that stops half way cuts the earlier patch). When the rename fails, this capture
    # failed: the earlier patch and its names stand untouched.
    try:
        os.replace(patch, records / "diff.patch")
    except OSError as noted:
        note_failure("cli_job.diff_read_failed",
                     "The job's changes were read but could not be put with its records; the earlier patch stands.",
                     component="cli_job_runner", error=noted, code="patch_move_failed",
                     correlation={"job_run": os.path.basename(os.path.dirname(str(records)))})
        _unlink_quietly(records / NAMES_NEXT)
        return {"base": base, "error": "diff_failed", "returncode": done.returncode,
                "detail": "the job's changes were read but could not be put with its records"}
    if named:
        try:
            os.replace(records / NAMES_NEXT, records / "diff.names")
        except OSError:
            # It stays under its first name, where it is read as this patch's. The names of the patch before, if
            # any, describe nothing now (a reader refuses them anyway), so they go.
            _unlink_quietly(records / "diff.names")
    text = done.stdout.decode(errors="replace")
    text, _, ignored = text.rpartition("@@ignored ")
    stat_text, _, commits = text.rpartition("@@commits ")
    return {"base": base, "patch_bytes": info.st_size, "stat_tail": stat_text.strip()[-2000:],
            "commits_by_job": commits.strip(), "patch_sha256": patch_sha256,
            "ignored_files": _ignored_added(box.copy, ignored.strip())}


def _ignored_added(copy: Path, counted: str) -> int | None:
    """Review F1: the ignored files added since the copy was made: the count now less the count in the copy's
    record, never below zero. None ("not known", and then nothing is said) when either count is missing: git could
    not list them now, or the record has none (a copy made before this build, or a count that could not be taken)."""
    try:
        start = read_job_copy_record(copy).get("ignored")
    except Exception:
        return None
    if not counted.isdigit() or type(start) is not int or start < 0:
        return None
    return max(0, int(counted) - start)


PRIVATE_FOLDERS = ("home", "tmp", "run", "etc", "after")  # JobSandbox.remove's list: all but the records.
LOGIN_COPY_RECORD = "login-copy.json"  # In a run's records: JobSandbox.login_copy_record, written at the job's start.
MAX_LOGIN_RECORD_BYTES = 4096


def installation_login_roots(state_root: Path) -> tuple[Path, ...]:
    """Where this installation keeps its CLI logins: its CLI homes under its own state root, and any other root an
    AR_HARNESS_<PROFILE>_CLI_ROOT variable of this AR process names (gateway_cli_routes.cli_root, the one other place
    a route's login can be). Derived from the installation, never from a run's record."""
    roots = [Path(state_root).absolute() / "harness" / "native-cli"]
    for name, value in os.environ.items():
        if re.fullmatch(r"AR_HARNESS_.+_CLI_ROOT", name) and value:
            other = Path(value).expanduser()
            if other.is_absolute():
                roots.append(other)
    return tuple(Path(os.path.normpath(root)) for root in roots)


def _inside_a_root(path: Path, roots) -> bool:
    """`path` is written plainly (no "." or ".." step) and sits under one of `roots`, which are absolute: a path
    that is not absolute sits under none of them."""
    return str(path) == os.path.normpath(path) and any(Path(root) in path.parents for root in roots)


def login_back_after_restart(provider: str | None, job_root: Path, login_roots: tuple = ()) -> str | None:
    """Source319a (the user's decision B): a job on a copied login (any CLI with LOGIN_LIVE false) may have refreshed
    its copy before AR's process ended under it. Before the run's private folder is removed, the copy goes back over
    the real login when, by metadata alone, the copy is a regular file whose key differs from the one saved at the
    job's start (the job refreshed it) and the real file's key still equals its saved one (nothing else refreshed
    it). It goes back under the exclusive login lock a job takes, by the routine a job's own end uses. Bytes are
    copied, never read into AR, never logged. In every other case nothing is copied.
    The saved path is a second lock, not the first (a job cannot write its run's records): it must also sit inside
    this installation's own CLI homes (`login_roots`: installation_login_roots), or nothing is copied.
    When provider is None, use the provider from this run's host-written login-copy record.
    Returns the word a job's end records ("copied_back", "unchanged", "conflict_kept_real", "missing"), or
    "record_unreadable" or "failed"; None when there is nothing to look at: a live login, or a run with no saved keys
    (started before this build), whose folder goes unread as before. Never raises.
    Source323a (A3): the login's lock is asked for once and never waited for (the caller holds its area's lock, and a
    job on this login can hold the login for an hour). A busy lock is "failed": not done yet, tried again later."""
    try:
        if provider is not None and LOGIN_LIVE.get(provider) is not False:
            return None
        record = Path(job_root) / "records" / LOGIN_COPY_RECORD
        try:
            info = os.lstat(record)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_LOGIN_RECORD_BYTES:
            return "record_unreadable"
        try:
            saved = json.loads(record.read_text(encoding="utf-8"))
            login_file = Path(saved["login_file"])
            keys = [tuple(saved["real_key"]), tuple(saved["copy_key"])]
        except (ValueError, KeyError, TypeError):
            return "record_unreadable"
        if provider is None:
            recorded_provider = saved.get("provider")
            if not isinstance(recorded_provider, str) or LOGIN_LIVE.get(recorded_provider) is not False:
                return "record_unreadable"
            provider = recorded_provider
        inside = Path(LOGIN_FILES[provider].split("/", 1)[1])  # As run_cli_job places it under the login's folder.
        if (saved.get("provider") != provider
                or login_file.parts[-len(inside.parts):] != inside.parts
                or not _inside_a_root(login_file, login_roots)
                or any(len(key) != 3 or any(type(part) is not int for part in key) for key in keys)):
            return "record_unreadable"
        home = Path(job_root) / "home"
        verdict = login_verdict(login_file, home, LOGIN_FILES[provider], *keys)
        if verdict != "refreshed" and not os.path.lexists(login_temporary(login_file)):
            return verdict  # Nothing to copy and nothing left over: no lock is taken and nothing is touched.
        from .native_cli_retention import cli_login_use
        with cli_login_use(str(login_file.parents[len(inside.parts) - 1]), exclusive=True, wait=False):
            # Decided again, now with the lock held. A temporary an earlier crash left goes first.
            return login_back(login_file, home, LOGIN_FILES[provider], *keys)
    except Exception as noted:
        if not isinstance(noted, BlockingIOError):  # A busy login lock is not a failure: it is tried again later.
            note_failure("cli_job.login_back_failed",
                         "A job's refreshed login could not be copied back after a restart; the home folder stays.",
                         component="cli_job_runner", error=noted, code="login_copy_back_failed", provider=provider,
                         correlation={"job_run": os.path.basename(str(job_root))})
        return "failed"


def recover_interrupted_job(*, provider: str, copy: Path, job_root: Path, base: str | None,
                            reviewer: bool = False, work_root: Path | None = None,
                            said_login: Callable[[str], None] | None = None, login_roots: tuple = ()) -> dict:
    """Source318a: what a job left when AR's process ended under it (the job died with it: --die-with-parent).
    First (Source319a) a copied login the job refreshed is copied back (login_back_after_restart; `said_login` gets
    its word). Then its private folders go, whole: the home can hold a copied login and the job's session files, and
    nothing in them is opened or read. Then the copy's changes since `base` are read in an after-job sandbox with private
    folders of its own (`work_root`, a new folder), the way a job's own end reads them: nothing runs on top of the
    old folders, whether or not they could be removed (the caller checks and records that). A reviewer's copy was
    read-only, so it has no changes. Returns job_diff's result.
    Source323a (A1): when the copy-back's word is "failed" (an error, or the login's lock was busy), the home stays,
    unopened, so a later look can still take the refreshed copy back; the other private folders go as before.
    (A2): a patch an earlier step left in the records stays until the new one is whole and takes its place
    (job_diff moves it in); when the new capture fails, the earlier patch stands."""
    job_root = Path(job_root).absolute()
    login = login_back_after_restart(provider, job_root, login_roots)
    if login is not None and said_login is not None:
        said_login(login)
    for name in PRIVATE_FOLDERS:
        if name == "home" and login == "failed":
            continue  # Source323a (A1): its refreshed login copy has not gone back yet.
        shutil.rmtree(job_root / name, ignore_errors=True)
    if reviewer:
        return {"base": base, "skipped": "reviewer: the copy was read-only"}
    records = job_root / "records"
    records.mkdir(parents=True, exist_ok=True, mode=0o700)
    work_root = Path(work_root if work_root is not None else job_root.with_name(job_root.name + "-recover")).absolute()
    if os.path.lexists(work_root):
        raise RuntimeError("the recovery's own folder is already there")
    box = JobSandbox(provider=provider, copy=copy, job_root=work_root)  # No login, no program folder, no network.
    try:
        box.prepare()
        return job_diff(box, records, base or "")
    finally:
        box.remove()
        try:
            os.rmdir(work_root)
        except OSError:
            pass


class _Steps:
    def __init__(self) -> None:
        self.rows: deque[dict] = deque(maxlen=MAX_STEPS_KEPT)
        self.final_text = ""
        self.claude_result_count: int | None = None
        self.claude_result_parts: dict[int, str] = {}
        self.tools: dict[str, tuple[str, str]] = {}  # A started tool's step hash and label, by its id.
        self.usage: dict = {}  # The CLI's own last usage report (token counts), as it gave it.
        self.largest_prompt_tokens = 0  # The largest input (cached included) one model call reported.
        self.result_shape: dict | None = None  # Claude's result facts (its modelUsage holds contextWindow).
        self.reported_model: str | None = None
        self.rate_limits: dict = {}  # Source332a: Claude's last rate-limit facts per limit kind ("limit" lines).
        self.refused_limit: dict | None = None  # Review F1: the rejected event's facts (never a later allowed one's).
        # Source341a: the log detail rows (log_detail, full only). The job's folder name ties them to its run.
        self.job: str | None = None
        self.began: dict[str, tuple] = {}  # A started tool's start (monotonic), name and name withheld, by its id.
        self.tool_uses = 0
        self.turns = 0

    def note_usage(self, usage, *, per_call: bool) -> None:
        """Source298: only a report for one model call can set the largest prompt. A job's end-of-job total (Grok's
        end line, Codex's turn.completed, the Claude SDK result) is the sum over every call, so it updates the totals
        only, and the largest prompt stays unreported when the CLI gives no per-call report."""
        if not isinstance(usage, dict):
            return
        numbers = {k: v for k, v in usage.items() if isinstance(k, str) and type(v) in (int, float)}
        if per_call:
            self.largest_prompt_tokens = max(self.largest_prompt_tokens, prompt_tokens(numbers))
        else:
            self.usage = numbers

    def add(self, kind: str, label: str, **facts) -> None:
        self.rows.append({"at": round(time.time(), 3), "kind": kind, "label": label[:MAX_LABEL], **facts})

    # Source341a: a row per tool use and per model turn in AR's log, at log detail full. Typed facts only, never a
    # label; written after the step is recorded, and never raising, so the job and its records are as they were.
    def tool_begun(self, key: str, name=None) -> None:
        if not log_detail.FULL:
            return
        try:  # Fix S5: bounded in entries and bytes; a name is kept only whole (log_detail's rule).
            if type(key) is str and len(key) <= 256 and len(self.began) < 1000:
                kept = log_detail.safe_name(name)
                self.began[key] = (time.monotonic(), kept, name is not None and kept is None)
        except Exception:
            pass

    def tool_row(self, key: str, name=None, *, failed: bool, step=None, **facts) -> None:
        # STEP1-D (F2): every ended use of an AR tool takes its own call's entry (by the worker's step digest of name
        # and input, job_tool_server.call_key), failed or not, and before the log-detail check, so nothing shifts.
        ar_tool = isinstance(name, str) and name.startswith(AR_TOOL_PREFIX)
        ended = getattr(self, "ended", None)
        entry = ended.take(step) if ar_tool and ended is not None and isinstance(step, str) else None
        if not log_detail.FULL:
            return
        try:
            outcome = "failed" if failed else "completed"
            if failed and entry is not None and entry.get("counted"):
                facts.update(passed_on=entry.get("code"), passed_on_kind=entry.get("kind"))  # D1: counted there.
            elif failed and entry is not None and entry.get("quiet"):
                outcome = entry.get("word") or outcome  # F9: no failure anywhere; the row carries the server's word.
            elif failed and not ar_tool:
                # F4: a CLI's own tool that ended with an error (a search that found nothing) is the model's working
                # data, never a failure of AR: its own outcome word, the exit code and is_error kept as plain details.
                outcome = CLI_TOOL_ERROR
            began, named, withheld = (self.began.pop(key, (None, None, False)) if type(key) is str
                                      else (None, None, False))
            self.tool_uses += 1
            log_detail.tool_row(
                "cli_job.tool", tool=name if name is not None else named,
                name_withheld=True if name is None and withheld else None,
                outcome=outcome,
                component="harness.cli-job", index=self.tool_uses, tool_call_id=key, job_root=self.job,
                duration_ms=None if began is None else (time.monotonic() - began) * 1000, **facts)
        except Exception:
            pass

    def note_model(self, model):
        if isinstance(model, str) and 0 < len(model) <= 512 and model.isprintable() and model.strip():
            self.reported_model = model.strip()

    def turn_row(self, **facts) -> None:
        if not log_detail.FULL:
            return
        try:
            self.turns += 1
            log_detail.turn_row("cli_job.turn", turn=self.turns, component="harness.cli-job", job_root=self.job,
                                **facts)
        except Exception:
            pass


def _text(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _classify_error(document: dict, watch: JobWatch, steps: _Steps, *, terminal: bool) -> None:
    facts = diagnostic_summary(document)
    code = facts.get("code") or facts.get("message_code")
    status = facts.get("http_status")
    status = status if type(status) is int else None
    # failfact1: the kind, from the diagnostic's fixed codes and its HTTP status only (never the CLI's text). Slice 5
    # (a): a transport error is the connection error its words name (reset, refused, timed out), else "other".
    kind = ("http_status" if status is not None else
            facts.get("transport") or "other" if code == "transport_error" else "other")
    if code in IMMEDIATE:
        stop_code, reason = IMMEDIATE[code]
        watch.failure(stop_code, reason, f"The provider reported {code}", http_status=status)
    elif status == 429:
        watch.failure("provider_rate_limited", "rate_limited", "The provider reported HTTP 429", http_status=status)
    elif status in (401, 403):
        watch.failure("provider_account_unavailable", "signed_out", f"The provider reported HTTP {status}",
                      http_status=status)
    elif status == 402:
        watch.failure("provider_account_unavailable", "quota", "The provider reported HTTP 402", http_status=status)
    elif terminal:  # Fix round (2): a turn the model failed is no connection failure unless a status says so.
        watch.failure("provider_failed", "provider_failed", "The CLI reported a failed turn",
                      kind="http_status" if status is not None else None, http_status=status)
    else:
        watch.retry(kind, status)
    steps.add("error", code or (f"http {status}" if status else "transport"), terminal=terminal)


def _approval(kind: str) -> bool:
    lowered = kind.lower()
    return "approval" in lowered or "permission_request" in lowered or "elicitation" in lowered


def codex_line(document: dict, watch: JobWatch, steps: _Steps) -> None:
    kind = document.get("type")
    item = document.get("item") if isinstance(document.get("item"), dict) else None
    if isinstance(kind, str) and _approval(kind):
        watch.failure("job_waiting_input", "approval_requested", "The CLI asked for approval")
        return
    if kind == "error":
        _classify_error(document, watch, steps, terminal=False)
        return
    if kind == "turn.failed":
        if (document.get("error") or {}).get("code") == "cli_tool_boundary":
            watch.failure("cli_tool_boundary", "disallowed_tool", "Codex reported subagent activity")
            return
        _classify_error(document, watch, steps, terminal=True)
        return
    if item is None:
        if kind == "turn.completed":
            steps.note_model(document.get("model"))
            steps.note_usage(document.get("usage"), per_call=False)  # The turn's total over all its calls.
        watch.other_event()
        return
    item_type = str(item.get("type"))
    if _approval(item_type):
        watch.failure("job_waiting_input", "approval_requested", "The CLI asked for approval")
        return
    key = str(item.get("id") or step_key(item_type, item.get("command"), item.get("changes")))
    if item_type in ("agent_message", "reasoning", "todo_list"):
        watch.model_event()
        if kind == "item.completed" and item_type == "agent_message" and isinstance(item.get("text"), str):
            steps.final_text = item["text"]
        return
    if item_type in ("command_execution", "file_change", "mcp_tool_call", "web_search"):
        label = _text(item.get("command") or item.get("changes") or item.get("query") or item.get("tool"))
        if kind == "item.started":
            watch.tool_started(key, label)
            steps.tool_begun(key)
        elif kind == "item.completed":
            if item_type == "mcp_tool_call":
                # loopfix1: an MCP item carries no command, exit code or output; its call is the server, the tool and
                # the arguments, and its answer the status, the result and the error. Hashed only: no row takes them.
                step = step_key(item_type, item.get("server"), item.get("tool"), item.get("arguments"))
                result = step_key(item.get("status"), item.get("result"), item.get("error"))
            elif item_type == "file_change":
                # loopfix1: an edit item carries no content, so equal items are ordinary work, never a loop: the id too.
                step = step_key(item_type, label, item.get("id"))
                result = step_key(item.get("exit_code"), item.get("status"), item.get("aggregated_output"))
            else:
                step = step_key(item_type, label)
                result = step_key(item.get("exit_code"), item.get("status"), item.get("aggregated_output"))
            watch.tool_finished(key, step, result, label)
            steps.add(item_type, label, exit_code=item.get("exit_code"), status=item.get("status"))
            code = item.get("exit_code")
            steps.tool_row(key, item_type, failed=item.get("status") in ("failed", "declined") or (
                type(code) is int and code != 0), exit_code=code, status=item.get("status"),
                mcp_tool=item.get("tool") if item_type == "mcp_tool_call" else None)
        else:
            watch.other_event()
        return
    if item_type == "error":
        _classify_error({"type": "error", "message": item.get("message")}, watch, steps, terminal=False)
        return
    watch.other_event()


def grok_line(document: dict, watch: JobWatch, steps: _Steps) -> None:
    """Grok `streaming-json`: thought/text lines, `tool_call` when a tool starts (name, input) and `tool_call_update`
    lines while it runs, the last with status completed or failed (rawOutput has the exit code and output)."""
    kind = str(document.get("type") or "")
    if _approval(kind):
        watch.failure("job_waiting_input", "approval_requested", "The CLI asked for approval")
        return
    if kind in ("thought", "text"):
        watch.model_event()
        if kind == "text" and isinstance(document.get("data"), str):
            steps.final_text += document["data"]
        return
    if kind in ("usage", "end"):
        # A usage line is one model call; the end line is the whole job's sum (trial run 2-bis: 24 usage lines, the
        # largest 104,133 prompt tokens, and an end line of 1,625,702).
        steps.note_usage(document.get("usage"), per_call=kind == "usage")
        if kind == "usage":
            steps.turn_row(usage=document.get("usage"))
    if kind == "end":
        from .native_cli_provider import model_usage_main
        steps.note_model(model_usage_main(document.get("modelUsage")) or document.get("model"))
    if kind == "error" or (kind not in ("end", "usage") and document.get("error")):
        _classify_error({**document, "type": "error"}, watch, steps, terminal=False)
        return
    identity = str(document.get("toolCallId") or "")
    if kind == "tool_call" and identity:
        raw = document.get("rawInput")
        name = str(document.get("toolName") or document.get("title") or "tool")
        if name in ("Agent", "spawn_subagent"):
            watch.failure("cli_tool_boundary", "second_agent", "Grok requested a subagent")
            return
        label = f"{name} {_text(raw.get('command') or raw.get('path') or raw) if isinstance(raw, dict) else ''}"
        steps.tools[identity] = (step_key(name, raw), label)
        watch.tool_started(identity, label)
        steps.tool_begun(identity, document.get("toolName"))
        return
    if kind == "tool_call_update" and identity:
        status = str(document.get("status") or "")
        if status not in ("completed", "failed"):
            watch.other_event()
            return
        step, label = steps.tools.pop(identity, (step_key(identity), "tool"))
        raw = document.get("rawOutput") if isinstance(document.get("rawOutput"), dict) else {}
        result = step_key(status, raw.get("exit_code"), raw.get("output_for_prompt"), document.get("content"))
        if steps.final_text and not steps.final_text.endswith("\n"):
            steps.final_text += "\n"  # Text before and after a tool both stay, as the other parsers keep theirs.
        watch.tool_finished(identity, step, result, label)
        steps.add("tool", label, status=status, exit_code=raw.get("exit_code"))
        code = raw.get("exit_code")
        steps.tool_row(identity, failed=status == "failed" or (type(code) is int and code != 0), exit_code=code,
                       status=status)
        return
    watch.other_event()


def claude_line(document: dict, watch: JobWatch, steps: _Steps) -> None:
    """Read the worker's job events, final reply and terminal facts."""
    if document.get("type") != "job":
        if document.get("job") is True and isinstance(document.get("result_shape"), dict):
            steps.result_shape = document["result_shape"]  # The worker's last line: its result facts.
            steps.note_usage(document.get("usage"), per_call=False)  # The SDK result's job totals (Source294).
        watch.other_event()
        return
    event = document.get("event")
    if event == "model":
        watch.model_event()
    elif event == "tool_start":
        watch.tool_started(str(document.get("id")), str(document.get("label") or ""))
        steps.tool_begun(str(document.get("id")), document.get("name"))
    elif event == "tool_done":
        label = str(document.get("label") or "")
        watch.tool_finished(str(document.get("id")), str(document.get("step")), str(document.get("result")), label)
        steps.add("tool", label, is_error=document.get("is_error"))
        steps.tool_row(str(document.get("id")), document.get("name"), failed=document.get("is_error") is True,
                       step=document.get("step"), is_error=document.get("is_error"))
    elif event == "turn":
        if not document.get("nested"):
            steps.note_model(document.get("model"))
        # Source341a: the facts go to the log only; the watch is not told (fix S2: a turn line is no event of its
        # own, so it moves none of the watch's judgements). `ms` is the response's stream time (fix S4).
        steps.turn_row(usage=document.get("usage"), stream_ms=document.get("ms"),
                       finish_reason=document.get("stop_reason"), model=document.get("model"),
                       nested=document.get("nested"))
    elif event == "retry":
        # failfact1: the worker's facts. Slice 5 (a): with the SDK's own error label, when it gave one.
        watch.retry(*failure_kind(document.get("kind"), document.get("http_status")), code=document.get("error"))
    elif event == "limit":
        from .account_facts import clean_limit, refusing
        facts = clean_limit(document)  # Source332a; review F1: a fact, never a failure by itself.
        if facts is not None:
            steps.rate_limits[facts.get("rate_limit_type", "any")] = facts
            if refusing(facts):
                steps.refused_limit = facts
        watch.other_event()
    elif event == "failure":
        if document.get("kind") == "rate_limit":
            from .account_facts import clean_limit, refusing
            facts = clean_limit(document)  # Review F1: the failure names the rejected event it came from.
            if refusing(facts):
                steps.refused_limit = facts
        code, reason = CLAUDE_ERRORS.get(str(document.get("kind")), ("provider_failed", "provider_failed"))
        watch.failure(code, reason, f"Claude reported {document.get('kind')}", http_status=document.get("api_error_status"))
    elif event == "approval":
        watch.failure("job_waiting_input", "approval_requested", "The CLI asked for approval")
    elif event == "result":
        piece = document.get("text")
        part, count = document.get("part"), document.get("parts")
        if part is None and count is None and steps.claude_result_count is None:
            steps.final_text = str(piece or "")
        elif (not steps.final_text and isinstance(piece, str) and piece
              and type(count) is int and count > 1 and type(part) is int and 0 <= part < count):
            if steps.claude_result_count is None:
                steps.claude_result_count = count
            if count == steps.claude_result_count:
                # A rolling capture can drop undelivered lines. Publish only after every index arrives.
                parts = steps.claude_result_parts
                parts.setdefault(part, piece)
                if len(parts) == count:
                    steps.final_text = "".join(parts[index] for index in range(count))
                    parts.clear()
    else:
        watch.other_event()


def antigravity_line(document: dict, watch: JobWatch, steps: _Steps) -> None:
    """Antigravity ``stream-json`` NDJSON events: ``init``, ``step_update``, ``result``."""
    event = str(document.get("event") or "")
    if event == "init":
        payload = document.get("init") if isinstance(document.get("init"), dict) else {}
        steps.note_model(payload.get("model"))
        watch.other_event()
        return
    if event == "step_update":
        su = document.get("step_update") if isinstance(document.get("step_update"), dict) else {}
        step_type = str(su.get("step_type") or "")
        state = str(su.get("state") or "")
        if step_type == "agent_response":
            watch.model_event()
            delta = su.get("text_delta")
            if isinstance(delta, str):
                steps.final_text += delta
            if state == "DONE" and isinstance(su.get("usage"), dict):
                steps.note_usage(su["usage"], per_call=True)
                steps.turn_row(usage=su["usage"])
            return
        if step_type == "tool":
            info = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
            name = str(su.get("tool_name") or info.get("name") or "tool")
            params = info.get("parameters")
            step_index = su.get("step_index")
            identity = f"step-{step_index}" if step_index is not None else step_key(name, params)
            detail = ""
            if isinstance(params, dict):
                detail = _text(
                    params.get("CommandLine")
                    or params.get("AbsolutePath")
                    or params.get("TargetFile")
                    or params.get("DirectoryPath")
                    or params.get("ToolName")
                    or params
                )
            label = f"{name} {detail}".strip()
            if state == "ACTIVE":
                if name in ("invoke_subagent", "define_subagent", "run_workflow"):
                    watch.failure("cli_tool_boundary", "second_agent", "Antigravity requested a subagent")
                    return
                if identity not in steps.tools:
                    steps.tools[identity] = (step_key(name, params), label)
                    watch.tool_started(identity, label)
                    steps.tool_begun(identity, name)
                else:
                    watch.other_event()
                return
            if state in ("DONE", "ERROR", "FAILED", "CANCELED"):
                step, stored_label = steps.tools.pop(identity, (step_key(name, params), label))
                output = info.get("output")
                err = su.get("error") or info.get("error")
                failed = state in ("ERROR", "FAILED", "CANCELED") or bool(err)
                result = step_key(state, output, err)
                if steps.final_text and not steps.final_text.endswith("\n"):
                    steps.final_text += "\n"
                watch.tool_finished(identity, step, result, stored_label)
                steps.add("tool", stored_label, status=state.lower())
                steps.tool_row(identity, name, failed=failed, step=step, status=state.lower())
                return
            watch.other_event()
            return
        if _approval(step_type):
            watch.failure("job_waiting_input", "approval_requested", "Antigravity asked for approval")
            return
        watch.other_event()
        return
    if event == "result":
        res = document.get("result") if isinstance(document.get("result"), dict) else {}
        status = str(res.get("status") or "")
        if isinstance(res.get("usage"), dict):
            steps.note_usage(res["usage"], per_call=False)
        response = res.get("response")
        if isinstance(response, str) and response:
            steps.final_text = response
        if status == "SUCCESS":
            watch.other_event()
        elif status == "WAITING":
            watch.failure("job_waiting_input", "approval_requested", "Antigravity waited for input")
        elif status in ("ERROR", "INVALID", "CANCELED", "INTERRUPTED"):
            _classify_error({"type": "error", "message": str(res.get("error") or status)}, watch, steps, terminal=True)
        else:
            watch.other_event()
        return
    watch.other_event()


PARSERS = {"codex": codex_line, "grok": grok_line, "claude-sdk": claude_line, "antigravity": antigravity_line}


def job_hard_seconds(limits: JobLimits, cancellation) -> float:
    """Source307b part 2: the job process's own time limit. With a hard end (a workflow step's), the step's
    cancellation ends the job there and follows a pause, and the watch judges the ceiling (a job still working gets
    more), so the process limit is only the last backstop: the longest a lease can be.
    Source327a (item 2): the same with no hard end (a job outside a workflow step). Before, that job's process limit
    was the ceiling itself, so it ended at one ceiling however well it was working; now its watch renews the
    ceiling while it is alive, and ends it by its window for new ground and its limit for working commands."""
    from .global_resource_contracts import MAX_RESOURCE_LEASE_DURATION_NS
    del cancellation
    return max(limits.ceiling_seconds, MAX_RESOURCE_LEASE_DURATION_NS / 1e9)


CODEX_TOOLS_SETTING = "cli_job_tools_codex"  # codextools1 (C): off by default; true gives Codex jobs AR's tools.


def tools_providers(settings) -> tuple:
    """Providers with AR tools enabled for a worker without a route override."""
    from .harness_settings import cli_toolset
    return tuple(provider for provider in TOOLS_PROVIDERS
                 if cli_toolset(settings, provider, "worker") in ("both", "ar"))


# STEP1-D (D1): how a Claude job names a tool of AR's one MCP server (claude_sdk_worker.CHAT_AR_SERVER + "__").
AR_TOOL_PREFIX = "mcp__ar__"
# STEP1-D (F4): the outcome of a CLI's own tool use that ended with an error: no failure word of the standard
# (log_failure.OUTCOME_KINDS), so the row is no failure; the job's real failure is its end row.
CLI_TOOL_ERROR = "returned_error"
TOOLS_PROVIDERS = ("claude-sdk", "codex", "grok", "antigravity")
MCP_TOOL_SECONDS = 660  # A CLI's wait for one call of AR's job tools: one image's limit (600 s) and a margin.


def job_tools_python() -> str | None:
    """Step 4b: the python3 that runs AR's tool bridge inside a job: the system's own under /usr (only /usr is bound
    into the sandbox), or None, and then a job has no AR tools."""
    return system_python()


def antigravity_denied_tools(*, reviewer: bool, internet: bool) -> frozenset[str]:
    """Built-in Antigravity tool names disallowed for this role and internet mode."""
    denied = set(ANTIGRAVITY_JOB_DISALLOWED)
    if reviewer:
        denied |= ANTIGRAVITY_MUTATING_TOOLS
    if not internet:
        denied |= ANTIGRAVITY_WEB_TOOLS
    return frozenset(denied)


def job_command(adapter, *, copy: Path, settings: JobSettings, prompt_inside: str, sdk_cli: str | None,
                reviewer: bool = False, hard_seconds: float | None = None, tools: str | None = None,
                chat: bool = False) -> list[str]:
    """`tools` (step 4b): the python3 that runs AR's tool bridge in this job, or None for no AR tools.
    `chat` (step 5a): a read-only account-agent turn, and `tools` is its bridge to AR's chat tools."""
    reviewer = reviewer or chat
    provider = adapter.provider_name
    effort = getattr(adapter, "reasoning_effort", None) or getattr(adapter, "_reasoning_effort", None)
    model = adapter.route.model
    timeout = 3900 if chat else MCP_TOOL_SECONDS
    bridge, argv = bridge_stdio(tools, chat)
    server = "{}" if tools is None else (
        "{ar={command=" + json.dumps(bridge) + ",args=" + json.dumps(argv, separators=(",", ":"))
        + f',required=true,startup_timeout_sec={settings.vendor_startup_seconds},tool_timeout_sec={timeout},'
        + 'default_tools_approval_mode="approve"}}')
    if provider == "codex" and sdk_cli is not None:
        from .codex_sdk_provider import sdk_command
        return sdk_command(adapter.executable, copy, model, effort, getattr(adapter, "service_tier", None),
                           sandbox="read-only" if reviewer else "workspace-write",
                           internet=settings.internet, server=server, read_tools_only=reviewer)
    if provider == "codex":
        command = [adapter.executable, "exec", "--json", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                   "--color", "never", "--cd", str(copy),
                   "--sandbox", "read-only" if reviewer else "workspace-write",
                   "--config", 'approval_policy="never"',
                   "--config", f"sandbox_workspace_write.network_access={'true' if settings.internet else 'false'}",
                   "--config", f'web_search="{"live" if settings.internet else "disabled"}"',
                   "--config", "features.multi_agent=false", "--config", "features.apps=false",
                   # A project-level .codex/config.toml in the copy can't add MCP servers: -c wins over every layer.
                   # Step 4b: the one server is AR's bridge, when the job has AR's tools.
                   "--config", "mcp_servers=" + server,
                   "--config", "features.multi_agent_v2=false", "--config", "agents.enabled=false",
                   "--config", "features.hooks=false",
                   "--config", 'model_provider="ar_codex_http"',
                   "--config", 'model_providers.ar_codex_http={name="OpenAI",wire_api="responses",'
                               'requires_openai_auth=true,supports_websockets=false}']
        if reviewer:
            command += ["--config", "features.shell_tool=false", "--config", "features.code_mode.enabled=false"]
        if effort is not None:
            command += ["--config", "model_reasoning_effort=" + json.dumps(effort)]
        if model != "configured-default":
            command += ["--model", model]
        if getattr(adapter, "service_tier", None) is not None:
            command += ["--config", "service_tier=" + json.dumps(adapter.service_tier)]
        return command + ["-"]
    if provider == "grok":
        from .native_cli_provider import GROK_BUILT_IN_TOOLS
        denied = (tuple(name for name in GROK_BUILT_IN_TOOLS if name not in GROK_READ_TOOLS and not (settings.internet and name in GROK_WEB_TOOLS))
                  if reviewer else GROK_JOB_DISALLOWED)
        # Grok CLI 1.0.97+ applies Linux Landlock to child MCP servers under `--sandbox read-only` and
        # `--sandbox workspace`, which blocks `/run/ar-job/bridge.{status,stderr}` writes and UNIX socket
        # connect to `/run/ar-job/tools.sock` (causing `response_before_list` / `bridge not started`).
        # When AR's MCP bridge is attached (`tools is not None`), disable Grok's inner sandbox; AR's outer
        # bwrap JobSandbox already enforces `--unshare-all`, `--cap-drop ALL`, `--remount-ro /`,
        # read-only copy binds for reviewer/chat, and the private network proxy.
        grok_sandbox = "disabled" if tools is not None else ("read-only" if reviewer else "workspace")
        command = [adapter.executable, "--cwd", str(copy), "--prompt-file", prompt_inside,
                   "--output-format", "streaming-json", "--sandbox", grok_sandbox,
                   "--always-approve",
                   "--no-memory", "--no-subagents", "--disallowed-tools",
                   ",".join(denied + (() if settings.internet else GROK_WEB_TOOLS)),
                   "--session-id", str(uuid.uuid4())]
        if not settings.internet:
            command.append("--disable-web-search")
        if model != "configured-default":
            command += ["--model", model]
        if effort is not None:
            command += ["--reasoning-effort", effort]
        return command
    if provider == "claude-sdk":
        worker = job_program("claude_sdk_worker.py")
        command = [adapter.executable, "-I", str(worker), "--job", "--model", model,
                   *(["--effort", effort] if effort else []), "--max-output-tokens", "32000",
                   # Claude's own per-request timeout is the job's hard limit; AR's watch does the live judging.
                   "--timeout-seconds", str(int(settings.limits.ceiling_seconds if hard_seconds is None
                                                else hard_seconds)),
                   "--proxy-port", str(PROXY_PORT)]
        if sdk_cli is not None:
            command += ["--cli-path", sdk_cli]
        if not settings.internet:
            command.append("--no-internet")
        if tools is not None:
            command += ["--mcp-startup-seconds", str(settings.vendor_startup_seconds)]
        if chat and tools is not None:
            return command + ["--chat-tools", tools]  # Step 5a: Read, Glob, Grep and AR's bridge, nothing else.
        if reviewer:
            command.append("--read-only")
        if tools is not None:
            command += ["--job-tools", tools]  # Step 4b: AR's bridge, its only MCP server.
        return command
    if provider == "antigravity":
        denied = set(antigravity_denied_tools(reviewer=reviewer, internet=settings.internet))
        if reviewer:
            denied.update(("command(*)", "write_file(*)"))
        if not settings.internet:
            denied.update(("read_url(*)", "execute_url(*)"))
        agy_settings = {"permissions": {"deny": sorted(denied)}}
        limit_seconds = max(1, int(settings.limits.ceiling_seconds if hard_seconds is None else hard_seconds))
        command = [
            adapter.executable,
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--disable-slash-commands",
            "--dangerously-skip-permissions",
            "--print-timeout", f"{limit_seconds}s",
            "--settings", json.dumps(agy_settings, separators=(",", ":")),
        ]
        if model != "configured-default":
            command += ["--model", model]
        if effort is not None:
            command += ["--effort", effort]
        return command
    raise ValueError("unknown CLI for a job")


def prompt_tokens(usage: dict) -> int:
    """A job's prompt size the way brain mode counts it: Claude reports cache reads and writes beside input_tokens;
    Codex's cached_input_tokens is already inside its input_tokens."""
    return int(sum(usage.get(key) or 0 for key in PROMPT_KEYS if type(usage.get(key)) in (int, float)))


PROMPT_KEYS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "cache_read_tokens")
SOCKET_PATH_MAX = 107  # A Unix socket path's bytes; sun_path is 108 with the closing NUL.


def proxy_socket_fits(job_root: Path) -> bool:
    """The job's proxy socket (JobSandbox.proxy_socket: <job root>/run/proxy.sock) fits Linux's limit."""
    return len(os.fsencode(str(Path(job_root).absolute() / "run" / "proxy.sock"))) <= SOCKET_PATH_MAX


def _job_ran(kind, error, trace) -> bool:
    """Source318a: an error that leaves run_cli_job after the CLI was started carries `job_ran`, so the caller keeps
    the run and what it changed instead of dropping it as a job that never ran."""
    if error is not None:
        try:
            error.job_ran = True
        except AttributeError:
            pass
    return False


def _answered_before_list(provider, document, server):
    """Only the worker's admission can qualify output. Draining stdout cannot grant admission."""
    if server is None:
        return False
    if provider == "antigravity":
        ready = getattr(server, "catalog_ready", None)
        if not isinstance(ready, threading.Event):
            return False
        if ready.is_set():
            return False
        event = document.get("event")
        if event == "result":
            return True
        if event == "step_update":
            su = document.get("step_update")
            return isinstance(su, dict) and su.get("step_type") not in (None, "user_input")
        return False
    if provider == "grok" and getattr(server, "guard_inference", False) is not True:
        ready = getattr(server, "catalog_ready", None)
        if not isinstance(ready, threading.Event) or ready.is_set():
            return False
        return document.get("type") in ("thought", "text", "tool_call", "usage", "end")
    if getattr(server, "guard_inference", False) is not True:
        return False
    error = document.get("error")
    if (server.inference_refused.is_set() or document.get("event") == "response_before_list"
            or isinstance(error, dict) and error.get("code") == "response_before_list"):
        return True
    if server.inference_permitted:
        return False
    kind = document.get("type")
    if provider == "claude-sdk":
        return kind == "job" and document.get("event") in ("model", "turn", "tool_start", "result")
    if provider == "grok":
        return kind in ("thought", "text", "tool_call", "usage", "end")
    item = document.get("item")
    return kind == "turn.completed" or (isinstance(item, dict) and item.get("type") in (
        "agent_message", "reasoning", "todo_list", "command_execution", "file_change", "mcp_tool_call", "web_search"))


def effective_discovery_seconds(seconds: int, *, cold_start: bool = False) -> int:
    """CLI11: the tool-discovery wait a job uses. An explicit short override (under 20s, for fast timeout tests) is
    kept; otherwise the wait is at least 45s, so a cold-start vendor can finish booting and list AR's tools.
    CLI14: `cold_start` (a first Antigravity or Grok use that records startup, right after a restart, when the page
    cache is cold) raises the floor to 120s, matching the cold budget Claude and Codex get from master discovery."""
    if seconds < 20:
        return seconds
    return max(seconds, 120 if cold_start else 45)


def run_cli_job(adapter, *, copy: Path, prompt: str, job_root: Path, settings: JobSettings = JobSettings(),
                cancellation=None, on_state: Callable[[dict], None] | None = None,
                learned: tuple[float | None, float | None] = (None, None), reviewer: bool = False,
                tmp_files: dict[str, bytes] | None = None, job_tools=None, chat_tools=None, view_only=False,
                hidden_files: tuple = (), extra_read_only: tuple = (), record_startup=False,
                on_catalog_ready=None, master_chat=False) -> JobOutcome:
    """One CLI, one session, one job. `job_root` holds the private home, /tmp, the proxy socket and the records.
    `reviewer`: the copy is read-only (the OS refuses writes), the CLI runs in its own read-only mode, no diff.
    `job_tools` (step 4b): `job_tools(socket, copy, deadline)` makes the job's tool server (job_tool_server); it is
    started before the CLI and stopped as soon as the CLI ends (an image being made is cancelled on a Stop or a cut),
    and on every way out. Reviewers receive their read-only role catalog.
    `chat_tools` (step 5a): Rocko's chat turn. `copy` is the chat's own project folder, read-only as a reviewer's;
    `chat_tools(socket, copy, deadline)` makes the turn's chat tool server, run as a job's.
    `hidden_files` (line 5a): files of a chat turn's folder the CLI sees empty (secret-looking names).
    `extra_read_only` (line 5a): more folders a chat turn reads, each read-only at its own path (a master chat's
    src and config beside the copy)."""
    from .native_cli_provider import _run_bounded_process
    started_ns = time.time_ns()  # A sign-in completed after this moment is not judged by this job's reply.
    provider = adapter.provider_name
    if provider not in PARSERS:
        raise ValueError("own-tools mode supports Codex, Grok, Claude and Antigravity")
    if not adapter.process_group_recovery_supported or not JobSandbox.available():
        raise SandboxUnavailable("Own-tools mode needs the Linux sandbox; this CLI stays in brain mode")
    if prepare := getattr(adapter, "prepare_profile", None):
        prepare()
    copy, job_root = Path(copy).absolute(), Path(job_root).absolute()
    # Master chat turns, workflow steps and sub-orchestrators all honor saved discovery_seconds with a 45s floor:
    # a cold-start vendor (boot plus MCP tools/list) can take longer than 20s right after a restart.
    # CLI14: Antigravity and Grok get no master discovery startup budget, so their cold first use (record_startup)
    # gets a 120s floor instead.
    cold_start = bool(record_startup and provider in ("antigravity", "grok"))
    discovery_seconds = effective_discovery_seconds(settings.discovery_seconds, cold_start=cold_start)
    if settings.discovery_seconds < discovery_seconds:
        settings = replace(settings, discovery_seconds=discovery_seconds)
    if reviewer and not view_only and settings.internet:
        settings = replace(settings, internet=False)
    chat = chat_tools is not None or view_only
    if chat:
        if job_tools is not None:
            raise ValueError("A read-only view requires a single tool server")
        reviewer, job_tools = True, chat_tools  # Read-only like a reviewer; its tool server is the chat's.
    elif hidden_files or extra_read_only:
        raise ValueError("files are hidden and extra folders bound only for a chat turn")
    tools_python = job_tools_python() if job_tools is not None else None
    if job_tools is not None and tools_python is None:
        raise SandboxUnavailable("AR's tool bridge needs the system python3 inside the sandbox")
    own_hosts = settings.off_hosts(provider)
    if not own_hosts:
        raise SandboxUnavailable("This CLI's own-hosts list is empty, so a job could not reach its model; add its "
                                 "model and sign-in hosts in Settings, or clear the list to use the defaults")
    if not proxy_socket_fits(job_root):
        raise SandboxUnavailable("The job folder is too deep for its network socket (Linux allows "
                                 f"{SOCKET_PATH_MAX} bytes); move AR's state folder to a shorter path")
    records = job_root / "records"
    records.mkdir(parents=True, exist_ok=True, mode=0o700)
    login_variable = adapter.login_environment_name
    if provider == "antigravity":
        home_dir = adapter.environment.get("HOME")
        # Match login_back_after_restart's lock folder: the top directory of LOGIN_FILES["antigravity"] (.gemini).
        login_dir = str(Path(home_dir) / LOGIN_FILES[provider].split("/", 1)[0]) if home_dir else None
        login_file = Path(home_dir) / LOGIN_FILES[provider] if home_dir else None
    else:
        login_dir = adapter.environment.get(login_variable) if login_variable else None
        login_file = Path(login_dir) / LOGIN_FILES[provider].split("/", 1)[1] if login_dir else None
    sdk_cli = None
    programs: list[Path] = [job_program("native_cli_launch.py")]
    from contextlib import ExitStack
    with ExitStack() as stack:
        from .codex_sdk_provider import selected_sdk
        codex_sdk = selected_sdk(adapter)
        if codex_sdk is not None:
            python, cli = stack.enter_context(codex_sdk.execution())
            executable, sdk_cli = str(python), str(cli)
            programs += [python.parent.parent, job_program("codex_sdk_worker.py")]
            own_programs = [cli.parent]
        elif provider == "claude-sdk" and getattr(adapter, "managed_sdk_state_root", None) is not None:
            from .claude_sdk_runtime import ClaudeSdkRuntimeStore
            python, cli = stack.enter_context(ClaudeSdkRuntimeStore(adapter.managed_sdk_state_root).execution())
            executable, sdk_cli = str(python), str(cli)
            programs += [Path(python).parent.parent, job_program("claude_sdk_worker.py")]
            # Source320a: the job can see the whole runtime, but only the bundled CLI's folder is the CLI's own. The
            # runtime is a Python made with copies, and the python a job's own commands find first on their PATH is
            # that copy: taken for the CLI, a job's test run was never a tool (not progress, and never a working
            # command). The worker itself is known by its command line.
            own_programs = [Path(cli).parent]
        elif getattr(adapter, "managed_cli_state_root", None) is not None:
            # F5: non-SDK CLI jobs (Grok, or Codex without SDK) use the activated CLI release, matching brain mode.
            from .native_cli_runtime import NativeCliRuntimeStore
            store = NativeCliRuntimeStore(adapter.managed_cli_state_root)
            try:
                executable = stack.enter_context(store.execution("cli." + provider, adapter.executable))
            except BlockingIOError as error:
                raise SandboxUnavailable("CLI release activation is in progress; retry the request.") from error
            programs.append(Path(executable).resolve().parent.parent)
            own_programs = [programs[-1]]
        else:
            executable = adapter.executable
            # The folder that holds the program and its runtime (bin/ and resources/ beside it).
            programs.append(Path(executable).resolve().parent.parent)
            own_programs = [programs[-1]]
        if login_file is not None and not LOGIN_LIVE[provider]:
            # One job per copied login across processes (rotating refresh tokens): the app's brain-mode calls on
            # this login take the same lock shared, and wait while a job runs (a Phase 3 limit).
            from .native_cli_retention import cli_login_use
            stack.enter_context(cli_login_use(login_dir, exclusive=True, cancelled=cancellation))
        agy_denied = (
            tuple(sorted(antigravity_denied_tools(reviewer=reviewer, internet=settings.internet)))
            if provider == "antigravity"
            else ()
        )
        box = JobSandbox(provider=provider, copy=copy, job_root=job_root, program_paths=tuple(programs),
                         login_file=login_file, login_variable=login_variable,
                         protected=_protected_paths(login_dir), read_only_copy=reviewer,
                         trace_bridge=chat and tools_python is not None, job_tools=tools_python is not None, bridge_python=tools_python, hidden_files=tuple(hidden_files),
                         extra_read_only=tuple(extra_read_only), vendor_startup_seconds=settings.vendor_startup_seconds,
                         antigravity_denied_tools=agy_denied)
        stack.callback(box.remove)  # The private home, /tmp and the socket go whatever happens; records stay.
        try:
            box.prepare()
        except OSError as error:
            raise SandboxUnavailable("AR could not prepare the private job sandbox") from error
        login_saved = box.login_copy_record()
        if login_saved is not None:
            # Source319a: a copied login's two keys, in the run's own records before the CLI starts. If AR's process
            # ends under the job, the next start can tell from them whether the job refreshed its copy.
            (records / LOGIN_COPY_RECORD).write_text(json.dumps(login_saved), encoding="utf-8")
        proxy_records: list[dict] = []
        proxy = JobProxy(box.proxy_socket, mode="public" if settings.internet else "allowlist",
                         allowed_hosts=own_hosts, model_hosts=own_hosts, login_hosts=LOGIN_HOSTS[provider],
                         catalog_model_hosts=OFF_HOSTS_SEED[provider] - LOGIN_HOSTS[provider],
                         on_record=proxy_records.append)
        try:
            proxy.start()
        except OSError as error:
            raise SandboxUnavailable("The job sandbox network proxy could not start") from error
        stack.callback(proxy.close)
        # Source320a: the route's window for new ground is read here, by the job itself, so no caller can leave it out.
        window, window_basis = learned_job_window(adapter, settings.limits)
        # Only installed paths identify agents. A project script can have any basename.
        trusted = {str(Path(file).resolve()): name for name in ("codex", "claude", "grok", "agy")
                   if (file := shutil.which(name, path="/usr/local/bin:/usr/bin:/bin"))}
        if sdk_cli or provider != "claude-sdk":
            trusted[str(Path(sdk_cli or executable).resolve())] = provider.removesuffix("-sdk")
        for script in programs:
            if script.name in ("claude_sdk_worker.py", "codex_sdk_worker.py") and script.is_file():
                trusted[str(script.resolve())] = script.name
        watch = JobWatch(agent_programs=tuple(trusted.items()), limits=settings.limits, proxy=proxy, on_state=on_state, provider=provider, learned_quiet=learned[0],
                         learned_warning=learned[1], window=window, window_basis=window_basis,
                         program_roots=tuple(str(p) for p in own_programs if Path(p).is_dir()))
        steps = _Steps()
        steps.job = job_root.name  # Source341a: AR's own folder name for this run (its log rows carry it).
        parse = PARSERS[provider]
        prompt_bytes = prompt.encode("utf-8")
        prompt_inside = "/tmp/ar-job-prompt.txt"
        (job_root / "tmp" / "ar-job-prompt.txt").write_bytes(prompt_bytes)
        for name, data in (tmp_files or {}).items():  # Phase 2: the handoff and the full test output, as files.
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name) or name == "ar-job-prompt.txt":
                raise ValueError("a job file name must be a plain short name")
            (job_root / "tmp" / name).write_bytes(data)
        bound = adapter if executable == adapter.executable else _with_executable(adapter, executable)
        hard_seconds = job_hard_seconds(settings.limits, cancellation)  # Source307b part 2
        from .model_cancellation import cancellation_deadline_unix_ns
        from .step_lease import current as current_step_lease
        watch.lease = current_step_lease()
        watch.hard_end = lambda: cancellation_deadline_unix_ns(cancellation)
        command = job_command(bound, copy=copy, settings=settings, prompt_inside=prompt_inside, sdk_cli=sdk_cli,
                              reviewer=reviewer, hard_seconds=hard_seconds, tools=tools_python, chat=chat)
        server = None
        if tools_python is not None:
            try:
                server = job_tools(box.tools_socket, copy, time.monotonic() + hard_seconds)
            except ModelExecutionCancelled:
                raise
            except (OSError, ValueError, RuntimeError) as error:
                raise SandboxUnavailable("AR could not prepare the tool catalog for this job") from error
            steps.ended = getattr(server, "ended", None)  # STEP1-D (D1)
            if chat and hasattr(server, "on_card"):
                server.on_card = watch.hold_card  # 5b: a card held in the chat's call is the watch's pulse.
            stack.callback(server.stop)  # Every way out; the first stop below is the one that counts.
            try:
                server.start()
            except (OSError, RuntimeError) as error:
                raise SandboxUnavailable("AR's tool server could not start in this sandbox") from error

        bridge_refused = False
        sdk_state = {"sdk_mcp_status": None, "sdk_last_event": None}
        sdk_event_ns = None
        watchdog_evidence = {}
        parent_times = {} if box.trace_bridge else None

        def discovery_evidence():
            now = time.monotonic_ns()
            children = watch.discovery_children()
            # A managed vendor can be alive while its SDK is still waiting for initialize.
            # The watch matched the installed vendor executable independently of the worker.
            observed = (int(watch.vendor_started_at * 1e9) if watch.vendor_started_at is not None else
                        now if children["agent_process_seen"] else None)
            evidence = box.bridge_evidence(parent_times, vendor_seen_ns=observed)
            return {**evidence, **sdk_state, **children, "prompt_bytes": len(prompt_bytes),
                    "startup_stage": watch.startup_stage, "discovery_from_vendor": master_chat,
                    "discovery_wait_seconds": discovery_seconds,
                    "sdk_last_event_age_ms": None if sdk_event_ns is None else max(0, (now - sdk_event_ns) // 1_000_000)}

        def capture_discovery():
            watchdog_evidence.update(discovery_evidence())

        agy_denied_set = frozenset(agy_denied)
        agy_pending_denied: dict[str, str] = {}
        def line(raw: bytes) -> None:
            nonlocal bridge_refused, sdk_event_ns
            if not raw.strip():
                return
            try:
                document = loads_bounded_json(raw, max_bytes=len(raw) + 1)
            except (ValueError, UnicodeDecodeError):
                watch.other_event()
                return
            if not isinstance(document, dict):
                watch.other_event()
                return
            try:
                if provider == "claude-sdk" and document.get("type") == "job" and document.get("event") == "sdk_discovery":
                    tag = document.get("kind")
                    sdk_state["sdk_last_event"] = tag if isinstance(tag, str) and re.fullmatch(
                        r"(?:system\.(?:init|api_retry|status|hook_started|hook_response|hook_progress)|"
                        r"stream\.(?:ping|message_start|content_block_start|content_block_delta|message_delta)|"
                        r"[A-Z][A-Za-z]{0,30}(?:Message|Event))", tag) else "other"
                    if document.get("mcp") in ("pending", "connected", "missing", "failed", "disabled", "needs-auth", "unknown"):
                        sdk_state["sdk_mcp_status"] = document["mcp"]
                    stamp = document.get("at_ns")
                    sdk_event_ns = stamp if type(stamp) is int and 0 < stamp <= time.monotonic_ns() else time.monotonic_ns()
                    return
                if box.trace_bridge and provider != "claude-sdk" and not watchdog_evidence:
                    tag = document.get("event") if provider == "antigravity" else document.get("type")
                    if tag in ("thread.started", "turn.started", "item.started", "item.completed", "turn.completed",
                               "turn.failed", "error", "init", "text", "tool_call", "tool_result", "result", "step_update"):
                        sdk_state["sdk_last_event"] = tag
                        sdk_event_ns = time.monotonic_ns()
                item = document.get("item")
                event_error = document.get("error")
                if isinstance(event_error, dict) and event_error.get("code") == "cli_config_refused":
                    watch.failure("cli_job_failed", "config_refused", "Codex refused the job's tool configuration")
                    return
                if (isinstance(event_error, dict) and event_error.get("code") == "cli_tool_boundary"
                        or document.get("type") == "job" and document.get("event") == "boundary_refused"):
                    watch.failure("cli_tool_boundary", "disallowed_tool", "The CLI reported disallowed native activity")
                    return
                if server is not None and document.get("type") == "job" and document.get("event") == "bridge_refused":
                    bridge_refused = "cli_refused"
                    state = document.get("check")
                    if provider == "claude-sdk" and state in ("missing", "failed", "disabled", "needs-auth"):
                        bridge_refused = "sdk_" + state
                    watch.failure("cli_tool_bridge_unavailable", "bridge_refused", "The CLI refused AR's tool server")
                    return
                if (server is not None and isinstance(item, dict) and item.get("type") == "mcp_tool_call"
                        and item.get("server") == "ar" and item.get("status") in ("failed", "declined")
                        and not server.counts["calls"]):
                    bridge_refused = "cli_call_refused"
                    watch.failure("cli_tool_bridge_unavailable", "bridge_refused", "The CLI refused AR's tool server")
                    return
                if provider == "grok" and document.get("type") == "tool_call":
                    if grok_tool_refused(document.get("toolName") or document.get("title"), settings, reviewer):
                        watch.failure("cli_tool_boundary", "disallowed_tool", "Grok used a tool outside this role")
                        return
                if provider == "codex" and isinstance(item, dict):
                    kind = item.get("type")
                    if (kind in ("collab_tool_call", "collab_agent_tool_call", "sub_agent_activity")
                            or reviewer and kind in ("command_execution", "file_change")
                            or not settings.internet and kind == "web_search"
                            or kind == "mcp_tool_call" and (server is None or item.get("server") != "ar")):
                        watch.failure("cli_tool_boundary", "disallowed_tool", "Codex used a tool outside this role")
                        return
                if provider == "antigravity":
                    ev = document.get("event")
                    if ev == "step_update":
                        su = document.get("step_update") if isinstance(document.get("step_update"), dict) else {}
                        if su.get("step_type") == "tool":
                            tool_state = su.get("state")
                            info = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
                            name = str(su.get("tool_name") or info.get("name") or "")
                            step_key_id = str(su.get("step_index") if su.get("step_index") is not None else name)
                            if name in agy_denied_set:
                                if tool_state == "ACTIVE":
                                    agy_pending_denied[step_key_id] = name
                                elif tool_state in ("DONE", "ERROR", "FAILED", "CANCELED"):
                                    agy_pending_denied.pop(step_key_id, None)
                                    err_obj = info.get("error") if isinstance(info.get("error"), dict) else {}
                                    err_msg = str(err_obj.get("message") or su.get("error") or "")
                                    token = box.antigravity_hook_token
                                    hook_denied = (
                                        tool_state in ("ERROR", "FAILED")
                                        and err_obj.get("type") == "TOOL_ERROR"
                                        and "tool call denied by pre-tool hook:" in err_msg.lower()
                                        and bool(token)
                                        and token in err_msg
                                    )
                                    if not hook_denied:
                                        watch.failure("cli_tool_boundary", "disallowed_tool", "Antigravity used a tool outside this role")
                                        return
                    elif ev == "result" and agy_pending_denied:
                        watch.failure("cli_tool_boundary", "disallowed_tool", "Antigravity disallowed tool ended without hook denial")
                        return
                if _answered_before_list(provider, document, server):
                    watch.failure("cli_tool_bridge_unavailable", "response_before_list",
                                  "The agent began answering before AR delivered its tool list")
                    return
                parse(document, watch, steps)
            except Exception as noted:
                # Source326a (F2): an event its parser cannot take (a number too large to count, a field of the
                # wrong kind) is counted like a line that is not JSON, and the job goes on. Before, the error ended
                # the job. A stop a parser asks for is no error (watch.failure) and is raised as before.
                note_failure("cli_job.event_parse_failed",
                             "An event line from the CLI could not be taken; it was counted as other, the job went on.",
                             component="cli_job_runner", error=noted, code="event_unparsed", provider=provider)
                watch.other_event()

        # Step 5a: a chat turn's folder is the chat's own project, not a job copy: it has no copy record.
        copy_record = {"base": None} if chat else read_job_copy_record(copy)
        base = copy_record["base"]
        error: BaseException | None = None
        process = None
        started = time.monotonic()
        stack.push(_job_ran)  # Source318a: from here on the CLI is started, or about to be.
        login_word: list[str] = []

        def login_back() -> str:
            # Source323a (A1): the copy-back, tried once on every way out from here on, an error of any kind
            # included, and always before box.remove (this is registered after it, so it runs first). When it fails
            # or raises, the home stays, unopened: a later look takes the refreshed copy back, then removes it.
            if not login_word:
                login_word.append("failed")
                box.keep_home = True
                try:
                    login_word[0] = box.finish_login()
                except Exception as noted:
                    note_failure("cli_job.login_back_failed",
                                 "The job's refreshed login could not be taken back at its end; the home folder stays.",
                                 component="cli_job_runner", error=noted, code="login_finish_failed",
                                 provider=provider)
                box.keep_home = login_word[0] == "failed"
            return login_word[0]
        stack.callback(login_back)
        try:
            # Source317a: the signals that can end this job (its workflow's limit) ask its watch first. Handed over
            # inside this try, so however the job ends, the finally below stops the watch vouching for it.
            from .model_call_watch import attach_watch
            attach_watch(cancellation, watch)
            # The proxy gives discovery a head start. A CLI may need the network to initialize MCP.
            if isinstance(getattr(server, "catalog_ready", None), threading.Event):
                server.guard_inference = provider not in ("antigravity", "grok")
                server.discovery_seconds = discovery_seconds
                box.guard_catalog(sdk_worker=provider == "claude-sdk" or codex_sdk is not None,
                                  discovery_seconds=discovery_seconds)
                if box.managed_catalog_hooks:
                    proxy.worker_hooks_ready = server.worker_hooks_ready
                if provider == "codex" and codex_sdk is None:
                    command[command.index("features.hooks=false")] = "features.hooks=true"
                proxy.catalog_ready = server.catalog_ready
                if server.guard_inference:
                    watch.inference_refused = server.inference_refused
                watch.catalog_delivery_failed = getattr(server, "catalog_delivery_failed", None)
                watch.capture_discovery = capture_discovery
                watch.on_catalog_ready = on_catalog_ready
                watch.start_discovery(box.startup_stamps if master_chat and provider not in ("antigravity", "grok") else None,
                                      discovery_seconds)
            if provider == "grok":
                job_stdin = b""
            elif provider == "antigravity":
                job_stdin = (json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False).encode("utf-8") + b"\n")
            else:
                job_stdin = prompt_bytes
            process = _run_bounded_process(
                command, stdin_bytes=job_stdin, cwd=copy,
                environment=box.environment(), timeout_seconds=hard_seconds,
                cancellation=cancellation, on_stdout_line=line, contain_process_tree=True,
                watch=watch, sandbox=box, rolling_output=True, startup_times=parent_times)
            watch.named_stop()
            if process.returncode not in (0, None):
                # Source326a: a CLI that exits with an error is not waited for (the process loop stops at once), so
                # the lines it printed as it exited may not have been read yet. They go through the same handler
                # here, and the watch is asked once more: a failure the CLI named in its last line keeps its own
                # code and stop word, and is not taken for a process that just ended.
                # (F1) Which lines: the capture's own count of the kept lines it never handed over, the last ones.
                unread = process.stdout_lines[len(process.stdout_lines) - process.stdout_unread:]
                if process.stdout_dropped_untold:
                    # (Review F7) Lines the capture dropped during its last drain, which nobody was told about:
                    # the same "lines dropped" line the owner gets while the job runs, before the lines kept.
                    line(b'{"type":"ar.line_dropped","count":%d}' % process.stdout_dropped_untold)
                for raw, _ in unread:
                    line(raw)
                try:
                    watch.named_stop()
                except ModelProviderError as named:
                    named.captured_process = process
                    raise
        except (ModelProviderError, ModelExecutionCancelled) as caught:
            error = caught
            process = getattr(caught, "captured_process", None)
        finally:
            watch.job_ended()  # Source317a: a job that has ended is never vouched for.
            if server is not None:
                server.stop()  # Step 4b: the CLI has ended (or was stopped): its image, if any, is cancelled now.
        cancel_reason = None
        if isinstance(error, ModelExecutionCancelled):
            from .model_cancellation import cancellation_cause
            cancel_reason = cancellation_cause(cancellation) or "cancelled"
        login = login_back()  # Source323a (A1): on "failed" the job's diff and records are still made below.
        if login != "failed":
            box.remove_home()  # A copied login and the job's session files go now, before anything else runs.
        if (getattr(error, "code", None) in ("cli_start_failed", "cli_permission_denied", "cli_not_found", "cli_start_busy")
                and process is None and not (server and server.counts["calls"])
                and not (cancellation and cancellation.is_set())):
            raise SandboxUnavailable(f"The CLI could not start ({error.code}): {error}") from error
        stopped = getattr(error, "watch_reason", None)

        def refused(check):
            return ToolDiscoveryRefused(check, round((time.monotonic() - started) * 1000),
                                        process.returncode if process else None, getattr(server, "discovery_stage", None),
                                        proxy.discovery_evidence(), watchdog_evidence or discovery_evidence())

        if (stopped == "config_refused"
                and not (server and (server.counts["calls"] or getattr(server, "catalog_ready", None) and server.catalog_ready.is_set()))):
            raise refused("config_refused")
        if (watch.inference_refused is not None and proxy.worker_hooks_missing.is_set()
                and not server.counts["calls"] and not isinstance(error, ModelExecutionCancelled)
                and not (cancellation and cancellation.is_set())):
            raise refused("catalog_hooks_missing")
        unqualified_exit = (watch.inference_refused is not None and error is None and process and process.returncode == 0
                            and server.catalog_ready.is_set() and not server.inference_permitted)
        if ((unqualified_exit or stopped == "response_before_list" or watch.inference_refused is not None and watch.inference_refused.is_set())
                and not server.counts["calls"] and not isinstance(error, ModelExecutionCancelled)
                and not (cancellation and cancellation.is_set())):
            raise refused("response_before_list")
        delivery_failure = getattr(server, "catalog_delivery_failed", None)
        undelivered = delivery_failure is not None and delivery_failure.is_set()
        if (isinstance(getattr(server, "catalog_ready", None), threading.Event) and not server.counts["calls"]
                and not server.catalog_ready.is_set() and (bridge_refused or undelivered or error is None
                    or stopped in ("startup_stalled", "bridge_refused", "list_undelivered", "provider_failed", "approval_requested"))
                and not isinstance(error, ModelExecutionCancelled) and not (cancellation and cancellation.is_set())):
            if process and process.returncode == 125 and b"AR tool server socket is unreachable" in process.stderr:
                raise SandboxUnavailable("AR's tool server socket is unreachable inside the sandbox")
            if process and process.returncode:
                if process.stderr.startswith(b"bwrap:"):
                    raise SandboxUnavailable("The Linux job sandbox could not start: " +
                                             process.stderr.decode("utf-8", "replace").splitlines()[0][:240])
                if process.returncode == 126 and (b"Native CLI network forwarder could not start" in process.stderr
                        or b"Native CLI executable could not be started" in process.stderr):
                    raise SandboxUnavailable("The in-sandbox CLI launcher could not start the network forwarder or agent")
            if stopped == "bridge_refused" and not bridge_refused and getattr(server, "discovery_stage", None) in (
                    "list_requested", "list_undelivered"):
                check = "list_delivery_timeout"
            elif stopped == "list_undelivered" or undelivered:
                check = "list_undelivered"
            elif bridge_refused:
                check = bridge_refused
            elif stopped == "bridge_refused":
                check = "discovery_timeout"
            elif stopped in ("startup_stalled", "provider_failed", "approval_requested"):
                check = stopped
            else:
                check = "cli_exited" if process and process.returncode else "cli_finished"
            raise refused(check)
        diff = {"base": base, "skipped": "reviewer: the copy was read-only"} if reviewer else \
            job_diff(box, records, base, far_seconds=settings.limits.ceiling_seconds, cancellation=cancellation)
        summary = watch.summary()
        if record_startup and box.trace_bridge:
            vendor_ns = None if watch.vendor_started_at is None else int(watch.vendor_started_at * 1e9)
            summary["startup_times"] = box.startup_times(parent_times, vendor_ns)
        summary["seconds"] = round(time.monotonic() - started, 3)
        returncode = None if process is None else process.returncode
        if error is None and returncode == 0 and steps.claude_result_parts:
            error = ModelProviderError("invalid_response", "Claude's job reply was incomplete")
        code = None if error is None else getattr(error, "code", type(error).__name__)
        ok = error is None and returncode == 0
        if ok and codex_sdk is not None:
            codex_sdk.note_served(executable)
        if error is None and returncode not in (0, None):
            code = "cli_exit_error"
            if summary.get("failure") is None:  # failfact1 fix round (2): the CLI's process really exited.
                summary["failure"] = {"failure_kind": "cli_exit", "http_status": None, "attempts": 1,
                                      "attempt_seconds": [summary["seconds"]]}
        outcome = JobOutcome(
            provider=provider, ok=ok, code=code, stopped_by=getattr(error, "watch_reason", None),
            message=None if error is None else str(error)[:500], final_text=steps.final_text[-20000:],
            returncode=returncode, watch=summary, steps=list(steps.rows),
            proxy={**proxy.signal(), "hosts": dict(proxy.hosts), "refusal_counts": proxy.refusal_counts,
                   **({"discovery": proxy.discovery_evidence()} if proxy.catalog_ready is not None else {}),
                   "refusals": [row for row in proxy_records if row.get("outcome") == "refused"][-10:]},
            diff=diff, login=login, records=str(records),
            role="chat" if chat else "reviewer" if reviewer else "worker",
            copy_seconds=copy_record.get("seconds"), copy_parts=copy_parts(copy_record),
            context=_context_report(adapter, provider, steps),
            cancel_reason=cancel_reason, limits=tuple(steps.rate_limits.values()), refused_limit=steps.refused_limit,
            session_text=steps.final_text if chat else "")
        (records / "job.json").write_text(json.dumps({
            **_saved_outcome(outcome), "prompt_sha256": hashlib.sha256(prompt_bytes).hexdigest(),
            "command_flags": [part for part in command if str(part).startswith("-")][:60]},
            indent=1, default=str), encoding="utf-8")
        if process is not None:
            (records / "stdout-tail.jsonl").write_bytes(process.stdout[-2 * 1024 * 1024:])
            (records / "stderr-tail.txt").write_bytes(process.stderr[-256 * 1024:])
        try:
            _note_sign_in(adapter, outcome, started_ns)
        except Exception as noted:
            note_failure("cli_job.sign_in_record_failed",
                         "The job's reply could not confirm or clear the saved sign-in; Settings shows it as before.",
                         component="cli_job_runner", error=noted, code="sign_in_not_recorded")
        _note_job(adapter, outcome)
        return outcome


def _note_sign_in(adapter, outcome: JobOutcome, started_ns: int) -> None:
    """A guided sign-in is confirmed by a job's reply as by a direct call (native_cli_provider._execute_pinned): a
    success verifies it and a signed-out stop clears it. Any other failure says nothing about the sign-in, so it is
    never passed on (record_cli_reply would drop an unverified sign-in for it)."""
    from .native_cli_auth import record_cli_reply
    from .native_cli_provider import ANSWERING_MODEL_TRANSPORTS
    root = getattr(adapter, "managed_cli_state_root", None) or getattr(adapter, "managed_sdk_state_root", None)
    transport = ANSWERING_MODEL_TRANSPORTS.get(adapter.provider_name)
    signed_out = outcome.stopped_by == "signed_out"
    if root is None or transport is None or not (outcome.ok or signed_out):
        return
    record_cli_reply(root, transport, adapter.environment, started_ns, failed=not outcome.ok, signed_out=signed_out)


def _context_report(adapter, provider: str, steps: _Steps) -> dict:
    """What the CLI itself reported about its window. Claude's window goes to route_limits through the adapter's own
    recorder (the store brain mode reads); nothing is ever guessed. Never fails the job."""
    window, model = None, None
    rows = (steps.result_shape or {}).get("model_usage") if provider == "claude-sdk" else None
    if isinstance(rows, list) and rows:
        # The answering model: the row that produced the most output (background helpers produce little).
        main = max((r for r in rows if isinstance(r, dict) and isinstance(r.get("numbers"), dict)),
                   key=lambda r: r["numbers"].get("outputTokens") or 0, default=None)
        if main is not None:
            model = main.get("model")
        if main is not None and type(main["numbers"].get("contextWindow")) is int:
            window = main["numbers"]["contextWindow"]
            try:
                adapter._record_reported_limits(steps.result_shape, model)
            except Exception as noted:
                note_failure("cli_job.context_window_save_failed",
                             "The context window the CLI reported could not be saved; later calls do not learn it.",
                             component="cli_job_runner", error=noted, code="reported_window_not_saved",
                             provider=provider)
    return {"context_window": window if window is not None else "not reported", "model": steps.reported_model or model,
            "largest_prompt_tokens": steps.largest_prompt_tokens or None, "usage": steps.usage}


def _protected_paths(login_dir: str | None) -> tuple[Path, ...]:
    """Places a program folder may never be, contain or sit inside: CLI login homes, AR's secrets and the user's
    folders. (Programs do sit inside AR's state root, under components/, so only the root itself is protected.)"""
    state = Path(os.environ.get("AR_STATE_ROOT") or "/var/lib/agent-rocko")
    found = [state / "harness" / "native-cli", state / "credentials", state / "secrets", Path("/root"),
             Path("/home"), Path("/mnt")]
    if login_dir:
        found.append(Path(login_dir).parent)  # The CLI's home (…/home), not only its .grok/.codex folder.
    return tuple(found)


def _with_executable(adapter, executable: str):
    import copy as copy_module
    bound = copy_module.copy(adapter)
    bound.executable = executable
    return bound


def _note_job(adapter, outcome: JobOutcome) -> None:
    """The route's learned gaps (model_call_record job kinds). Never fails the job."""
    try:
        from .model_call_record import note_job
        note_job(route=adapter.route.provider_id, transport=adapter.provider_name, model=adapter.route.model,
                 # Source314a (review): the level this adapter put on its command line. Grok keeps its level
                 # under another name, so reading reasoning_effort recorded "cli-default" for a job sent medium.
                 effort=str(getattr(adapter, "effort_sent", None) or "cli-default"), outcome=outcome)
    except Exception as noted:
        note_failure("cli_job.route_gaps_record_failed",
                     "The job could not be recorded for the route's learned gaps; later jobs learn nothing from it.",
                     component="cli_job_runner", error=noted, code="job_not_recorded")
    try:  # Source315a: the model the job's CLI named, for this login's labels.
        adapter.note_answering_model((outcome.context or {}).get("model"))
    except Exception as noted:
        note_failure("cli_job.answering_model_not_kept",
                     "The model the job's CLI named could not be kept for this login's labels; the labels stay as they were.",
                     component="cli_job_runner", error=noted, code="answering_model_not_kept")
    try:  # Source332a: Claude's limit facts, kept and shown; review F9: never fails the job's record.
        from .account_facts import note_limit
        for facts in getattr(outcome, "limits", None) or ():
            note_limit(adapter.route.provider_id, facts)
    except Exception as noted:
        note_failure("cli_job.limit_facts_failed",
                     "Claude's rate-limit facts could not all be kept; the ones left out are not shown.",
                     component="cli_job_runner", error=noted, code="limit_facts_not_kept")
    try:  # Source334a: the login's own usage and reset, read once; never fails the job's record.
        if outcome.code == "provider_rate_limited":
            from .cli_usage_read import after_refusal
            after_refusal(adapter)
    except Exception as noted:
        note_failure("cli_job.usage_read_failed",
                     "The login's usage and reset could not be read after a rate-limit refusal; none is shown for it.",
                     component="cli_job_runner", error=noted, code="usage_read_failed")


def learned_job_window(adapter, limits: JobLimits) -> tuple[float | None, str]:
    """Source320a: (this route's window for new ground, its basis), between the job's alive limit and its ceiling.
    (None, "start") when it can't be read: the watch then uses the ceiling. Never fails the job."""
    try:
        from .model_call_record import learned_job_window as learned
        return learned(route=adapter.route.provider_id, model=adapter.route.model,
                       floor=limits.no_progress_seconds, start=limits.ceiling_seconds)
    except Exception as noted:
        note_failure("cli_job.learned_window_failed",
                     "The route's learned window could not be read; the job's ceiling is used instead.",
                     component="cli_job_runner", error=noted, code="learned_window_unread")
        return None, "start"


def learned_job_gaps(adapter) -> tuple[float | None, float | None]:
    """(stop value once it has MIN_SAMPLES or None, warning value from the start or None)."""
    try:
        from .model_call_record import learned_job_gap
        return learned_job_gap(route=adapter.route.provider_id, model=adapter.route.model)
    except Exception:
        return None, None
