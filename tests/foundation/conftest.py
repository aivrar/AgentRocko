"""Small installed-code fixture; native payload delivery has separate image gates."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest


# Source241: the live AR state roots. Reading or writing them makes a test depend on, or change, the running app.
LIVE_STATE_ROOTS = ("/var/lib/agent-rocko", "/var/log/agent-rocko")
LIVE_WRITE_PREFIXES = ("/etc/agent-rocko",)  # The installed config and markers: reading is fine, writing is not.
_READ_EVENTS = frozenset({"open", "sqlite3.connect", "os.listdir", "os.scandir"})
_WRITE_EVENTS = frozenset({"os.mkdir", "os.remove", "os.rmdir", "os.rename", "os.symlink", "os.link",
                           "os.truncate", "os.chmod", "os.chown", "os.utime", "shutil.rmtree", "shutil.copyfile",
                           "shutil.move"})
_TWO_PATH_EVENTS = frozenset({"os.rename", "os.symlink", "os.link", "shutil.copyfile", "shutil.move"})
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
_fence = {"armed": False, "touched": []}


def _fenced_path(value):
    if value is None or isinstance(value, int):
        return None
    try:
        return os.path.abspath(os.fsdecode(value))
    except (TypeError, ValueError):
        return None


def _live_state_audit(event, args):
    if not _fence["armed"] or (event not in _READ_EVENTS and event not in _WRITE_EVENTS):
        return
    if event == "open":
        mode, flags = (tuple(args[1:3]) + (None, None))[:2]
        write = ((isinstance(mode, str) and any(char in mode for char in "wax+"))
                 or (isinstance(flags, int) and bool(flags & _WRITE_FLAGS)))
    else:
        write = event in _WRITE_EVENTS
    for value in args[:2 if event in _TWO_PATH_EVENTS else 1]:
        path = _fenced_path(value)
        if path is None:
            continue
        live = any(path == root or path.startswith(root + "/") for root in LIVE_STATE_ROOTS)
        if live or (write and path.startswith(LIVE_WRITE_PREFIXES)):
            _fence["touched"].append((event, path))
            raise PermissionError(f"test touched live AR state: {path} ({event}); use tmp_path, "
                                  "or mark the test live_state with its reason (Source241 fence)")


sys.addaudithook(_live_state_audit)


def pytest_configure(config):
    config.addinivalue_line("markers", "live_state: the test needs the running app's state (say why)")


@pytest.fixture(autouse=True)
def _live_state_fence(request):
    """Source241: any touch of the live state fails the test by name, even when the code under test caught it."""
    if os.name != "posix" or request.node.get_closest_marker("live_state") is not None:
        yield _fence
        return
    _fence["touched"].clear()
    _fence["armed"] = True
    try:
        yield _fence
    finally:
        _fence["armed"] = False
    touched, _fence["touched"][:] = list(_fence["touched"]), []
    if touched:
        pytest.fail(f"test touched live AR state (Source241 fence): {touched[:5]}", pytrace=False)


@pytest.fixture(autouse=True)
def _private_state_root(request, monkeypatch, tmp_path_factory):
    """Source241: code that reads AR_STATE_ROOT gets this test's own folder, never the live default.

    The fence's first wide run caught server starts reading the live update status (served_ui.py:821 and :840)
    because AR_STATE_ROOT was unset; 56 make_server calls across 8 test files share that path. A test that sets the
    variable itself still wins; a test marked live_state keeps the real environment."""
    if os.name != "posix" or request.node.get_closest_marker("live_state") is not None:
        return
    monkeypatch.setenv("AR_STATE_ROOT", str(tmp_path_factory.mktemp("ar-state")))


@pytest.fixture(autouse=True)
def _no_live_resource_broker(monkeypatch):
    """Source235: on an installed distro the broker defaults to the live state under /var/lib/agent-rocko
    (harness_bootstrap.global_resource_broker_enabled). A test that needs one turns it on with its own state."""
    if 'AR_ENABLE_GLOBAL_RESOURCE_BROKER' not in os.environ:
        monkeypatch.setenv('AR_ENABLE_GLOBAL_RESOURCE_BROKER', '0')


@pytest.fixture(autouse=True)
def _no_cooling_left_behind():
    """Cooling is held in one process-wide table, so a test must not leave it to the next one."""
    yield
    from agent_rocko import model_route_cooling
    model_route_cooling._rows.clear()
    model_route_cooling._last_failure.clear()
    model_route_cooling._path = None
    if isinstance(getattr(model_route_cooling, "_ceilings", None), dict):
        model_route_cooling._ceilings.clear()  # Source332a review F5: learned ceilings are process-wide too.
    # Source332a: the saved account facts and the learned-limits root are process-wide too.
    account = sys.modules.get("agent_rocko.account_facts")
    if account is not None:
        account._balances.clear()
        account._limits.clear()
        account._tried.clear()
        account._path = None
    context = sys.modules.get("agent_rocko.model_request_context")
    if context is not None and hasattr(context, "_LIMITS_ROOT"):
        context._LIMITS_ROOT.clear()
    if context is not None:
        context._LEARNED_WINDOWS.clear()


@pytest.fixture(autouse=True)
def _no_grok_delete_left_behind():
    """Source291: a Grok call queues its conversation delete on one process-wide thread. It finishes inside the test
    that queued it, so it never meets the next test's stand-ins (a patched Popen or process runner)."""
    yield
    native = sys.modules.get("agent_rocko.native_cli_provider")
    if native is None:
        return
    import time
    deadline = time.monotonic() + 3 * native.GROK_SESSION_DELETE_SECONDS
    while native._grok_delete_queue.unfinished_tasks and time.monotonic() < deadline:
        time.sleep(0.02)


@pytest.fixture
def blob_files(monkeypatch):
    """Source279: small harness evidence is held as rows in inline.sqlite3. A test that opens, damages or removes the
    blob file itself asks for files with this (put it before fixtures that write evidence). Row damage is covered by
    test_inline_artifact_reader and test_inline_artifact_writer."""
    import agent_rocko.harness_artifacts as artifacts
    monkeypatch.setattr(artifacts, "INLINE_MAX_BYTES", 0)


@pytest.fixture(scope='session')
def code_wheel():
    """Build once for import checks, without copying optional binary bundles.

    These tests exercise installed Python exports, not full offline payload
    delivery. Keep the real pyproject, source and small contract/config files.
    The fixture does not alter the production wheel or the portable image.
    """
    repository = Path(__file__).resolve().parents[2]
    workspace = repository / 'build/test-wheels'
    workspace.mkdir(parents=True, exist_ok=True)
    assert workspace.resolve().is_relative_to(repository.resolve())
    with tempfile.TemporaryDirectory(prefix='code-', dir=workspace) as temporary:
        root = Path(temporary)
        assert root.resolve().parent == workspace.resolve()
        project = root / 'project'
        project.mkdir()
        shutil.copy2(repository / 'pyproject.toml', project / 'pyproject.toml')
        total = 0
        for tree in ('src', 'contracts', 'config/product', 'packaging/linux/requirements'):
            source = repository / tree
            for current, directories, names in os.walk(source, followlinks=False):
                directories[:] = [name for name in directories
                    if name != '__pycache__' and not name.endswith('.egg-info')
                    and name not in {'native-artifacts', 'python-wheels'}]
                for name in names:
                    path = Path(current) / name
                    if path.suffix not in {'.py', '.js', '.mjs', '.cjs', '.json', '.lock', '.txt', '.html', '.css'}:
                        continue
                    assert not path.is_symlink() and path.stat().st_size <= 8 * 1024**2
                    total += path.stat().st_size
                    assert total <= 128 * 1024**2, 'Import fixture unexpectedly contains bulk payloads'
                    destination = project / path.relative_to(repository)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, destination)
        transient = root / 'temp'
        transient.mkdir()
        environment = {**os.environ, 'TEMP': str(transient), 'TMP': str(transient),
            'TMPDIR': str(transient), 'PIP_CACHE_DIR': str(root / 'pip-cache')}
        wheels = root / 'wheels'
        subprocess.run([sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation',
            '--no-index', '--no-cache-dir', '--wheel-dir', str(wheels), str(project)],
            env=environment, check=True, capture_output=True, text=True, timeout=120)
        wheel = next(wheels.glob('agent_rocko-*.whl'))
        assert wheel.stat().st_size < 32 * 1024**2, 'Installed import test must not package native runtimes'
        yield wheel


# Windows run: some modules read POSIX-only names at import or run time (os.O_NOFOLLOW in cli_job_runner,
# fcntl, socket.AF_UNIX). The app runs only in the distro, so on Windows a failure whose own final error is
# exactly one of these is reported as skipped, with that error as the reason. Every other error still fails.
if sys.platform == "win32":
    _POSIX_ONLY = frozenset({
        "ModuleNotFoundError: No module named 'fcntl'",
        "AttributeError: module 'os' has no attribute 'O_NOFOLLOW'",
        "AttributeError: module 'socket' has no attribute 'AF_UNIX'",
    })

    @pytest.hookimpl(hookwrapper=True)
    def pytest_make_collect_report(collector):
        outcome = yield
        report = outcome.get_result()
        if report.failed and isinstance(collector, pytest.Module):
            # The module's own error is the last "E " line; an import error comes wrapped in a CollectError.
            final = [line[1:].strip() for line in str(report.longrepr).splitlines() if line.startswith("E ")][-1:]
            if final and final[0] in _POSIX_ONLY:
                report.outcome = "skipped"
                report.longrepr = (str(collector.path), 0, "Skipped: POSIX-only on Windows: " + final[0])

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(item, call):
        outcome = yield
        report = outcome.get_result()
        if report.failed and call.excinfo is not None and call.excinfo.exconly() in _POSIX_ONLY:
            report.outcome = "skipped"
            report.longrepr = (str(item.path), item.location[1] or 0, "Skipped: POSIX-only on Windows: " + call.excinfo.exconly())


@pytest.fixture
def installed_cli_programs(monkeypatch):
    """Stage the sandbox launchers like an installation outside the Windows project mount."""
    from agent_rocko import cli_job_sandbox as sandbox
    if sys.platform != "linux":
        yield sandbox.PROGRAM_DIRECTORY
        return
    with tempfile.TemporaryDirectory(prefix="ar-cli-", dir="/var/tmp") as directory:
        stage = Path(directory)
        for filename in ("native_cli_launch.py", "claude_sdk_worker.py", "codex_sdk_worker.py", "job_tool_bridge.py"):
            shutil.copyfile(sandbox.PROGRAM_DIRECTORY / filename, stage / filename)
        monkeypatch.setattr(sandbox, "PROGRAM_DIRECTORY", stage)
        monkeypatch.setattr(sandbox, "TOOLS_BRIDGE_SOURCE", stage / "job_tool_bridge.py")
        yield stage
