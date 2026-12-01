"""Bounded no-auth CLI compatibility checks, not model/protocol fitness."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

# Each check runs a cold 200 MB binary. Grok's two took 16 to 20 s together on a quiet disk,
# so 15 s each could fail on a busy one and wrongly refuse a switch back. The updater's own
# process limit still bounds the whole run.
HELP_TIMEOUT_SECONDS = 60
MAX_HELP_BYTES = 65536
EVIDENCE_PREFIX = "AR CLI advertised-option qualification v1: "

# Include optional adapter branches: configured models, reasoning, turn limits,
# and both CLIs' mediated-tool JSON schemas. Config-key/value semantics are unproven.
HELP_ARGUMENTS = {"cli.codex": ("exec", "--help"), "cli.grok": ("--help",), "cli.antigravity": ("--help",)}
REQUIRED_OPTIONS = {
    "cli.codex": frozenset({"--json", "--ephemeral", "--ignore-user-config", "--config",
                            "--sandbox", "--color", "--skip-git-repo-check", "--cd", "--model", "--output-schema"}),
    "cli.grok": frozenset({"--cwd", "--prompt-file", "--output-format", "--sandbox",
                           "--permission-mode", "--no-subagents", "--disable-web-search", "--disallowed-tools",
                           "--verbatim", "--model", "--reasoning-effort",
                           "--max-turns", "--json-schema", "--session-id"}),
    "cli.antigravity": frozenset({"--input-format", "--output-format", "--model", "--effort",
                                  "--print", "--print-timeout", "--disable-slash-commands",
                                  "--dangerously-skip-permissions", "--settings"}),
}
REQUIRED_SUBCOMMANDS = {
    "cli.antigravity": frozenset({"acp", "models"}),
}
_DECLARATION = re.compile(
    r"^[ \t]*(?:-[A-Za-z0-9?],[ \t]+)?(--[a-z][a-z0-9-]*)"
    r"(?:[ =]+(?:<[^>\r\n]+>|\[[^\]\r\n]+\]))?[ \t]*\r?$", re.MULTILINE)
_GO_DECLARATION = re.compile(r"^[ \t]+(--[a-z][a-z0-9-]*)(?:[ \t]+[^\r\n]*)?\r?$", re.MULTILINE)
_GO_SUBCOMMAND = re.compile(r"^[ \t]+([a-z][a-z0-9-]*)[ \t]+[^\r\n]*\r?$", re.MULTILINE)


def contract_sha256(component: str) -> str:
    contract = {"version": 1, "arguments": HELP_ARGUMENTS[component],
                "options": sorted(REQUIRED_OPTIONS[component]),
                "declaration": _GO_DECLARATION.pattern if component == "cli.antigravity" else _DECLARATION.pattern}
    if component in REQUIRED_SUBCOMMANDS:
        contract["subcommands"] = sorted(REQUIRED_SUBCOMMANDS[component])
    if component == "cli.grok":
        root = Path(__file__).resolve().parent
        prompt = root / "__ar_compatibility_prompt__.json"
        argv = _grok_probe_command(Path(sys.executable), root, root, prompt)
        replacements = {str(Path(sys.executable).resolve()): "<executable>",
                        str(root): "<workspace>", str(prompt): "<prompt>"}
        contract["argument_probe"] = "network-isolated-empty-auth-adapter-v1"
        contract["adapter_argv"] = [replacements.get(word, word) for word in argv]
    return hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest()


def qualified(evidence: list[str], component: str) -> bool:
    prefix = EVIDENCE_PREFIX + contract_sha256(component) + "; help-sha256="
    suffix = r"[0-9a-f]{64}; advertised options only"
    if component == "cli.grok":
        suffix += r"; offline-argv-sha256=[0-9a-f]{64}; unauthenticated arguments only"
    return any(re.fullmatch(re.escape(prefix) + suffix, row) is not None for row in evidence)


def help_evidence(component: str, payload: bytes) -> str:
    if not payload or len(payload) > MAX_HELP_BYTES:
        raise ValueError("CLI help output exceeds its byte bound or is empty")
    try:
        text = payload.decode("utf-8")
    except UnicodeError as error:
        raise ValueError("CLI help output is not UTF-8") from error
    if "\x00" in text:
        raise ValueError("CLI help output contains a null byte")
    if component == "cli.antigravity":
        usage = re.split(r"^Usage of [^\r\n]+:[ \t]*\r?$", text, maxsplit=1, flags=re.MULTILINE)
        body = usage[1] if len(usage) == 2 else ""
        parts = re.split(r"^Available subcommands:[ \t]*\r?$", body, maxsplit=1, flags=re.MULTILINE)
        declarations = parts[0]
        subcommands = parts[1] if len(parts) == 2 else ""
        missing = REQUIRED_OPTIONS[component] - set(_GO_DECLARATION.findall(declarations))
        missing_sub = REQUIRED_SUBCOMMANDS[component] - set(_GO_SUBCOMMAND.findall(subcommands))
        if missing or missing_sub:
            detail = ", ".join(sorted(missing | missing_sub))
            raise ValueError("CLI help lacks required adapter options: " + detail)
    else:
        # Both adapters use long help with stand-alone option headers. Do not
        # qualify descriptive prose, examples, or similarly prefixed option names.
        sections = re.split(r"^Options:[ \t]*\r?$", text, flags=re.MULTILINE)
        declarations = sections[1] if len(sections) == 2 else ""
        declarations = re.split(r"^[A-Za-z][A-Za-z ]*:[ \t]*\r?$", declarations, maxsplit=1,
                                flags=re.MULTILINE)[0]
        missing = REQUIRED_OPTIONS[component] - set(_DECLARATION.findall(declarations))
        if missing:
            raise ValueError("CLI help lacks required adapter options: " + ", ".join(sorted(missing)))
    return (EVIDENCE_PREFIX + contract_sha256(component) + "; help-sha256="
            + hashlib.sha256(payload).hexdigest() + "; advertised options only")


def probe_help(executable: Path, component: str, work: Path) -> str:
    # The enclosing updater owns this process group/cgroup and its total budget.
    # A temporary empty home prevents reading login, user config, or project MCP.
    with tempfile.TemporaryDirectory(prefix="help-", dir=work) as temporary:
        home = Path(temporary)
        (home / ".codex").mkdir(mode=0o700)
        (home / ".grok").mkdir(mode=0o700)
        (home / ".gemini").mkdir(mode=0o700)
        environment = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home),
                       "CODEX_HOME": str(home / ".codex"), "GROK_HOME": str(home / ".grok"),
                       "NO_COLOR": "1", "GROK_NO_AUTO_UPDATE": "1",
                       "GROK_DISABLE_AUTOUPDATER": "1", "AGY_CLI_DISABLE_AUTO_UPDATE": "1"}
        with tempfile.TemporaryFile(dir=work) as output, tempfile.TemporaryFile(dir=work) as errors:
            deadline = time.monotonic() + HELP_TIMEOUT_SECONDS
            process = subprocess.Popen([str(executable), *HELP_ARGUMENTS[component]], cwd=home,
                                       env=environment, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=errors, shell=False)
            try:
                while True:
                    result = process.poll()
                    if (time.monotonic() >= deadline or
                            os.fstat(output.fileno()).st_size + os.fstat(errors.fileno()).st_size > MAX_HELP_BYTES):
                        raise RuntimeError("CLI help probe exceeded its time or output bound")
                    if result is not None:
                        break
                    time.sleep(0.05)
                if component == "cli.antigravity":
                    # Go's flag.Usage writes --help to stderr with exit code 0.
                    if result != 0 or os.fstat(output.fileno()).st_size:
                        raise ValueError("CLI help probe did not exit cleanly")
                    errors.seek(0)
                    evidence = help_evidence(component, errors.read(MAX_HELP_BYTES + 1))
                else:
                    if result != 0 or os.fstat(errors.fileno()).st_size:
                        raise ValueError("CLI help probe did not exit cleanly")
                    output.seek(0)
                    evidence = help_evidence(component, output.read(MAX_HELP_BYTES + 1))
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
    if component == "cli.grok":
        evidence += probe_grok_arguments(executable, work)
    return evidence


def _grok_probe_command(executable: Path, workspace: Path, scratch: Path, prompt: Path) -> list[str]:
    from .model_provider import ModelMessage, ModelRequest, ModelToolDefinition
    from .native_cli_provider import GrokCliModelAdapter
    adapter = GrokCliModelAdapter(executable=executable.resolve(),
        workspace_root=workspace, scratch_root=scratch, model="grok-4.7",
        reasoning_effort="high", max_turns=3)
    request = ModelRequest("offline-cli-compatibility", (ModelMessage("user", "Offline argument check."),),
        tools=(ModelToolDefinition("qualification_read", "Synthetic; never executed.",
            {"type": "object", "properties": {}, "required": [], "additionalProperties": False}),))
    return adapter._command(request, prompt)


def probe_grok_arguments(executable: Path, work: Path) -> str:
    # Help can advertise flags that are mutually exclusive. Exercise the real
    # adapter's mediated-tool branch, stopping at the missing-login boundary.
    # No credentials are inherited and the child cannot reach any network.
    sandbox = Path("/usr/bin/bwrap")
    if not sandbox.is_file() or not os.access(sandbox, os.X_OK):
        raise RuntimeError("CLI offline argument sandbox unavailable: /usr/bin/bwrap")
    with tempfile.TemporaryDirectory(prefix="argv-", dir=work) as temporary:
        home = Path(temporary).resolve()
        (home / ".grok").mkdir(mode=0o700)
        workspace, scratch = home / "workspace", home / "scratch"
        workspace.mkdir(mode=0o700)
        scratch.mkdir(mode=0o700)
        prompt = scratch / "prompt.json"
        prompt.write_text('{"type":"acp","content":[{"type":"text","text":"Offline argument check; no network is available."}]}',
                          encoding="utf-8")
        command = _grok_probe_command(executable, workspace, scratch, prompt)
        argv = ["/usr/bin/bwrap", "--unshare-user", "--unshare-pid", "--unshare-net", "--die-with-parent",
                "--bind", "/", "/", "--proc", "/proc", "--dev-bind", "/dev", "/dev", "--", *command]
        environment = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home),
                       "GROK_HOME": str(home / ".grok"), "NO_COLOR": "1",
                       "GROK_NO_AUTO_UPDATE": "1", "GROK_DISABLE_AUTOUPDATER": "1"}
        with tempfile.TemporaryFile(dir=work) as output, tempfile.TemporaryFile(dir=work) as errors:
            deadline = time.monotonic() + HELP_TIMEOUT_SECONDS
            process = subprocess.Popen(argv, cwd=workspace, env=environment,
                stdin=subprocess.DEVNULL, stdout=output, stderr=errors, shell=False)
            try:
                while True:
                    result = process.poll()
                    if (time.monotonic() >= deadline or
                            os.fstat(output.fileno()).st_size + os.fstat(errors.fileno()).st_size > MAX_HELP_BYTES):
                        raise RuntimeError("CLI argument probe exceeded its time or output bound")
                    if result is not None:
                        break
                    time.sleep(0.05)
                output.seek(0)
                errors.seek(0)
                stdout, stderr = output.read(MAX_HELP_BYTES + 1), errors.read(MAX_HELP_BYTES + 1)
                try:
                    reply = json.loads(stdout)
                except (ValueError, UnicodeError):
                    reply = None
                stderr_lines = [line for line in stderr.splitlines()
                                if not line.startswith(b"warning: --disallowed-tools ")]
                if (result != 1 or not isinstance(reply, dict) or reply.get("type") != "error"
                        or not isinstance(reply.get("message"), str)
                        or not reply["message"].startswith("Not signed in.")
                        or not stderr_lines
                        or not stderr_lines[0].startswith(b"Error: Not signed in.")):
                    raise ValueError("CLI adapter arguments did not reach the offline missing-login boundary")
                return ("; offline-argv-sha256=" + hashlib.sha256(stdout + stderr).hexdigest()
                        + "; unauthenticated arguments only")
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
