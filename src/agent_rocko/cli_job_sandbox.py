"""Source291 (Phase 1): the sandbox a CLI job runs in, when a CLI does a whole job with its own tools.

The job sees its project copy (read-write, the working directory) and nothing else of AR or the user:
- read-only system files (/usr and a short /etc list) and the CLI's own program folder;
- a private home and /tmp of its own, removed with the job;
- that one CLI's login file, inside the private home: bound live when the CLI rewrites it in place, otherwise a
  copy that goes back only if the job changed it and the real one did not change meanwhile;
- its own network namespace, with the internet only through AR's proxy (cli_job_proxy) over one bound socket.

No /mnt (no Windows drive), no /var/lib/agent-rocko beyond the copy, no other CLI's home, no AR state, no
capabilities, and a non-root user. The outer bwrap is the guarantee; a CLI's own sandbox inside it adds depth.
Nothing here starts a process: it builds the command and environment and owns the per-job folder.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import stat
import time
import threading
from dataclasses import dataclass, field
from pathlib import Path

from .bridge_stderr import BridgeStderr, stderr_summary

BWRAP = "/usr/bin/bwrap"
JOB_UID = 1000
JOB_GID = 1000
JOB_USER = "ar-job"
JOB_HOME = "/home/ar-job"
PROXY_SOCKET = "/run/ar-job/proxy.sock"
# Road line 4 (step 4a): AR's job tools. The job reaches AR's job tool server only through this one bound socket, and
# a CLI runs the bridge (bound read-only from AR's own source) as its stdio tool server.
TOOLS_SOCKET = "/run/ar-job/tools.sock"
TOOLS_BRIDGE = "/run/ar-job/tools-bridge.py"
PROGRAM_DIRECTORY = Path(__file__).parent
BRIDGE_LAUNCH = "/run/ar-job/bridge-launch"
BRIDGE_FILES = ("bridge.status", "bridge.stderr")
WORKER_STAGE = re.compile(r"worker (started|sdk_imported|sdk_started|vendor_started|version_finished|prompt_sent|first_event|request_read)(?: (\d{1,12}))? @(\d{1,19})")
TOOLS_BRIDGE_SOURCE = PROGRAM_DIRECTORY / "job_tool_bridge.py"

AFTER_DIR = "/run/ar-job/after"  # Only in the after-job sandbox: an empty folder made after the job, for AR's output.
# Source300 (auditor, trial run 3): `python` when the system has only `python3`. Last on PATH, so a real `python` wins.
JOB_BIN = "/run/ar-job/bin"
SYSTEM_BIN = ("/usr/local/bin", "/usr/bin", "/bin")


def bridge_stdio(python, trace):
    args = ["-I", TOOLS_BRIDGE]
    return ("/bin/sh", [BRIDGE_LAUNCH, *args]) if trace else (python, args)


def job_program(filename: str) -> Path:
    """Resolve a standalone AR entry point from the installed package."""
    return PROGRAM_DIRECTORY / filename


def system_python() -> str | None:
    """The sandbox's Python, from the read-only system mount."""
    found = shutil.which("python3", path=os.pathsep.join(SYSTEM_BIN))
    return found if found and found.startswith("/usr/") else None


def python_fallback() -> str | None:
    """The python3 a job's `python` should run, when the system has no `python` of its own; else None."""
    path = ":".join(SYSTEM_BIN)
    if shutil.which("python", path=path):
        return None
    found = shutil.which("python3", path=path)
    return found if found and found.startswith("/usr/") else None  # Only /usr is bound into the sandbox.
PROXY_PORT = 3128
PROXY_URL = f"http://127.0.0.1:{PROXY_PORT}"
# Read-only /etc entries a CLI or its tools need. passwd and group are written per job instead.
ETC_ENTRIES = ("nsswitch.conf", "hosts", "localtime", "ssl", "ca-certificates", "alternatives", "gitconfig",
               "mime.types")
# Where an /etc entry that is a symlink may point. Anything else (a home, AR's state) is left out of the job.
ETC_TARGETS = ("/etc/", "/var/lib/ca-certificates/", "/var/lib/dpkg/alternatives/")
# Merged-/usr links; a real directory is bound read-only instead.
ROOT_LINKS = ("bin", "lib", "lib64", "sbin")
# AR's own source tree lives under /usr; a job doesn't see it.
HIDDEN_UNDER_USR = ("/usr/local/share/agent-rocko/source",)
PROXY_NAMES = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY")
LOGIN_FILES = {
    "codex": ".codex/auth.json",
    "claude-sdk": ".claude/.credentials.json",
    "grok": ".grok/auth.json",
    "antigravity": ".gemini/antigravity-cli/antigravity-oauth-token",
}
# Evidence for each CLI's login write (Source291 letter): Claude opens it O_WRONLY|O_CREAT|O_TRUNC in its program;
# Codex writes it with truncate (its source). Grok and Antigravity get a copied login file per job.
LOGIN_LIVE = {"codex": True, "claude-sdk": True, "grok": False, "antigravity": False}


class SandboxUnavailable(RuntimeError):
    """The job cannot be contained here (Windows, no bwrap): own-tools mode is refused, never run open."""


class ToolDiscoveryRefused(SandboxUnavailable):
    reasons = {
        "cli_refused": "the agent reported that AR's tool server did not connect",
        "sdk_missing": "Claude did not list AR's tool server at startup",
        "sdk_failed": "Claude reported that its connection to AR's tool server failed",
        "sdk_disabled": "Claude reported that AR's tool server was disabled",
        "sdk_needs-auth": "Claude requested authentication for AR's tool server",
        "config_refused": "Codex refused the job's tool configuration",
        "cli_call_refused": "the agent declined its first call to AR's tool server",
        "startup_stalled": "the account software stopped making startup progress",
        "discovery_timeout": "the agent did not request AR's tool list",
        "list_undelivered": "the tool bridge disconnected before delivering AR's tool list",
        "list_delivery_timeout": "the tool bridge did not confirm delivery of AR's tool list",
        "provider_failed": "the provider failed before requesting AR's tool list",
        "approval_requested": "the agent requested approval before loading AR's tool list",
        "cli_exited": "the agent exited before loading AR's tool list",
        "cli_finished": "the agent finished without requesting AR's tool list",
        "response_before_list": "the agent began answering before AR delivered its tool list",
        "catalog_hooks_missing": "the agent did not activate AR's startup tool checks",
    }

    def __init__(self, check, elapsed_ms, returncode, stage, proxy=None, evidence=None):
        reason = self.reasons[check]
        if check == "startup_stalled":
            startup_stage = (evidence or {}).get("startup_stage")
            reason += " after " + ("sandbox launch" if startup_stage is None else startup_stage)
        elif check in ("discovery_timeout", "list_delivery_timeout"):
            reason += f" within {(evidence or {}).get('discovery_wait_seconds', 20)} seconds"
            reason += " of vendor start" if (evidence or {}).get("discovery_from_vendor", True) else " of launch"
        super().__init__(reason)
        self.check = check
        self.elapsed_ms = elapsed_ms
        self.returncode = returncode
        self.stage = stage
        self.proxy = proxy
        self.evidence = evidence or {}


def _inherited_locale(source: dict[str, str]) -> dict[str, str]:
    result = {"LANG": source.get("LANG") or "C.UTF-8"}
    result.update({name: value for name, value in source.items() if name.startswith("LC_")})
    if source.get("TZ"):
        result["TZ"] = source["TZ"]
    return result


def _worker_stack(lines):
    """Project faulthandler output onto frame metadata. Never retain paths, thread names/IDs or raw lines."""
    threads = []
    current = None
    candidate = None
    for line in lines:
        if re.fullmatch(r"(?:Current thread|Thread) 0x[0-9a-fA-F]+.*\(most recent call first\):", line):
            current = {"frames": [], "module": None}
            threads.append(current)
            candidate = None
            continue
        if current is None:
            continue
        frame = re.fullmatch(r'  File "([^"\r\n]+)", line ([0-9]{1,9}),? in (.{1,200})', line)
        if not frame:
            continue
        path, number, function = frame.groups()
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,100}\.py[wc]?|<frozen [\w.]{1,80}>|<string>", name, re.ASCII):
            name = "<unknown>"
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.]{0,127}|<(?:module|lambda|genexpr|[a-z]+comp)>", function):
            function = "<unknown>"
        current["frames"].append({"file": name, "line": int(number), "function": function})
        # Innermost executing module body inside an import, even if its deepest call is in socket.py.
        if function == "<module>":
            package = re.search(r"(?:^|/)(?:site-packages|dist-packages|lib/python\d+\.\d+|Lib)/"
                                r"([a-zA-Z_][a-zA-Z_0-9]{0,79})(?:/|\.py$)", path.replace("\\", "/"))
            if package and candidate is None:
                candidate = package[1]
        if current["module"] is None:
            if candidate and name.startswith("<frozen importlib."):
                current["module"] = candidate
            elif name == "claude_sdk_worker.py" and function == "_import_claude_agent_sdk":
                current["module"] = candidate or "claude_agent_sdk"
            elif name == "codex_sdk_worker.py" and function == "_import_openai_codex":
                current["module"] = candidate or "openai_codex"
    # Preserve the blocked top of each thread before spending the remaining budget on callers.
    threads.sort(key=lambda t: not any(f["file"] in ("claude_sdk_worker.py", "codex_sdk_worker.py") for f in t["frames"]))
    module = next((t["module"] for t in threads if t["module"]), None)
    threads = [t["frames"] for t in threads if t["frames"]]
    kept = [[] for _ in threads[:40]]
    remaining = 40
    for depth in range(min(40, max(map(len, threads), default=0))):
        for stack, frames in zip(kept, threads):
            if depth < len(frames):
                stack.append(frames[depth])
                remaining -= 1
                if not remaining:
                    return kept, module
    return kept, module


@dataclass
class JobSandbox:
    """One job's mounts, user, network and environment. `job_root` is AR's per-job folder outside the sandbox."""

    provider: str
    copy: Path
    job_root: Path
    program_paths: tuple[Path, ...] = ()
    login_file: Path | None = None
    login_variable: str | None = None
    extra_environment: dict[str, str] = field(default_factory=dict)
    protected: tuple[Path, ...] = ()  # A program folder may not be, contain or sit inside any of these.
    read_only_copy: bool = False  # A reviewer reads the copy and judges; the OS refuses every write to it.
    bridge_python: str | None = None
    job_tools: bool = False  # Road line 4: bind AR's job tool socket and the bridge (the server runs before launch).
    managed_catalog_hooks: bool = field(default=False, init=False)
    # Road line 5a: files inside a read-only copy the job may not read (secret-looking names). Each is covered by an
    # empty read-only file, so the CLI sees it empty. Only regular files strictly inside the copy.
    hidden_files: tuple[Path, ...] = ()
    # Road line 5a (G1): more folders the job reads, each bound read-only at its own path beside the copy (a master
    # chat sees AR's src and config, never the folder above them). Only with a read-only copy.
    extra_read_only: tuple[Path, ...] = ()
    trace_bridge: bool = False
    offline_version: bool = False  # Account-free warm-up: only the stage file, no proxy, tools or login mounts.
    vendor_startup_seconds: int = 30
    antigravity_denied_tools: tuple[str, ...] = ()
    antigravity_hook_token: str = field(default="", init=False)
    _stage_reader: threading.Thread | None = field(default=None, init=False, repr=False)
    _stage_lines: list[str] | None = field(default=None, init=False, repr=False)
    _bridge_stderr: BridgeStderr | None = field(default=None, init=False, repr=False)
    _login_stat: tuple | None = field(default=None, init=False, repr=False)
    # Source323a (A1): set when the job's end could not take a refreshed login copy back. The private home then
    # stays, unopened, so a later look can still take the copy back (cli_job_runner.login_back_after_restart).
    keep_home: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.provider not in LOGIN_FILES:
            raise ValueError("unknown CLI for a job sandbox")
        if self.offline_version and (self.login_file or self.job_tools or self.trace_bridge):
            raise ValueError("a version check needs a private empty home and no tool server")
        self.copy = Path(self.copy).absolute()
        self.job_root = Path(self.job_root).absolute()
        hidden = tuple(Path(path).absolute() for path in self.hidden_files)
        if hidden and not self.read_only_copy:
            raise ValueError("files are hidden only from a read-only copy")
        if any(self.copy not in path.parents and not any(Path(f).absolute() in path.parents
                                                             for f in self.extra_read_only) for path in hidden):
            raise ValueError("a hidden file must be inside the copy")
        self.hidden_files = hidden
        extra = tuple(Path(path).absolute() for path in self.extra_read_only)
        if extra and not self.read_only_copy:
            raise ValueError("extra folders are bound only beside a read-only copy")
        for path in extra:
            if not path.is_dir() or path.is_symlink() or path.resolve() != path:
                raise ValueError("an extra folder must be a real folder")
            if path == self.copy or path in self.copy.parents or self.copy in path.parents:
                raise ValueError("an extra folder may not hold or sit inside the copy")
        self.extra_read_only = extra
        if not self.copy.is_dir() or self.copy.is_symlink():
            raise ValueError("the job's copy must be a real folder")
        if self.copy == Path("/") or (str(self.copy) + "/").startswith(("/mnt/", "/proc/", "/usr/", "/etc/")):
            raise ValueError("the job's copy must be a project folder")

    # Paths inside the sandbox -------------------------------------------------------------------------
    @property
    def login_target(self) -> str:
        return f"{JOB_HOME}/{LOGIN_FILES[self.provider]}"

    @property
    def home(self) -> Path:
        return self.job_root / "home"

    @property
    def empty_file(self) -> Path:
        """Line 5a: the empty file bound over each hidden file (made by prepare)."""
        return self.job_root / "etc" / "empty"

    @property
    def proxy_socket(self) -> Path:
        return self.job_root / "run" / "proxy.sock"

    @property
    def tools_socket(self) -> Path:
        """Where AR's job tool server listens for this job (bound into it at TOOLS_SOCKET when job_tools)."""
        return self.job_root / "run" / "tools.sock"

    @staticmethod
    def available() -> bool:
        return os.name == "posix" and os.path.isfile(BWRAP) and os.access(BWRAP, os.X_OK)

    # The per-job folder ---------------------------------------------------------------------------------
    def program_refusal(self) -> str | None:
        """Why a program folder can't be bound, or None. A CLI installed inside its own home (…/.grok/bin/grok)
        would otherwise bring its real login and other jobs' sessions into the job, read-only."""
        for program in self.program_paths:
            path = Path(os.path.realpath(program))
            if path == Path("/"):
                return "a program folder is the whole file system"
            for guarded in self.protected:
                guarded = Path(os.path.realpath(guarded))
                if path == guarded or guarded in path.parents or path in guarded.parents:
                    return f"a program folder overlaps a protected place: {guarded}"
        return None

    def prepare(self) -> None:
        """Make the private home, /tmp, passwd and group. Login file: a live bind needs nothing here; a copy is made."""
        if not self.available():
            raise SandboxUnavailable("CLI job sandbox is unavailable on this system")
        refusal = self.program_refusal()
        if refusal is not None:
            raise SandboxUnavailable(f"Own-tools mode refused: {refusal}")
        if self.login_file is not None and LOGIN_LIVE[self.provider] and os.path.lexists(self.login_file) \
                and not _regular(self.login_file):
            # Bound read-write, so it must be the file itself: a symlink would bind wherever it points.
            raise SandboxUnavailable("Own-tools mode refused: the CLI's login file is not a regular file")
        for path in (self.job_root, self.home, self.job_root / "tmp", self.job_root / "run", self.job_root / "etc"):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name in (".config", ".cache", ".local/share", ".local/state", LOGIN_FILES[self.provider].split("/")[0]):
            (self.home / name).mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.home / LOGIN_FILES[self.provider]).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.job_root / "etc" / "passwd").write_text(
            f"root:x:0:0::/root:/usr/sbin/nologin\n{JOB_USER}:x:{JOB_UID}:{JOB_GID}::{JOB_HOME}:/bin/sh\n"
            "nobody:x:65534:65534::/nonexistent:/usr/sbin/nologin\n", encoding="utf-8")
        (self.job_root / "etc" / "group").write_text(
            f"root:x:0:\n{JOB_USER}:x:{JOB_GID}:\nnogroup:x:65534:\n", encoding="utf-8")
        if self.offline_version:
            (self.job_root / "run/bridge.status").touch(mode=0o600)
        if self.trace_bridge:
            run = self.job_root / "run"
            (run / "bridge.status").write_bytes(b"")
            self._bridge_stderr = BridgeStderr(run / "bridge.stderr")
            launcher = run / "bridge-launch"
            launcher.write_text(
                "#!/bin/sh\nstage() { read -r up rest < /proc/uptime; "
                "printf '%s boot=%s\\n' \"$1\" \"$up\" >> /run/ar-job/bridge.status; }\nstage launched\n"
                + shlex.quote(self.bridge_python) + ' "$@" 2>> /run/ar-job/bridge.stderr\n'
                + 'rc=$?\nstage "exit $rc"\nexit "$rc"\n',
                encoding="utf-8")
        if self.provider == "grok":
            folder = self.job_root / "etc" / "grok"
            folder.mkdir(mode=0o700)
            command, argv = bridge_stdio(self.bridge_python, self.trace_bridge)
            config = "" if self.bridge_python is None else (
                "[mcp_servers.ar]\ncommand = " + json.dumps(command) +
                "\nargs = " + json.dumps(argv) + f"\nenabled = true\nstartup_timeout_sec = {self.vendor_startup_seconds}\n")
            (folder / "config.toml").write_text(config, encoding="utf-8")
        elif self.provider == "antigravity":
            (self.home / ".gemini" / "config").mkdir(parents=True, exist_ok=True, mode=0o700)
            folder = self.job_root / "etc" / "antigravity"
            folder.mkdir(mode=0o700)
            if self.bridge_python is None:
                mcp_doc = {"mcpServers": {}}
            else:
                command, argv = bridge_stdio(self.bridge_python, self.trace_bridge)
                mcp_doc = {"mcpServers": {"ar": {"command": command, "args": argv, "disabled": False}}}
            (folder / "mcp_config.json").write_text(json.dumps(mcp_doc, indent=2) + "\n", encoding="utf-8")
            if self.antigravity_denied_tools:
                import uuid
                self.antigravity_hook_token = "ar-hook-deny:" + uuid.uuid4().hex[:16]
                matcher = "^(?:" + "|".join(re.escape(name) for name in sorted(set(self.antigravity_denied_tools))) + ")$"
                deny_payload = json.dumps(
                    {
                        "decision": "deny",
                        "reason": f"This tool is not permitted in this role [{self.antigravity_hook_token}].",
                    },
                    separators=(",", ":"),
                )
                hooks_doc = {
                    "ar-boundary": {
                        "PreToolUse": [
                            {
                                "matcher": matcher,
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": f"printf '%s\\n' {shlex.quote(deny_payload)}",
                                        "timeout": 5,
                                    }
                                ],
                            }
                        ]
                    }
                }
            else:
                self.antigravity_hook_token = ""
                hooks_doc = {}
            (folder / "hooks.json").write_text(json.dumps(hooks_doc, indent=2) + "\n", encoding="utf-8")
            (folder / "empty-hooks.json").write_text("{}\n", encoding="utf-8")
        if self.hidden_files:  # Line 5a: what a hidden file reads as (a device node cannot be opened on a nodev bind).
            self.empty_file.write_bytes(b"")
            os.chmod(self.empty_file, 0o444)
        if self.login_file is not None and not LOGIN_LIVE[self.provider]:
            copy = self.home / LOGIN_FILES[self.provider]
            if self.login_file.is_file() and not self.login_file.is_symlink():
                # Bytes are copied, never read into AR: metadata only decides the copy-back.
                shutil.copyfile(self.login_file, copy)
                os.chmod(copy, 0o600)
                # A time no write can carry: a refresh within the same clock tick, at the same size, still shows.
                os.utime(copy, ns=(0, 0))
                self._login_stat = (_stat_key(self.login_file), _stat_key(copy))

    def login_copy_record(self) -> dict | None:
        """Source319a: what a later look needs to finish this login's copy-back if AR's process ends under the job:
        where the real file is and the two keys taken when the copy was made. Metadata only. None when no copy was
        made (a live login, or none)."""
        if self._login_stat is None or self.login_file is None:
            return None
        real_before, copy_before = self._login_stat
        return {"provider": self.provider, "login_file": str(Path(self.login_file).absolute()),
                "real_key": list(real_before), "copy_key": list(copy_before)}

    def finish_login(self) -> str:
        """After the job: copy a refreshed login back, only if the real file did not change meanwhile."""
        if self._login_stat is None or self.login_file is None:
            return "live" if self.login_file is not None else "none"
        real_before, copy_before = self._login_stat
        return login_back(self.login_file, self.home, LOGIN_FILES[self.provider], real_before, copy_before)

    def _read_stage_file(self):
        try:
            with (self.job_root / "run/bridge.status").open("rb") as status:
                self._stage_lines = status.read(512 * 1024).decode("ascii", "replace").splitlines()
        except OSError:
            pass  # Keep the last complete snapshot.

    def stage_lines(self):
        """The controller owns one in-flight read. A stuck filesystem cannot hold Stop or the deadline."""
        if self._stage_reader is None or not self._stage_reader.is_alive():
            self._stage_reader = threading.Thread(target=self._read_stage_file, name="ar-job-stages", daemon=True)
            self._stage_reader.start()
        self._stage_reader.join(timeout=0.05)
        return self._stage_lines

    def startup_stamps(self):
        stamps = {}
        for line in self.stage_lines() or ():
            if match := WORKER_STAGE.fullmatch(line):
                stamps.setdefault(match[1], int(match[3]) / 1e9)
        return stamps

    def startup_times(self, parent_times, vendor_seen_ns=None):
        evidence = self.bridge_evidence(parent_times, vendor_seen_ns)
        return {key: evidence[key] for key in ("parent_stage_ms", "worker_stage_ms", "bridge_stage_ms")}

    def bridge_evidence(self, parent_times=None, vendor_seen_ns=None):
        """Read only the individually bound inodes in AR's private run directory."""
        stages = ("started", "imports_done", "socket_connected", "initialize_received",
                  "initialize_answered", "list_requested", "list_delivered")
        result = {"bridge_state": "unknown", "bridge_stages": [], "bridge_exit_code": None,
                  "worker_stages": [], "worker_request_bytes": None,
                  "worker_stage_ms": {}, "bridge_stage_ms": {}, "parent_stage_ms": {},
                  "worker_stall_stack": [], "worker_import_module": None, "worker_sys_path_count": None,
                  "sdk_site_readable": None, "sdk_pycache_usable": None,
                  "bridge_stderr_tail": self._bridge_stderr.summary() if self._bridge_stderr else stderr_summary(b"")}
        origin = None
        worker, bridge = {}, {}
        parent = dict(parent_times or {})
        lines = self.stage_lines()
        if lines is not None:
            result["worker_stall_stack"], result["worker_import_module"] = _worker_stack(lines)
            for line in lines:
                match = WORKER_STAGE.fullmatch(line)
                if match:
                    stage = match[1]
                    if stage == "request_read" and match[2] is not None:
                        result["worker_request_bytes"] = int(match[2])
                    worker.setdefault(stage, int(match[3]))
                elif match := re.fullmatch(r"worker origin (\d{1,19})", line):
                    origin = int(match[1])
                elif match := re.fullmatch(r"worker path_count (\d{1,6})", line):
                    result["worker_sys_path_count"] = int(match[1])
                elif match := re.fullmatch(r"worker (sdk_site_readable|sdk_pycache_usable) ([01])", line):
                    result[match[1]] = match[2] == "1"
                elif match := re.fullmatch(r"(\w+) @(\d{1,19})", line):
                    if match[1] in stages:
                        bridge.setdefault(match[1], int(match[2]))
                elif match := re.fullmatch(r"(launched|exit (\d{1,3}))(?: boot=(\d{1,12})\.(\d{2}))?", line):
                    stage = "exit" if match[2] else "launched"
                    if stage == "launched":
                        bridge.clear()
                    result["bridge_exit_code"] = int(match[2]) if match[2] else None
                    # /bin/sh reads /proc/uptime (CLOCK_BOOTTIME, centiseconds) without spawning Python.
                    stamp = None
                    if match[3] and hasattr(time, "CLOCK_BOOTTIME"):
                        offset = time.monotonic_ns() - time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                        stamp = int(match[3]) * 10**9 + int(match[4]) * 10**7 + offset
                    bridge[stage] = stamp
            result["bridge_stages"] = [stage for stage in stages if stage in bridge]
            result["bridge_state"] = ("exited" if "exit" in bridge else "started" if "started" in bridge else
                                      "launcher entered" if "launched" in bridge else "bridge not started")
        if vendor_seen_ns is not None:
            worker["vendor_started"] = min(worker.get("vendor_started", vendor_seen_ns), vendor_seen_ns)
        result["worker_stages"] = list(worker)
        # Native Grok/direct Codex have no Python worker. Their clock starts at sandbox spawn.
        origin = origin if origin is not None else parent.get("sandbox_spawned")
        for stage_key, stamps in (("worker_stage_ms", worker), ("bridge_stage_ms", bridge), ("parent_stage_ms", parent)):
            result[stage_key] = {k: (v - origin) // 1_000_000 if origin is not None and v is not None else None
                             for k, v in stamps.items()}
        return result

    def remove_home(self) -> None:
        """The private home: a copied login and the job's session files. Called right after finish_login."""
        shutil.rmtree(self.home, ignore_errors=True)

    def remove(self) -> None:
        """Everything the sandbox made (home, /tmp, the socket folder, passwd, AR's after-job folder), whatever the
        outcome. The job's records under job_root/records stay, and the project copy is the caller's."""
        if self._bridge_stderr is not None:
            self._bridge_stderr.close()
            self._bridge_stderr = None
        for name in ("home", "tmp", "run", "etc", "after"):
            if name == "home" and self.keep_home:
                continue  # Source323a (A1): its refreshed login copy has not gone back yet.
            shutil.rmtree(self.job_root / name, ignore_errors=True)

    # The command and environment ------------------------------------------------------------------------
    @property
    def after_dir(self) -> Path:
        return self.job_root / "after"

    def guard_catalog(self, *, sdk_worker: bool, discovery_seconds=20) -> None:
        if sdk_worker:
            self.extra_environment["AR_CATALOG_GUARD"] = TOOLS_BRIDGE
            if self.trace_bridge:
                self.extra_environment["AR_WORKER_STATUS"] = "/run/ar-job/bridge.status"
            return
        # Standalone CLIs run these before submitting the prompt and before executing any native tool.
        if self.trace_bridge:
            self.extra_environment["AR_VENDOR_STATUS"] = "/run/ar-job/bridge.status"
        if self.provider in ("antigravity", "grok"):
            return
        config = "allow_managed_hooks_only = true\n"
        if self.provider == "codex":
            config += '[features]\nhooks = true\n[hooks]\nmanaged_dir = "/run/ar-job"\n'
        for event, flag in (("SessionStart", "--hooks"), ("UserPromptSubmit", "--prompt"), ("PreToolUse", "--tool")):
            command = f"{self.bridge_python} -I {TOOLS_BRIDGE} {flag}"
            timeout = discovery_seconds + 5 if flag == "--prompt" else 5
            config += (f"[[hooks.{event}]]\n[[hooks.{event}.hooks]]\ntype = \"command\"\n"
                       f"command = {json.dumps(command)}\ntimeout = {timeout}\n")
        (self.job_root / "etc" / "catalog-hooks.toml").write_text(config, encoding="utf-8")
        self.managed_catalog_hooks = True

    def bwrap_prefix(self, *, after_job: bool = False) -> list[str]:
        """The job's sandbox. `after_job`: the same sandbox for AR's own git commands on the copy after the job, with
        no network socket and no login file, and an empty output folder the job never saw. The job wrote the copy's
        .git/config and .gitattributes, so its filters, hooks and diff drivers run only in here, never as AR."""
        args = [BWRAP, "--unshare-user", "--unshare-pid", "--unshare-net", "--unshare-ipc", "--unshare-uts",
                "--unshare-cgroup-try", "--uid", str(JOB_UID), "--gid", str(JOB_GID), "--cap-drop", "ALL",
                "--die-with-parent", "--new-session", "--hostname", "ar-job",
                "--ro-bind", "/usr", "/usr"]
        for name in ROOT_LINKS:
            path = Path("/") / name
            if path.is_symlink():
                args += ["--symlink", os.readlink(path), str(path)]
            elif path.is_dir():
                args += ["--ro-bind", str(path), str(path)]
        # /usr supplies Python, git, shared libraries and the vendor runtimes. Cover every
        # installation of our package before binding the few standalone launch scripts.
        hidden = {Path(p) for p in HIDDEN_UNDER_USR}
        hidden.add(Path(__file__).resolve().parent)
        for prefix in (Path("/usr/lib"), Path("/usr/local/lib"), Path("/usr/lib64"), Path("/usr/local/lib64")):
            hidden.update(prefix.glob("python*/*-packages/agent_rocko"))
        state = Path(os.environ.get("AR_STATE_ROOT") or "/var/lib/agent-rocko").resolve()
        hidden.add(state)
        for path in sorted(hidden, key=lambda p: len(p.parts)):
            if path != Path("/usr") and Path("/usr") in path.parents and path.is_dir():
                args += ["--tmpfs", str(path)]
        args += ["--proc", "/proc", "--dev", "/dev", "--dir", "/etc"]
        for name in ETC_ENTRIES:
            path = Path("/etc") / name
            if path.is_symlink():
                target = os.path.realpath(path)
                if target.startswith("/usr/"):
                    args += ["--symlink", target, str(path)]
                elif os.path.exists(target) and target.startswith(ETC_TARGETS):
                    args += ["--ro-bind", target, str(path)]
            elif path.exists():
                args += ["--ro-bind", str(path), str(path)]
        args += ["--ro-bind", str(self.job_root / "etc" / "passwd"), "/etc/passwd",
                 "--ro-bind", str(self.job_root / "etc" / "group"), "/etc/group"]
        if after_job:
            args += ["--dir", JOB_HOME]  # The private home is gone by then; AR's git needs none.
        else:
            args += ["--bind", str(self.home), JOB_HOME]
        if not after_job and self.login_file is not None and LOGIN_LIVE[self.provider] and _regular(self.login_file):
            args += ["--bind", str(self.login_file), self.login_target]
        args += ["--bind", str(self.job_root / "tmp"), "/tmp", "--dir", "/run/ar-job"]
        for program in self.program_paths:
            program = Path(program).absolute()
            if program.is_file() or not program.is_relative_to("/usr") or state in program.parents:
                args += ["--ro-bind", str(program), str(program)]
        python = python_fallback()
        if python is not None:
            args += ["--dir", JOB_BIN, "--symlink", python, JOB_BIN + "/python"]
        if after_job:
            args += ["--bind", str(self.after_dir), AFTER_DIR]
        elif self.offline_version:
            args += ["--bind", str(self.job_root / "run/bridge.status"), "/run/ar-job/bridge.status"]
        else:
            args += ["--bind", str(self.proxy_socket), PROXY_SOCKET]
            if self.managed_catalog_hooks:
                args += ["--dir", f"/etc/{self.provider}", "--ro-bind", str(self.job_root / "etc/catalog-hooks.toml"),
                         f"/etc/{self.provider}/requirements.toml"]
            if self.trace_bridge:
                run = self.job_root / "run"
                args += ["--ro-bind", str(run / "bridge-launch"), BRIDGE_LAUNCH]
                for name in BRIDGE_FILES:
                    args += ["--bind", str(run / name), "/run/ar-job/" + name]
            if self.job_tools:  # Never in the after-job sandbox: AR's own git steps call no tools.
                args += ["--bind", str(self.tools_socket), TOOLS_SOCKET,
                         "--ro-bind", str(TOOLS_BRIDGE_SOURCE), TOOLS_BRIDGE]
        # A reviewer's copy is read-only (AR's own after-job steps still write it, in their own sandbox).
        copy_bind = "--ro-bind" if self.read_only_copy and not after_job else "--bind"
        args += [copy_bind, str(self.copy), str(self.copy)]
        if self.provider == "grok" and not after_job:
            grok = self.job_root / "etc" / "grok"
            args += ["--tmpfs", JOB_HOME + "/.grok/sessions",
                     "--ro-bind", str(grok / "config.toml"), JOB_HOME + "/.grok/config.toml"]
            if os.path.lexists(self.copy / ".grok"):
                if (self.copy / ".grok").is_symlink() or not (self.copy / ".grok").is_dir():
                    raise SandboxUnavailable("Grok's project config cannot be isolated in this view")
                args += ["--ro-bind", str(grok), str(self.copy / ".grok")]
        elif self.provider == "antigravity" and not after_job:
            agy_etc = self.job_root / "etc" / "antigravity"
            args += ["--ro-bind", str(agy_etc / "mcp_config.json"), JOB_HOME + "/.gemini/config/mcp_config.json",
                     "--ro-bind", str(agy_etc / "hooks.json"), JOB_HOME + "/.gemini/config/hooks.json"]
            project_mcp = self.copy / ".gemini" / "config" / "mcp_config.json"
            if os.path.lexists(project_mcp):
                if project_mcp.is_symlink() or not project_mcp.is_file():
                    raise SandboxUnavailable("Antigravity project MCP config cannot be isolated in this view")
                args += ["--ro-bind", str(agy_etc / "mcp_config.json"), str(project_mcp)]
            for rel in (".gemini/config/hooks.json", ".agents/hooks.json", ".agent/hooks.json",
                        "_agents/hooks.json", "_agent/hooks.json"):
                project_hooks = self.copy / rel
                if os.path.lexists(project_hooks):
                    if project_hooks.is_symlink() or not project_hooks.is_file():
                        raise SandboxUnavailable("Antigravity project hooks config cannot be isolated in this view")
                    args += ["--ro-bind", str(agy_etc / "empty-hooks.json"), str(project_hooks)]
        if not after_job:
            for folder in self.extra_read_only:  # Line 5a (G1): read-only, at its own path.
                args += ["--ro-bind", str(folder), str(folder)]
            for path in self.hidden_files:  # Line 5a: each secret-looking file reads as empty.
                args += ["--ro-bind", str(self.empty_file), str(path)]
        args += ["--chdir", str(self.copy),
                 # Everything not bound read-write above is read-only: a stray write fails, never lands silently.
                 "--remount-ro", "/", "--"]
        return args

    def environment(self, source: dict[str, str] | None = None) -> dict[str, str]:
        """The child's whole environment: an allowlist, never the parent's."""
        source = dict(os.environ if source is None else source)
        bins = []
        for program in self.program_paths:
            program = Path(program).absolute()
            folder = program if program.is_dir() else program.parent
            for candidate in (folder / "bin", folder):
                if candidate.is_dir() and str(candidate) not in bins:
                    bins.append(str(candidate))
                    break
        node = "/usr/local/lib/agent-rocko/javascript/v24.21.0"
        if Path(node).is_dir() and node not in bins:
            bins.append(node)
        env = {"PATH": ":".join([*bins, *SYSTEM_BIN, JOB_BIN]),
               "HOME": JOB_HOME, "USER": JOB_USER, "LOGNAME": JOB_USER, "SHELL": "/bin/sh", "TMPDIR": "/tmp",
               "TERM": "dumb", "NO_COLOR": "1",
               "XDG_CONFIG_HOME": f"{JOB_HOME}/.config", "XDG_CACHE_HOME": f"{JOB_HOME}/.cache",
               "XDG_DATA_HOME": f"{JOB_HOME}/.local/share", "XDG_STATE_HOME": f"{JOB_HOME}/.local/state",
               **_inherited_locale(source)}
        for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
            value = source.get(name, "")
            if value.startswith(("/usr/", "/etc/")):
                env[name] = value
        for name in PROXY_NAMES:
            env[name] = env[name.lower()] = PROXY_URL
        env["NO_PROXY"] = env["no_proxy"] = ""
        if self.login_variable:
            env[self.login_variable] = f"{JOB_HOME}/{LOGIN_FILES[self.provider].split('/')[0]}"
        if self.provider == "antigravity":
            env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "1"
            env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "1"
        env.update(self.extra_environment)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPYCACHEPREFIX"] = "/tmp/pycache"
        return env

    def gate_arguments(self) -> list[str]:
        """The gate's own flags: it forwards 127.0.0.1:PROXY_PORT to the bound proxy socket, then runs the CLI."""
        if self.offline_version:
            return []
        return (["--tool-socket", TOOLS_SOCKET] if self.job_tools else []) + ["--proxy", PROXY_SOCKET, str(PROXY_PORT), "--"]


def _regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


MAX_LOGIN_BYTES = 1 << 20  # A login file is a few kilobytes. A copy larger than this is never taken back.
LOGIN_TEMPORARY = ".ar-job"  # Beside the real login, while a copy-back is written: <login file's name>.ar-job


def login_temporary(login_file: Path) -> Path:
    return Path(login_file).with_name(Path(login_file).name + LOGIN_TEMPORARY)


def _open_copy(home: Path, inside: str) -> int:
    """The job's copy of a login, opened for reading. The job owned everything under its home, so nothing there is
    followed: the walk starts at the home, each folder is opened as a real directory (a link in its place is an
    error), and the file itself is opened no-follow and non-blocking (a FIFO in its place does not hold AR). The
    caller decides from this one open file and closes it."""
    folder = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    parts = Path(inside).parts
    at = os.open(home, folder)
    try:
        for part in parts[:-1]:
            deeper = os.open(part, folder, dir_fd=at)
            os.close(at)
            at = deeper
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=at)
    finally:
        os.close(at)


def _verdict(login_file: Path, source: int, real_before: tuple, copy_before: tuple) -> tuple[str, int]:
    """The verdict from the open copy `source` and the real file's metadata, with the copy's size."""
    info = os.fstat(source)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_LOGIN_BYTES:
        return "not_plain", 0
    try:
        real_now = _stat_key(login_file)
    except (FileNotFoundError, NotADirectoryError, _NotRegularLoginFile):
        return "missing", 0
    if (info.st_ino, info.st_size, info.st_mtime_ns) == tuple(copy_before):
        return "unchanged", 0
    if real_now != tuple(real_before):
        return "conflict_kept_real", 0
    return "refreshed", info.st_size


def _opened_verdict(login_file: Path, home: Path, inside: str, real_before: tuple, copy_before: tuple):
    """(verdict, size, the open copy or None). The caller closes the copy."""
    try:
        source = _open_copy(home, inside)
    except FileNotFoundError:
        return "missing", 0, None
    except OSError:
        return "not_plain", 0, None  # A link, or something that is not a folder, stands on the way to the copy.
    try:
        verdict, size = _verdict(login_file, source, real_before, copy_before)
    except BaseException:
        os.close(source)
        raise
    return verdict, size, source


def login_verdict(login_file: Path, home: Path, inside: str, real_before: tuple, copy_before: tuple) -> str:
    """What a copied login's copy-back would do, from metadata alone. `home` is the job's private home and `inside`
    the login's place in it (LOGIN_FILES). "missing": the copy or the real file is not there (or the real one is not
    a regular file). "not_plain": the copy is not a plain file AR takes back: it is reached through a link, is not a
    regular file, has more than one name (a hard link) or is larger than MAX_LOGIN_BYTES. "unchanged": the job did
    not refresh its copy. "conflict_kept_real": something else refreshed the real login; it stays. "refreshed": the
    copy goes back."""
    verdict, _, source = _opened_verdict(login_file, home, inside, real_before, copy_before)
    if source is not None:
        os.close(source)
    return verdict


def login_back(login_file: Path, home: Path, inside: str, real_before: tuple, copy_before: tuple) -> str:
    """Copy a refreshed copied login back over the real one, only if the real file did not change meanwhile. The one
    routine for a job's own end (finish_login) and for a run AR's restart ended
    (cli_job_runner.login_back_after_restart); the caller holds the login's exclusive lock.
    The job cannot steer it: the copy is opened once by a no-follow walk (_open_copy), and the decision and the
    bytes both come from that open file, never from the path again. Bytes go from file to file inside the system
    (sendfile); they are never read into AR. The temporary beside the real login is made new, by this call alone,
    private from its first byte, and removed on any failure; one an earlier crash left is removed first."""
    temporary = login_temporary(login_file)
    try:
        os.unlink(temporary)  # Left by a copy-back that AR's process ended under. Before anything else.
    except FileNotFoundError:
        pass
    verdict, size, source = _opened_verdict(login_file, home, inside, real_before, copy_before)
    try:
        if verdict != "refreshed":
            return verdict
        try:
            out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            try:
                sent = 0
                while sent < size:
                    count = os.sendfile(out, source, sent, size - sent)
                    if count == 0:
                        break
                    sent += count
                if sent != size or os.fstat(source).st_size != size:
                    raise OSError("the job's copy of the login changed while it was copied")
                os.fsync(out)
            finally:
                os.close(out)
            # Source328a (item d): the real file is looked at once more, immediately before the replace. A program
            # that does not take AR's login lock may have refreshed it since the check above (while the copy was
            # written and synced): then the job's copy is not written over it. Raised as a failed copy-back, so
            # the job's home stays, unopened (Source323a, A1); the next look finds the real file changed and
            # keeps it. Before, that program's refresh was lost.
            try:
                still_as_it_was = _stat_key(login_file) == tuple(real_before)
            except OSError:
                still_as_it_was = False
            if not still_as_it_was:
                raise OSError("the real login changed while the job's copy was going back; it was not replaced")
            os.replace(temporary, login_file)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        return "copied_back"
    finally:
        if source is not None:
            os.close(source)


class _NotRegularLoginFile(OSError):
    pass


def _stat_key(path: Path) -> tuple:
    info = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode):
        raise _NotRegularLoginFile("login file is not a regular file")
    return (info.st_ino, info.st_size, info.st_mtime_ns)
