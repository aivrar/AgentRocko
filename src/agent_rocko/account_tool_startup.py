"""Idle, account-free startup of the installed software used by native chat tools."""
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import threading
import time

from .claude_sdk_runtime import ClaudeSdkRuntimeStore, CodexSdkRuntimeStore
from .cli_job_sandbox import JobSandbox, job_program
from .model_provider import ModelExecutionCancelled
from .native_cli_runtime import CLI_NAMES, NativeCliRuntimeStore


PROVIDERS = {
    "claude_agent_sdk": "claude-sdk",
    "codex_cli": "codex",
    "grok_cli": "grok",
    "antigravity_cli": "antigravity",
}


def version_check(root, transport, cancel, times):
    """Use the job launcher and selected release under its shared execution lease."""
    from .cli_job_runner import _protected_paths
    from .native_cli_provider import _run_bounded_process
    provider = PROVIDERS[transport]
    jobs = root / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        sdk = None
        if provider == "claude-sdk":
            sdk = ClaudeSdkRuntimeStore(root)
        elif provider == "codex" and CodexSdkRuntimeStore(root).record() is not None:
            sdk = CodexSdkRuntimeStore(root)
        programs = [job_program("native_cli_launch.py")]
        if sdk:
            python, binary = stack.enter_context(sdk.execution())
            worker = job_program("claude_sdk_worker.py" if provider == "claude-sdk" else "codex_sdk_worker.py")
            programs.extend((python.parent.parent, worker))
            command = [str(python), "-I", str(worker), "--warm-version", str(binary)]
        else:
            component = "cli." + provider
            components = Path(os.environ.get("AR_COMPONENT_ROOT") or root / "components/runtime")
            fallback = components / "components" / component / "bin" / CLI_NAMES[component]
            binary = Path(stack.enter_context(NativeCliRuntimeStore(root).execution(component, str(fallback))))
            if not binary.is_file() or binary.is_symlink():
                raise ValueError("installed account program is unavailable")
            programs.append(binary.parent.parent)
            command = [str(binary), "--version"]
        job = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="account-warm-", dir=jobs)))
        copy = job / "view"
        copy.mkdir()
        box = JobSandbox(provider, copy, job, program_paths=tuple(programs), protected=_protected_paths(None),
                         read_only_copy=True, offline_version=True,
                         login_variable="CODEX_HOME" if provider == "codex" else None,
                         extra_environment={"AR_WORKER_STATUS" if sdk else "AR_VENDOR_STATUS":
                                            "/run/ar-job/bridge.status"})
        box.prepare()
        parent = {}
        try:
            process = _run_bounded_process(command, stdin_bytes=b"", cwd=copy, environment=box.environment(),
                                           timeout_seconds=180, cancellation=cancel, contain_process_tree=True,
                                           sandbox=box, startup_times=parent)
            if process.returncode != 0:
                raise RuntimeError("account version check failed")
            parent["version_finished"] = time.monotonic_ns()
        finally:
            times.update(box.startup_times(parent))


class AccountToolStartup:
    participant_id = "account-tool-startup"

    def __init__(self, root, gateway, fabric, log, page):
        self.root, self.gateway, self.fabric, self.log, self.page = root, gateway, fabric, log, page
        self.stopping = threading.Event()
        self.interrupted = threading.Event()
        self.lock = threading.Lock()
        self.used, self.warmed = set(), set()
        self.page_quiet_until = None
        self.thread = threading.Thread(target=self._run, name="ar-account-tool-startup", daemon=True)

    def first_use(self, provider):
        with self.lock:
            first = provider not in self.used
            self.used.add(provider)
            return first, first and provider not in self.warmed

    def interrupt(self):
        self.interrupted.set()  # The turn never joins or waits for the background process.

    def stop(self):
        self.stopping.set()
        self.interrupt()
        self.page.set()
        if self.thread.ident is not None:
            self.thread.join(10)
        return {"status": "stopped" if not self.thread.is_alive() else "stopping"}

    def _enabled(self):
        from .harness_settings_live import live_env
        return live_env("AR_NATIVE_CLI_PREWARM", "cli_prewarm") != "0"

    def is_set(self):
        """Cancellation signal for the bounded subprocess. Chat interrupts are immediate."""
        if self.stopping.is_set() or self.interrupted.is_set():
            return True
        now = time.monotonic()
        if self.page.is_set():
            if self.page_quiet_until is None:
                from .native_cli_startup import PREWARM_AFTER_PAGE_SECONDS
                self.page_quiet_until = now + PREWARM_AFTER_PAGE_SECONDS
            if now < self.page_quiet_until:
                self.interrupt()
                return True
        if now >= self.next_idle_check:
            self.next_idle_check = now + 1
            if self.fabric._work_running() or not self._enabled():
                self.interrupt()
        return self.interrupted.is_set()

    def _run(self):
        from .gateway_cli_routes import account_runtime_installed
        from .native_cli_startup import PREWARM_AFTER_PAGE_SECONDS, PREWARM_PAGE_WAIT_SECONDS
        try:
            if self.page.wait(PREWARM_PAGE_WAIT_SECONDS):
                self.page_quiet_until = time.monotonic() + PREWARM_AFTER_PAGE_SECONDS
                self.stopping.wait(PREWARM_AFTER_PAGE_SECONDS)
            while not self.stopping.is_set() and (not self._enabled() or self.fabric._work_running()):
                self.stopping.wait(1)
            if self.stopping.is_set():
                return
            for transport in self.gateway.startup_transports():
                if self.stopping.is_set():
                    return
                if account_runtime_installed(self.root, transport):
                    self._warm_when_idle(transport)
        except Exception as error:
            from .log_failure_note import note_failure
            note_failure("native_cli.prewarm_unavailable", "Background account software startup ended.",
                         component="native-cli", error=error, code="prewarm_unavailable")

    def _warm_when_idle(self, transport):
        provider = PROVIDERS[transport]
        attempts = 0
        while not self.stopping.is_set():
            self.interrupted.clear()
            with self.lock:
                if provider in self.used:
                    return
            self.next_idle_check = 0
            if self.is_set():
                self.stopping.wait(1)
                continue
            times = {}
            attempts += 1
            try:
                version_check(self.root, transport, self, times)
            except ModelExecutionCancelled:
                outcome = "yielded" if attempts == 1 else "interrupted_twice"
            except (OSError, RuntimeError, ValueError):
                outcome = "failed"
            else:
                outcome = "completed"
                with self.lock:
                    self.warmed.add(provider)
            self.log.emit(level="WARNING" if outcome == "failed" else "INFO", event_type="native_cli.prewarmed",
                          component="native-cli", message="Background account software version check.",
                          correlation={}, details={"provider": provider, "attempt": attempts, **times}, outcome=outcome, durable=False)
            if outcome != "yielded":
                return
