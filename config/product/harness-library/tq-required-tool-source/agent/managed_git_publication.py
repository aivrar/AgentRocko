"""Server-mediated Git publication for an explicitly approved operation.

The model never supplies paths, branch names, remotes, or commit text to this
module.  Those values come from a short-lived operator capability grant that
is scoped to exact managed-operation checklist items.  Git is invoked with
argument vectors only; shell parsing, force push, history rewriting, and broad
staging are intentionally absent.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from urllib.parse import urlparse, urlunsplit

from agent import managed_operations as operations


class ManagedGitPublicationError(RuntimeError):
    """Raised when an approved publication cannot be executed safely."""


_LOCK_GUARD = threading.Lock()
_WORKSPACE_LOCKS: dict[str, threading.Lock] = {}
_MOUNT_RE = re.compile(r"^/mnt/([a-zA-Z])(?:/(.*))?$")


def _workspace_lock(root: str) -> threading.Lock:
    key = os.path.realpath(root)
    with _LOCK_GUARD:
        return _WORKSPACE_LOCKS.setdefault(key, threading.Lock())


def _git_context(root: str) -> tuple[str, str]:
    workspace = Path(root)
    if not workspace.is_dir() or not (workspace / ".git").exists():
        raise ManagedGitPublicationError(
            "Managed workspace is not a Git repository"
        )
    match = _MOUNT_RE.fullmatch(str(workspace).replace("\\", "/"))
    windows_git = shutil.which("git.exe")
    if match and windows_git:
        drive, remainder = match.groups()
        suffix = (remainder or "").replace("/", "\\")
        windows_root = f"{drive.upper()}:\\{suffix}" if suffix else f"{drive.upper()}:\\"
        return windows_git, windows_root
    git = shutil.which("git")
    if not git:
        raise ManagedGitPublicationError("Git executable is unavailable")
    return git, str(workspace)


def _run(
    git: str,
    root_arg: str,
    *args: str,
    timeout: int = 60,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = subprocess.run(
            [git, "-C", root_arg, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ManagedGitPublicationError(
            f"Git command timed out: {args[0] if args else 'git'}"
        ) from exc
    except OSError as exc:
        raise ManagedGitPublicationError(f"Git execution failed: {exc}") from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "Git command failed").strip()
        raise ManagedGitPublicationError(detail[:2000])
    return proc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _zpaths(value: str) -> list[str]:
    return [item.replace("\\", "/") for item in value.split("\x00") if item]


def _commit_paths(git: str, root_arg: str, revision: str) -> list[str]:
    proc = _run(
        git, root_arg, "diff-tree", "--no-commit-id", "--name-only", "-r",
        "-z", revision,
    )
    return sorted(_zpaths(proc.stdout or ""))


def _tree_paths(git: str, root_arg: str, revision: str) -> list[str]:
    proc = _run(
        git, root_arg, "ls-tree", "-r", "--name-only", "-z", revision,
    )
    return sorted(_zpaths(proc.stdout or ""))


def _commit_matches(
    git: str,
    root_arg: str,
    plan: dict,
    commit_sha: str,
) -> bool:
    parent = _run(git, root_arg, "rev-parse", f"{commit_sha}^").stdout.strip()
    message = _run(
        git, root_arg, "show", "-s", "--format=%B", commit_sha,
    ).stdout.rstrip("\r\n")
    expected_message = str(plan["commit_subject"])
    if plan["commit_body"]:
        expected_message += f"\n\n{plan['commit_body']}"
    expected_blobs = {
        path: _run(
            git, root_arg, "hash-object", f"--path={path}", "--", path,
        ).stdout.strip().lower()
        for path in plan["files"]
    }
    committed_blobs = {
        path: _run(
            git, root_arg, "rev-parse", f"{commit_sha}:{path}",
        ).stdout.strip().lower()
        for path in plan["files"]
    }
    expected_paths = sorted(plan["files"])
    changed_paths = _commit_paths(git, root_arg, commit_sha)
    if plan.get("publication_manifest_id"):
        # A server-recorded manifest can describe either an exact initial
        # repository tree (where unchanged reviewed files must be retained)
        # or a reviewed scope containing both changed and unchanged files on
        # top of an already published base. The commit delta must be non-empty
        # and remain a subset of that immutable reviewed scope. In both cases
        # the parent, message, and every reviewed blob are checked below.
        paths_match = (
            _tree_paths(git, root_arg, commit_sha) == expected_paths
            or (
                bool(changed_paths)
                and set(changed_paths).issubset(set(expected_paths))
            )
        )
    else:
        paths_match = changed_paths == expected_paths
    return (
        parent.lower() == str(plan["base_head"]).lower()
        and message == expected_message
        and paths_match
        and committed_blobs == expected_blobs
    )


def _active_plan(operation_id: str, action: str) -> tuple[dict, dict, str]:
    record = operations.get(operation_id)
    action_key = "commit_item_id" if action == "commit" else "push_item_id"
    matches: list[tuple[dict, str]] = []
    for item in record.get("contract", {}).get("checklist", []):
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "").strip()
        if not item_id:
            continue
        grant = operations.active_operator_capability_grant(
            operation_id, "git_publish", [item_id],
        )
        if not grant:
            continue
        plan = grant.get("constraints") or {}
        if str(plan.get(action_key) or "") == item_id:
            matches.append((plan, item_id))
    if len(matches) != 1:
        raise ManagedGitPublicationError(
            f"Expected one active exact git_publish grant for {action}; "
            f"found {len(matches)}"
        )
    plan, item_id = matches[0]
    required = {
        "branch", "remote", "base_head", "files", "file_sha256",
        "commit_subject", "commit_body", "review_gate_id",
        "commit_item_id", "push_item_id",
    }
    if not required.issubset(plan):
        raise ManagedGitPublicationError("Operator Git publication grant is incomplete")
    if not record.get("execution_authorized"):
        raise ManagedGitPublicationError("Managed operation execution is not authorized")
    return record, plan, item_id


def _redact_remote_url(remote_url: str) -> str:
    text = str(remote_url or "").strip()
    parsed = urlparse(text)
    if not parsed.scheme or not parsed.hostname:
        return text
    hostname = parsed.hostname
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    try:
        port = parsed.port
    except ValueError:
        port = None
    if port is not None:
        hostname = f"{hostname}:{port}"
    return urlunsplit((parsed.scheme, hostname, parsed.path, "", ""))


def _canonical_remote_url(remote_url: str) -> str:
    """Normalize a credential-free GitHub HTTPS remote for comparison."""
    text = _redact_remote_url(remote_url).strip().rstrip("/")
    if text.lower().endswith(".git"):
        text = text[:-4]
    return text.casefold()


def _ensure_approved_remote(git: str, root_arg: str, plan: dict) -> None:
    """Bind a missing remote only when the exact operator grant names its URL."""
    remote = str(plan["remote"])
    expected_url = str(plan.get("remote_url") or "").strip()
    current = _run(
        git, root_arg, "remote", "get-url", remote, check=False,
    )
    if current.returncode == 0:
        current_url = current.stdout.strip()
        if expected_url and (
            _canonical_remote_url(current_url)
            != _canonical_remote_url(expected_url)
        ):
            raise ManagedGitPublicationError(
                "Configured Git remote does not match the operator-approved URL"
            )
        return
    if not expected_url:
        raise ManagedGitPublicationError(
            "Approved Git remote is not configured and the grant contains no remote_url"
        )
    _run(git, root_arg, "remote", "add", remote, expected_url)
    verified = _run(git, root_arg, "remote", "get-url", remote).stdout.strip()
    if _canonical_remote_url(verified) != _canonical_remote_url(expected_url):
        raise ManagedGitPublicationError(
            "Git remote binding did not match the operator-approved URL"
        )


def _repository_state(git: str, root_arg: str, plan: dict) -> dict:
    branch = _run(git, root_arg, "branch", "--show-current").stdout.strip()
    head = _run(git, root_arg, "rev-parse", "HEAD").stdout.strip().lower()
    remote_url = _run(
        git, root_arg, "remote", "get-url", str(plan["remote"]),
    ).stdout.strip()
    scoped = _run(
        git, root_arg, "status", "--porcelain=v1", "--", *plan["files"],
    ).stdout.splitlines()
    all_status = _run(git, root_arg, "status", "--porcelain=v1").stdout.splitlines()
    return {
        "branch": branch,
        "head": head,
        "remote": plan["remote"],
        "remote_url": _redact_remote_url(remote_url),
        "scoped_status": scoped,
        "unrelated_status_count": max(0, len(all_status) - len(scoped)),
    }


def _commit(operation_id: str) -> dict:
    record, plan, item_id = _active_plan(operation_id, "commit")
    root = str(record.get("workspace_root") or "")
    git, root_arg = _git_context(root)
    workspace = Path(root)
    for rel_path, expected in plan["file_sha256"].items():
        path = workspace / rel_path
        if not path.is_file() or _sha256(path) != expected:
            raise ManagedGitPublicationError(
                f"Approved file changed after review: {rel_path}"
            )

    _ensure_approved_remote(git, root_arg, plan)
    _run(git, root_arg, "check-ref-format", "--branch", plan["branch"])
    current_branch = _run(git, root_arg, "branch", "--show-current").stdout.strip()
    current_head = _run(git, root_arg, "rev-parse", "HEAD").stdout.strip().lower()
    if current_branch == plan["branch"] and current_head != plan["base_head"]:
        if _commit_matches(git, root_arg, plan, current_head):
            return {
                "ok": True,
                "action": "commit",
                "checklist_item_id": item_id,
                "reused": True,
                "commit_sha": current_head,
                **_repository_state(git, root_arg, plan),
            }
        raise ManagedGitPublicationError(
            "Approved branch already exists at an unexpected commit"
        )
    if current_head != plan["base_head"]:
        raise ManagedGitPublicationError(
            "Repository HEAD no longer matches the reviewed base commit"
        )
    branch_ref = _run(
        git, root_arg, "show-ref", "--verify", "--hash",
        f"refs/heads/{plan['branch']}", check=False,
    )
    if current_branch != plan["branch"]:
        if branch_ref.returncode == 0:
            if branch_ref.stdout.strip().lower() != plan["base_head"]:
                raise ManagedGitPublicationError(
                    "Approved branch name already points to a different commit"
                )
            _run(git, root_arg, "switch", plan["branch"])
        else:
            _run(git, root_arg, "switch", "-c", plan["branch"])

    staged = _zpaths(_run(
        git, root_arg, "diff", "--cached", "--name-only", "-z",
    ).stdout)
    manifest_bound = bool(plan.get("publication_manifest_id"))
    if staged and (
        (manifest_bound and not set(staged).issubset(set(plan["files"])))
        or (not manifest_bound and sorted(staged) != sorted(plan["files"]))
    ):
        raise ManagedGitPublicationError(
            "The Git index already contains files outside the approved scope"
        )
    _run(git, root_arg, "add", "--", *plan["files"])
    staged = _zpaths(_run(
        git, root_arg, "diff", "--cached", "--name-only", "-z",
    ).stdout)
    if manifest_bound:
        # A reviewed owned scope can contain unchanged files. `git add` stages
        # only the actual delta, so require a non-empty subset of the immutable
        # manifest rather than incorrectly requiring every reviewed-but-
        # unchanged file to appear in the commit diff. Hash checks above bind
        # the complete reviewed scope; no unrelated staged path is permitted.
        exact_files = sorted(plan["files"])
        if not staged or not set(staged).issubset(set(exact_files)):
            raise ManagedGitPublicationError(
                "Git index does not contain a non-empty approved publication "
                "delta"
            )
    elif sorted(staged) != sorted(plan["files"]):
        raise ManagedGitPublicationError(
            "Staged paths do not exactly match the approved file list"
        )
    # A manifest-bound release publishes bytes that already passed an exact
    # hash review.  Reapplying Git's whitespace policy here would reject
    # legacy files merely because they are newly entering the curated tree,
    # and repairing them would invalidate the reviewed manifest.  Keep the
    # check for ordinary scoped-delta grants, where it evaluates the proposed
    # changed lines rather than imposing a new policy on an approved snapshot.
    if not manifest_bound:
        _run(git, root_arg, "diff", "--cached", "--check")
    commit_args = ["commit", "-m", plan["commit_subject"]]
    if plan["commit_body"]:
        commit_args.extend(["-m", plan["commit_body"]])
    _run(git, root_arg, *commit_args)
    commit_sha = _run(git, root_arg, "rev-parse", "HEAD").stdout.strip().lower()
    if not _commit_matches(git, root_arg, plan, commit_sha):
        raise ManagedGitPublicationError(
            "Created commit does not match the approved publication plan"
        )
    state = _repository_state(git, root_arg, plan)
    if state["scoped_status"]:
        raise ManagedGitPublicationError(
            "Approved files remain dirty after the scoped commit"
        )
    return {
        "ok": True,
        "action": "commit",
        "checklist_item_id": item_id,
        "reused": False,
        "commit_sha": commit_sha,
        "committed_files": sorted(plan["files"]),
        "changed_files": _commit_paths(git, root_arg, commit_sha),
        **state,
    }


def _github_urls(remote_url: str, branch: str, commit_sha: str) -> dict:
    text = remote_url.strip()
    if text.startswith("git@github.com:"):
        slug = text.split(":", 1)[1]
    else:
        parsed = urlparse(text)
        if parsed.hostname != "github.com":
            return {}
        slug = parsed.path.lstrip("/")
    if slug.endswith(".git"):
        slug = slug[:-4]
    if not slug or "/" not in slug:
        return {}
    base = f"https://github.com/{slug}"
    return {
        "branch_url": f"{base}/tree/{branch}",
        "commit_url": f"{base}/commit/{commit_sha}",
    }


def _push(operation_id: str) -> dict:
    record, plan, item_id = _active_plan(operation_id, "push")
    checklist = {
        str(item.get("id") or ""): item
        for item in record.get("contract", {}).get("checklist", [])
        if isinstance(item, dict)
    }
    commit_item_id = str(plan["commit_item_id"])
    if str((checklist.get(commit_item_id) or {}).get("status") or "") != "passed":
        raise ManagedGitPublicationError(
            f"{commit_item_id} must pass before the approved branch can be pushed"
        )
    root = str(record.get("workspace_root") or "")
    git, root_arg = _git_context(root)
    state = _repository_state(git, root_arg, plan)
    if state["branch"] != plan["branch"]:
        raise ManagedGitPublicationError("Current branch is not the approved branch")
    commit_sha = state["head"]
    if not _commit_matches(git, root_arg, plan, commit_sha):
        raise ManagedGitPublicationError(
            "Current commit does not match the approved publication plan"
        )
    _run(
        git, root_arg, "push", "--set-upstream", plan["remote"],
        f"refs/heads/{plan['branch']}:refs/heads/{plan['branch']}",
        timeout=120,
    )
    remote = _run(
        git, root_arg, "ls-remote", "--heads", plan["remote"],
        f"refs/heads/{plan['branch']}", timeout=60,
    ).stdout.strip().split()
    if not remote or remote[0].lower() != commit_sha:
        raise ManagedGitPublicationError(
            "Remote branch does not resolve to the approved commit"
        )
    state = _repository_state(git, root_arg, plan)
    return {
        "ok": True,
        "action": "push",
        "checklist_item_id": item_id,
        "commit_sha": commit_sha,
        "remote_ref": f"refs/heads/{plan['branch']}",
        **_github_urls(state["remote_url"], plan["branch"], commit_sha),
        **state,
    }


def _verify(operation_id: str) -> dict:
    record, plan, item_id = _active_plan(operation_id, "push")
    git, root_arg = _git_context(str(record.get("workspace_root") or ""))
    state = _repository_state(git, root_arg, plan)
    commit_sha = state["head"]
    if state["branch"] != plan["branch"] or not _commit_matches(
        git, root_arg, plan, commit_sha,
    ):
        raise ManagedGitPublicationError(
            "Local publication state does not match the operator-approved plan"
        )
    remote = _run(
        git, root_arg, "ls-remote", "--heads", plan["remote"],
        f"refs/heads/{plan['branch']}", timeout=60,
    ).stdout.strip().split()
    if not remote or remote[0].lower() != commit_sha:
        raise ManagedGitPublicationError(
            "Remote publication state does not match the local approved commit"
        )
    return {
        "ok": True,
        "action": "verify",
        "checklist_item_id": item_id,
        "commit_sha": commit_sha,
        "remote_ref": f"refs/heads/{plan['branch']}",
        **_github_urls(state["remote_url"], plan["branch"], commit_sha),
        **state,
    }


def execute(operation_id: str, action: str) -> str:
    """Execute one approved Git publication step and return a JSON receipt."""
    selected = str(action or "").strip().lower()
    if selected not in {"commit", "push", "verify"}:
        return json.dumps({
            "ok": False,
            "error": "action must be commit, push, or verify",
        })
    try:
        record = operations.get(operation_id)
        root = str(record.get("workspace_root") or "")
        with _workspace_lock(root):
            result = (
                _commit(operation_id) if selected == "commit"
                else _push(operation_id) if selected == "push"
                else _verify(operation_id)
            )
        grant = operations.active_operator_capability_grant(
            operation_id,
            "git_publish",
            [str(result.get("checklist_item_id") or "")],
        )
        if grant is None:
            raise ManagedGitPublicationError(
                "The successful Git action lost its operator grant before "
                "receipt recording"
            )
        receipt = operations.record_git_publication_receipt(
            operation_id, result, grant,
        )
        result["publication_receipt_id"] = receipt["receipt_id"]
        return json.dumps(result, ensure_ascii=False)
    except (
        ManagedGitPublicationError, operations.ManagedOperationError,
        OSError, TypeError, ValueError,
    ) as exc:
        return json.dumps({"ok": False, "action": selected, "error": str(exc)})
