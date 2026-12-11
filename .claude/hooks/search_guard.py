"""PreToolUse guard (user's yes, 2026-11-04): no recursive search rooted at the repo root, '.', a parent of the repo,
or anything under artifacts/. Inside the repo a search names src/agent_rocko, tests, docs/my_notes, native/<crate>, or one file.

Covers Bash (grep -r/-R/--recursive, rg, find), the Grep tool and the Glob tool (any pattern). find with
-maxdepth 0 or 1 lists one folder and is not a scan, so it is allowed. Anything outside the repo is left alone except a
drive root. Prints a deny decision; otherwise prints nothing. Never loosen this quietly: tell the user and the auditor.
docs/my_notes was added on 2026-11-23 at the user's request.
"""
import json
import os
import re
import shlex
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")).replace("\\", "/").lower()
ALLOWED = ("src/agent_rocko", "tests", "docs/my_notes", "native/")
RULE = ("Search guard: recursive searches may not start at the repo root, '.', a parent folder or artifacts/. "
        "Name src/agent_rocko, tests, docs/my_notes, native/<crate>, or one file (the Grep tool with path works too). "
        "If this blocked something legitimate, tell the user and the auditor; don't loosen the guard.")


def norm(path, cwd):
    path = path.strip().strip('"').strip("'").replace("\\", "/")
    match = re.match(r"^/(?:mnt/)?([a-zA-Z])(/|$)(.*)", path)
    if match:
        path = f"{match.group(1)}:/{match.group(3)}"
    if not re.match(r"^[a-zA-Z]:/", path) and not path.startswith("/"):
        path = cwd.rstrip("/") + "/" + path
    parts = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == ".." and len(parts) > 1:
            parts.pop()
            continue
        parts.append(part)
    out = "/".join(parts) if not path.startswith("/") else "/" + "/".join(parts)
    if re.match(r"^[a-zA-Z]:$", out):
        out += "/"
    return out.lower()


def blocked(path):
    """True when a recursive search rooted here would scan more than the rule allows."""
    if path in ("/", "/mnt", "/mnt/e") or re.match(r"^[a-z]:/?$", path):
        return True
    if REPO.startswith(path.rstrip("/") + "/") or path == REPO:
        return True  # The repo root or a folder above it.
    if path.startswith(REPO + "/"):
        if os.path.isfile(path):
            return False  # One named file is never a scan, artifacts/ included.
        rel = path[len(REPO) + 1:]
        if rel == "artifacts" or rel.startswith("artifacts/"):
            return True
        if any(rel == root.rstrip("/") or rel.startswith(root.rstrip("/") + "/") for root in ALLOWED):
            return rel == "native"  # native/ itself is too wide; a crate under it is fine.
        return not os.path.isfile(path)  # Another repo folder: only one named file.
    return False


def segments(command):
    return [part for part in re.split(r"&&|\|\||;|\||\n", command) if part.strip()]


def check_bash(command, cwd):
    if not re.search(r"\b(grep|rg|find)\b", command):
        return None
    for segment in segments(command):
        try:
            words = shlex.split(segment, posix=True)
        except ValueError:
            if re.search(r"\b(grep\s+-\w*[rR]|rg|find)\b", segment):
                return RULE + " (The command could not be parsed; write it more plainly.)"
            continue
        while words and (re.match(r"^\w+=", words[0]) or words[0] in ("timeout", "env", "nice", "time", "command")):
            words = words[1:]
            while words and (words[0][:1] == "-" or re.fullmatch(r"\d+[smh]?", words[0])):
                words = words[1:]
        if not words:
            continue
        tool = os.path.basename(words[0])
        args = words[1:]
        if tool == "cd" and args:
            cwd = norm(args[0], cwd)
            continue
        roots = None
        if tool in ("grep", "egrep", "fgrep"):
            recursive = any(a in ("--recursive", "--dereference-recursive") or re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*", a)
                            for a in args)
            if not recursive:
                continue
            plain, pattern_given, skip = [], any(a in ("-e", "-f") or a.startswith(("--regexp", "--file")) for a in args), False
            for index, a in enumerate(args):
                if skip:
                    skip = False
                    continue
                if a in ("-e", "-f", "-A", "-B", "-C", "-m", "--include", "--exclude", "--exclude-dir"):
                    skip = True
                    continue
                if a.startswith("-"):
                    continue
                plain.append(a)
            roots = plain if pattern_given else plain[1:]
            roots = roots or ["."]
        elif tool == "rg":
            plain, skip = [], False
            for a in args:
                if skip:
                    skip = False
                    continue
                if a in ("-g", "--glob", "-t", "--type", "-e", "-A", "-B", "-C", "-m"):
                    skip = True
                    continue
                if not a.startswith("-"):
                    plain.append(a)
            roots = plain[1:] or ["."]
        elif tool == "find":
            depth = None
            if "-maxdepth" in args:
                try:
                    depth = int(args[args.index("-maxdepth") + 1])
                except (IndexError, ValueError):
                    depth = None
            if depth is not None and depth <= 1:
                continue
            roots = []
            for a in args:
                if a.startswith(("-", "(", "!", ")")):
                    break
                roots.append(a)
            roots = roots or ["."]
        if roots and any(blocked(norm(root, cwd)) for root in roots):
            return RULE + f" Blocked: {segment.strip()[:200]}"
    return None


def main():
    data = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    tool, given = data.get("tool_name"), data.get("tool_input") or {}
    cwd = norm(data.get("cwd") or os.getcwd(), "/")
    reason = None
    if tool == "Bash":
        reason = check_bash(str(given.get("command", "")), cwd)
    elif tool == "Grep":
        if blocked(norm(given.get("path") or ".", cwd)):
            reason = RULE
    elif tool == "Glob":
        # Tightened 2026-11-05: a Glob rooted at the repo walks the whole tree even without '**' (one timed out at 20 s).
        if blocked(norm(given.get("path") or ".", cwd)):
            reason = RULE
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": reason}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
