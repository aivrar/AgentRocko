"""Local-UI-owned portable CLI sign-in, separate from model execution."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time
import uuid

from .bounded_json import read_bounded_json
from .claude_sdk_runtime import ClaudeSdkRuntimeStore, CodexSdkRuntimeStore
from .global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
from .log_failure_note import note_failure
from .native_cli_auth_worker import (TRANSPORTS, TERMINAL, TIMEOUT_SECONDS,
    private_directory, sign_in_url, valid_code)
from .native_cli_runtime import NativeCliRuntimeStore, write_document
from .resource_contracts import AdmissionClass
from .resource_governed_native_process import ResourceGovernedNativeProcessRunner


TIMEOUT_DETAIL = "This sign-in ran out of time. Start again."
PROFILES = ("worker", "reviewer")
COMPONENTS = {
    "codex_cli": "cli.codex",
    "grok_cli": "cli.grok",
    "claude_agent_sdk": "cli.claude",
    "antigravity_cli": "cli.antigravity",
}
_COMPLETION_LOCK = threading.RLock()
_PROFILE_LOGIN = {
    "codex_cli": ("codex", "CODEX_HOME"), "grok_cli": ("grok", "GROK_HOME"),
    "claude_agent_sdk": ("claude-sdk", "CLAUDE_CONFIG_DIR"),
    "antigravity_cli": ("antigravity", None),
}


def _guided_profile(role):
    prefix = "AR_HARNESS_" + role.upper()
    return not (os.environ.get(prefix + "_CLI_ROOT")
                or any(os.environ.get(prefix + suffix, "").strip() for suffix in ("_EXECUTABLE", "_CREDENTIAL_ENV")))


def _portable_home(state_root, role):
    return Path(state_root).absolute() / "harness/native-cli" / role / "home"


def _login_owner(transport, role):
    """The profile whose home holds this role's login: Claude's portable profiles share Primary's."""
    return "worker" if transport == "claude_agent_sdk" else role


def _login_file(state_root, transport, role):
    from .cli_job_sandbox import LOGIN_FILES
    home = _portable_home(state_root, _login_owner(transport, role))
    return home / LOGIN_FILES[_PROFILE_LOGIN[transport][0]]


def _login_present(state_root, transport, role):
    try:
        entry = _login_file(state_root, transport, role).lstat()
        return stat.S_ISREG(entry.st_mode) and entry.st_size > 0
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True  # A temporary metadata read failure is not a sign-out.


def _credential_present(state_root, transport, role):
    """Positive evidence only: the profile's login file is a regular, non-empty file. Its content is never opened,
    so this reports presence, not a verified or working sign-in. Any metadata failure counts as absent."""
    try:
        entry = _login_file(state_root, transport, role).lstat()
    except (OSError, KeyError, ValueError):
        return False
    return stat.S_ISREG(entry.st_mode) and entry.st_size > 0


def _load_completions(path):
    try:
        value = read_bounded_json(path, max_bytes=4096)
        if not isinstance(value, dict):
            raise ValueError("Invalid sign-in completion record")
        rows = {}
        for transport, profiles in value.items():
            if transport not in TRANSPORTS or not isinstance(profiles, dict):
                continue
            for role, record in profiles.items():
                if role not in PROFILES:
                    continue
                if type(record) is int and 0 < record < 2**53:
                    record = {"completed_at_ns": record * 1_000_000, "verified": False}
                if (isinstance(record, dict) and set(record) == {"completed_at_ns", "verified"}
                        and type(record["completed_at_ns"]) is int and 0 < record["completed_at_ns"] < 2**63
                        and type(record["verified"]) is bool):
                    rows.setdefault(transport, {})[role] = record
        return rows
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        note_failure("native_cli_auth.completion_read_failed", "Saved sign-in times could not be read.",
                     component="native_cli_auth", error=error, code="completion_unreadable")
        return {}


def _save_completions(path, rows):
    try:
        write_document(path, rows)
    except (OSError, ValueError) as error:
        note_failure("native_cli_auth.completion_write_failed", "Saved sign-in times could not be updated.",
                     component="native_cli_auth", error=error, code="completion_unsaved")


def _same_path(candidate, expected):
    if not isinstance(candidate, str) or not candidate:
        return False
    if candidate == str(expected):
        return True
    try:
        return Path(candidate).resolve() == Path(expected).resolve()
    except OSError:
        return False


def record_cli_reply(state_root, transport, environment, started_at_ns, *, failed, signed_out):
    """Reconcile a guided completion with evidence from a real CLI exchange."""
    if transport not in _PROFILE_LOGIN:
        return
    for role in PROFILES:
        if _same_path(environment.get("HOME"), _portable_home(state_root, role)):
            break
    else:
        return
    env_var = _PROFILE_LOGIN[transport][1]
    if not _guided_profile(role) or (env_var is not None and not _same_path(environment.get(env_var), _login_file(state_root, transport, role).parent)):
        return
    path = Path(state_root) / "cli-sign-in.json"
    with _COMPLETION_LOCK:
        rows = _load_completions(path)
        profiles = rows.get(transport, {})
        record = profiles.get(role)
        if record is None or record["completed_at_ns"] >= started_at_ns:
            return
        if signed_out or (failed and not record["verified"]):
            del profiles[role]
        elif not failed and not record["verified"]:
            record["verified"] = True
        else:
            return
        _save_completions(path, rows)


class CliAuthInvalidCode(ValueError):
    """The current attempt can still accept a correctly formatted code."""


class NativeCliAuth:
    participant_id = "native-cli-auth"

    def __init__(self, composition):
        self.composition = composition
        self._lock = threading.RLock()
        self._jobs = {}
        self.on_signed_in = None
        self.chat_fabric = None
        self._closed = False
        self._directory = None
        self._runner_factory = ResourceGovernedNativeProcessRunner
        self._thread_factory = threading.Thread
        self._held_notes = []  # (kind, error, transport) met under the lock: written by _write_held_notes after it.
        self._completion_path = Path(composition.state_root) / "cli-sign-in.json"

    def _valid_completion_records(self):
        """Each guided, still-logged-in completion as {"completed_at_ns", "verified"}; records whose login file
        is gone are pruned and saved."""
        with _COMPLETION_LOCK:
            rows = _load_completions(self._completion_path)
            visible = {}
            deleted = False
            for transport, profiles in rows.items():
                for role, record in tuple(profiles.items()):
                    if not _guided_profile(role):
                        continue
                    if not _login_present(self.composition.state_root, transport, role):
                        del profiles[role]
                        deleted = True
                    else:
                        visible.setdefault(transport, {})[role] = {
                            "completed_at_ns": record["completed_at_ns"], "verified": record["verified"] is True}
            if deleted:
                _save_completions(self._completion_path, rows)
            return visible

    def _valid_completions(self):
        return {transport: {role: record["completed_at_ns"] // 1_000_000 for role, record in profiles.items()}
                for transport, profiles in self._valid_completion_records().items()}

    def _write_held_notes(self):
        """The failures _installed and _refresh met while the lock was held, written now. Call it only with the lock
        let go."""
        while self._held_notes:
            try:
                kind, error, transport = self._held_notes.pop(0)
            except IndexError:  # Another thread wrote the last one first.
                return
            if kind == "runtime_record":
                note_failure("native_cli_auth.runtime_record_read_failed",
                             "The CLI runtime record could not be read; the CLI was reported as not installed.",
                             component="native_cli_auth", error=error, code="runtime_record_unreadable",
                             transport=transport)
            else:
                note_failure("native_cli_auth.status_read_failed",
                             "The sign-in helper's status could not be verified; the sign-in attempt was stopped.",
                             component="native_cli_auth", error=error, code="status_unverified",
                             transport=transport)

    def _available(self):
        return (sys.platform == "linux" and self.composition.resource_broker is not None
                and self.composition.resource_configuration is not None)

    def _installed(self, transport):
        try:
            if transport == "codex_cli" and CodexSdkRuntimeStore(self.composition.state_root).record() is not None:
                return True
            return (ClaudeSdkRuntimeStore(self.composition.state_root).record() is not None
                    if transport == "claude_agent_sdk" else
                    NativeCliRuntimeStore(self.composition.state_root).record(
                        {"codex_cli": "cli.codex", "grok_cli": "cli.grok", "antigravity_cli": "cli.antigravity"}[transport]) is not None)
        except (OSError, ValueError, RuntimeError) as noted:
            self._held_notes.append(("runtime_record", noted, transport))  # Written after the lock is let go.
            return False

    def _refresh(self, row):
        if row["phase"] in TERMINAL:
            return
        if time.time_ns() // 1_000_000 >= row["deadline_at_ms"] and not row["cancel"].is_set():
            row["cancel"].set()
            row.update(phase="timeout", detail=TIMEOUT_DETAIL, updated_at_ns=time.time_ns(),
                       sign_in_url=None, device_code=None, requires_code=False)
            return
        if row["cancel"].is_set():
            row.update(phase="running", requires_code=False)
            return
        path = row["directory"] / "status.json"
        if not path.exists():
            return
        try:
            if path.is_symlink():
                raise ValueError("Linked sign-in mailbox")
            value = read_bounded_json(path, max_bytes=16384)
            if (not isinstance(value, dict) or set(value) != {
                    "phase", "sign_in_url", "device_code", "requires_code"}
                    or value["phase"] not in {"waiting", "running", *TERMINAL}
                    or type(value["requires_code"]) is not bool):
                raise ValueError("Invalid sign-in mailbox")
            url = value["sign_in_url"]
            code = value["device_code"]
            if (url is not None and sign_in_url(row["transport"], url) != url
                    or code is not None and (not isinstance(code, str) or len(code) > 32
                        or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-" for c in code))):
                raise ValueError("Invalid sign-in prompt")
            # A terminal child result is provisional until process-tree cleanup
            # and resource release have completed in the governed runner.
            if value["phase"] not in TERMINAL:
                if row["code_submitted"]:
                    value.update(phase="running", requires_code=False)
                if any(row[key] != value[key] for key in value):
                    row.update(value)
                    row["updated_at_ns"] = time.time_ns()
            else:
                row.update(phase="running", requires_code=False)
        except (OSError, ValueError, TypeError) as noted:
            self._held_notes.append(("status", noted, row.get("transport")))  # Written after the lock is let go.
            row["cancel"].set()
            row.update(phase="running", sign_in_url=None, device_code=None, requires_code=False,
                       detail="Sign-in status could not be verified; stopping this attempt.")

    def _public(self, row, owner=None):
        self._refresh(row)
        result = {key: row[key] for key in ("job_id", "role", "phase", "started_at_ns",
                  "updated_at_ns", "detail", "sign_in_url", "device_code", "requires_code")}
        # Only the manager and its worker share the server's wall clock.
        now = time.time_ns()
        remaining_ms = row["deadline_at_ms"] - now // 1_000_000
        result["seconds_remaining"] = max(0, (remaining_ms + 999) // 1000) if row["phase"] not in TERMINAL else 0
        result["elapsed_seconds"] = max(0, (now - row["started_at_ns"]) // 1_000_000_000)
        if owner != row["owner"] or row["phase"] in TERMINAL:
            result.update(sign_in_url=None, device_code=None, requires_code=False)
        return result

    def status(self, owner=None):
        try:
            with self._lock:
                rows = []
                records = self._valid_completion_records()
                for transport in TRANSPORTS:
                    transport_records = records.get(transport, {})
                    profiles = {role: record["completed_at_ns"] // 1_000_000
                                for role, record in transport_records.items()}
                    # Only a real chat reply sets verified; a guided completion alone stays unverified.
                    verified = [role for role in PROFILES if transport_records.get(role, {}).get("verified") is True]
                    jobs = [self._public(job, owner) for (account, _), job in self._jobs.items()
                            if account == transport and (job["phase"] != "completed" or job["role"] in profiles)]
                    # A guided sign-in record takes precedence for the login file it covers (Claude's profiles share
                    # one); any other default portable profile with an existing login file is reported as present
                    # (unverified). It never becomes a guided completion.
                    covered = {_login_owner(transport, role) for role in profiles}
                    present = [
                        role for role in PROFILES
                        if _login_owner(transport, role) not in covered and _guided_profile(role)
                        and _credential_present(self.composition.state_root, transport, role)]
                    rows.append({"transport": transport, "installed": self._installed(transport),
                        "account_status": "sign_in_completed" if profiles else
                            "credential_present" if present else "not_checked",
                        "completed_profiles": profiles,
                        "verified_profiles": verified,
                        "credential_profiles": present,
                        "jobs": jobs})
                return {"schema_version": 1, "available": self._available() and not self._closed,
                    "reason": None if self._available() and not self._closed else
                        "Portable CLI sign-in requires Rocko's Linux runtime and resource broker.",
                    "providers": rows}
        finally:
            self._write_held_notes()  # With the lock let go.

    def start(self, transport, role, owner):
        if transport not in TRANSPORTS or role not in PROFILES:
            raise ValueError("Choose a supported CLI and primary or reviewer profile")
        if not _guided_profile(role):
            raise ValueError("This role has a custom executable, account folder or credential override; guided sign-in only manages the default portable profile")
        try:
            with self._lock:
                for row in self._jobs.values():
                    self._refresh(row)
                expired = [row["thread"] for row in self._jobs.values() if row["phase"] == "timeout"
                           and row["thread"] is not None and row["thread"].is_alive()]
            for thread in expired:
                thread.join(timeout=5)
            with self._lock:
                if self._closed or not self._available():
                    raise RuntimeError("Portable CLI sign-in is unavailable")
                if any(row["thread"] is not None and row["thread"].is_alive() for row in self._jobs.values()):
                    raise RuntimeError("A sign-in is already running; finish or cancel it first")
                if not self._installed(transport):
                    raise RuntimeError("The portable CLI is not installed; install it from Runtime updates")
                if self._directory is None:
                    run_root = private_directory(self.composition.run_root, self.composition.run_root)
                    self._directory = Path(tempfile.mkdtemp(prefix="cli-auth-", dir=run_root))
                key = (transport, role)
                previous = self._jobs.get(key)
                if previous is not None:
                    self._clear_mailbox(previous)
                job_id = "cli-auth-" + uuid.uuid4().hex
                directory = private_directory(self._directory / job_id, self._directory)
                now = time.time_ns()
                row = {"job_id": job_id, "transport": transport, "role": role, "owner": owner,
                    "phase": "starting", "started_at_ns": now, "updated_at_ns": now,
                    "deadline_at_ms": now // 1_000_000 + TIMEOUT_SECONDS * 1000,
                    "detail": "Starting the official CLI sign-in. No model is called.",
                    "sign_in_url": None, "device_code": None, "requires_code": False,
                    "directory": directory, "cancel": threading.Event(), "thread": None,
                    "code_submitted": False}
                self._jobs[key] = row
                try:
                    thread = self._thread_factory(target=self._run, args=(row,), name="ar-cli-auth")
                    row["thread"] = thread
                    thread.start()
                except Exception:
                    row["thread"] = None
                    self._finish(row, "failed", "Sign-in could not start. Try again.")
                    raise RuntimeError("Sign-in could not start") from None
                return self._public(row, owner)
        finally:
            self._write_held_notes()  # With the lock let go.

    def _clear_mailbox(self, row):
        directory = row["directory"]
        if directory.parent != self._directory or directory.is_symlink():
            raise RuntimeError("Invalid sign-in cleanup boundary")
        if not directory.exists():
            return
        for name in ("code.json", "status.json"):
            path = directory / name
            path.unlink(missing_ok=True)
        for child in directory.iterdir():
            if child.name.startswith(".write-") and not child.is_symlink() and child.is_file():
                child.unlink(missing_ok=True)
        directory.rmdir()

    def _finish(self, row, phase, detail):
        unremoved = None
        with self._lock:
            if row["phase"] == "timeout":
                phase, detail = "timeout", TIMEOUT_DETAIL
            try:
                self._clear_mailbox(row)
            except (OSError, RuntimeError) as noted:
                unremoved = noted  # Noted below, once the lock is let go.
                row["cleanup_error"] = True
                phase, detail = "failed", "Sign-in ended but temporary data cleanup needs attention."
            row.update(phase=phase, detail=detail, updated_at_ns=time.time_ns(),
                       sign_in_url=None, device_code=None, requires_code=False)
            if phase == "completed":
                with _COMPLETION_LOCK:
                    rows = _load_completions(self._completion_path)
                    rows.setdefault(row["transport"], {})[row["role"]] = {
                        "completed_at_ns": row["updated_at_ns"], "verified": False}
                    _save_completions(self._completion_path, rows)
        if phase == "completed" and self.on_signed_in:
            try:
                self.on_signed_in(row["transport"], row["role"])
            except (OSError, ValueError) as error:
                note_failure("native_cli_auth.pool_refresh_failed", "Sign-in completed but the model pool could not refresh.",
                             component="native_cli_auth", error=error, code="pool_refresh_failed")
        if phase == "completed" and not self._closed and row["transport"] in {"antigravity_cli", "grok_cli"}:
            transport, role = row["transport"], row["role"]
            def _refresh_catalog():
                try:
                    from .native_cli_model_catalog_store import refresh_cli_model_catalog
                    refresh_cli_model_catalog(
                        NativeCliRuntimeStore(self.composition.state_root),
                        COMPONENTS[transport],
                        force=True,
                        preferred_role=role,
                    )
                    if not self._closed and self.on_signed_in:
                        self.on_signed_in(transport, role)
                except Exception as error:
                    note_failure("native_cli_auth.catalog_refresh_failed",
                                 "Sign-in completed but the CLI model list could not refresh.",
                                 component="native_cli_auth", error=error, code="catalog_refresh_failed",
                                 transport=transport)
            try:
                threading.Thread(target=_refresh_catalog, name="ar-cli-catalog-refresh", daemon=True).start()
            except Exception as error:
                note_failure("native_cli_auth.catalog_refresh_failed",
                             "Sign-in completed but the CLI model list refresh could not start.",
                             component="native_cli_auth", error=error, code="catalog_refresh_failed",
                             transport=transport)
        if unremoved is not None:
            note_failure("native_cli_auth.cleanup_failed",
                         "The sign-in's temporary data could not be removed; the sign-in is shown as failed.",
                         component="native_cli_auth", error=unremoved, code="cleanup_failed",
                         transport=row.get("transport"))

    def _run(self, row):
        composition = self.composition
        config = composition.resource_configuration
        phase, detail = "failed", "The official CLI sign-in did not complete. Check update status and try again."
        try:
            from .native_cli_startup import prune_update_logs
            prune_update_logs(composition.log_root / "components/cli-auth")
            request = GlobalResourceRequest(GLOBAL_RESOURCE_SCHEMA_VERSION,
                row["job_id"], row["job_id"], "cli-auth", "system", config.owner_instance_id,
                AdmissionClass("batch"), config.activity_resources["component_download"],
                time.time_ns(), (TIMEOUT_SECONDS + 45) * 1_000_000_000, 250, True)
            # This helper emits no provider output; its bounded log is empty.
            runner = self._runner_factory(composition.resource_broker,
                composition.log_root / "components/cli-auth", max_log_bytes=1024,
                containment=composition.containment)
            result = runner.run(request, [sys.executable, "-I", "-B",
                str(Path(__file__).with_name("native_cli_auth_worker.py")), "--state-root", str(composition.state_root),
                "--session-root", str(self._directory), "--job-id", row["job_id"],
                "--transport", row["transport"], "--role", row["role"],
                "--deadline-at-ms", str(row["deadline_at_ms"])],
                cwd=composition.state_root, timeout_seconds=TIMEOUT_SECONDS + 10,
                cancellation=row["cancel"])
            if result.status == "completed":
                phase, detail = "completed", "The official CLI completed sign-in. Send a normal chat message to verify model access."
            elif result.status == "cancelled":
                phase, detail = "cancelled", "Sign-in cancelled. Existing account credentials were not removed."
            elif result.status == "timeout":
                phase, detail = "timeout", TIMEOUT_DETAIL
            else:
                path = row["directory"] / "status.json"
                if path.is_file() and not path.is_symlink():
                    status = read_bounded_json(path, max_bytes=16384)
                    if isinstance(status, dict) and status.get("phase") == "timeout":
                        phase, detail = "timeout", TIMEOUT_DETAIL
        except Exception as noted:
            # The provider's output and exception are intentionally not retained; only the error's class is logged.
            if not row["cancel"].is_set():  # A person's Stop (or AR's shutdown) is not a failure.
                note_failure("native_cli_auth.sign_in_failed",
                             "The official CLI sign-in did not complete; the attempt ended without a result.",
                             component="native_cli_auth", error=noted, code="sign_in_run_failed",
                             transport=row.get("transport"))
            if row["cancel"].is_set():
                phase, detail = "cancelled", "Sign-in cancelled. Existing account credentials were not removed."
        finally:
            self._finish(row, phase, detail)

    def _owned(self, job_id, owner):
        for row in self._jobs.values():
            if row["job_id"] == job_id and row["owner"] == owner:
                return row
        raise LookupError("This sign-in attempt is unavailable to this app session")

    def complete(self, job_id, code, owner):
        try:
            with self._lock:
                row = self._owned(job_id, owner)
                self._refresh(row)
                if row["phase"] in TERMINAL or row["code_submitted"]:
                    return self._public(row, owner)
                if (row["transport"] not in {"claude_agent_sdk", "antigravity_cli"} or not row["requires_code"]
                        or row["phase"] != "waiting"):
                    raise LookupError("This sign-in attempt is not accepting a code")
                if (not valid_code(code)
                        or len(json.dumps({"code": code}, ensure_ascii=True, separators=(",", ":")).encode("utf-8")) > 8192):
                    raise CliAuthInvalidCode("Paste the complete sign-in code without spaces or line breaks")
                write_document(row["directory"] / "code.json", {"code": code})
                row.update(code_submitted=True, requires_code=False, phase="running",
                           detail="Code submitted to the official CLI. Waiting for its result.")
                return self._public(row, owner)
        finally:
            self._write_held_notes()  # With the lock let go.

    def cancel(self, job_id, owner):
        with self._lock:
            row = self._owned(job_id, owner)
            if row["phase"] not in TERMINAL:
                row["cancel"].set()
                row.update(phase="running", requires_code=False,
                           detail="Stopping sign-in and releasing its resources...")
            thread = row["thread"]
        if thread is not None:
            thread.join(timeout=15)
        try:
            with self._lock:
                return self._public(row, owner)
        finally:
            self._write_held_notes()  # With the lock let go.

    def stop(self):
        with self._lock:
            self._closed = True
            rows = tuple(self._jobs.values())
            for row in rows:
                row["cancel"].set()
        for row in rows:
            if row["thread"] is not None:
                row["thread"].join(timeout=15)
                if row["thread"].is_alive():
                    raise RuntimeError("CLI sign-in cleanup is still running")
            if row.get("cleanup_error"):
                self._clear_mailbox(row)
        if self._directory is not None:
            # Only this manager's random, already-empty ephemeral directory.
            self._directory.rmdir()
            self._directory = None
        return {"status": "stopped"}
