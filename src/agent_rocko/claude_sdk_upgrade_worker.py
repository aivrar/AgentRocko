"""Install the current official SDK wheel in an inactive, AR-owned venv.

Invoked by the existing bounded/resource-owned update process, on request. No login
or inference, no source builds, no ambient pip config, and no global packages.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.request
from urllib.parse import unquote
import uuid

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .group_launch import base_interpreter
from .claude_sdk_runtime import COMPONENT, MINIMUM_VERSION, SOURCE_URL, VERSION
from .native_cli_compatibility import HELP_TIMEOUT_SECONDS
from .native_cli_runtime import sync_directory, write_document
from .native_cli_updates import _SameHostRedirectHandler, _version_key

MAX_ENV_BYTES = 1024**3
MAX_FILES = 16000
MAX_REPORT_BYTES = 2 * 1024**2
MAX_DEPENDENCIES = 64
PACKAGE_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?")
PACKAGE_VERSION = re.compile(r"[0-9][A-Za-z0-9.!+_-]{0,127}")


def dependency_plan(path, version, *, direct=False):
    """Project pip's report to a bounded exact wheel plan, never executable text."""
    raw = read_bounded_bytes(path, max_bytes=MAX_REPORT_BYTES)
    report = loads_bounded_json(raw, max_bytes=MAX_REPORT_BYTES)
    if (not isinstance(report, dict) or report.get("version") != "1"
            or not isinstance(report.get("pip_version"), str)
            or not PACKAGE_VERSION.fullmatch(report["pip_version"])
            or not isinstance(report.get("install"), list)
            or not 0 < len(report["install"]) <= MAX_DEPENDENCIES):
        raise ValueError("invalid SDK dependency report")
    environment = report.get("environment")
    if (not isinstance(environment, dict) or not 0 < len(environment) <= 32
            or any(not re.fullmatch(r"[a-z_]{1,64}", key)
                   or not isinstance(value, str) or len(value) > 256
                   or any(ord(char) < 32 for char in value)
                   for key, value in environment.items())):
        raise ValueError("invalid SDK dependency environment")
    wheels = {}
    for item in report["install"]:
        if not isinstance(item, dict):
            raise ValueError("invalid SDK dependency entry")
        metadata, download = item.get("metadata"), item.get("download_info")
        if not isinstance(metadata, dict) or not isinstance(download, dict):
            raise ValueError("invalid SDK dependency metadata")
        name, chosen = metadata.get("name"), metadata.get("version")
        if (not isinstance(name, str) or not PACKAGE_NAME.fullmatch(name)
                or not isinstance(chosen, str) or not PACKAGE_VERSION.fullmatch(chosen)):
            raise ValueError("invalid SDK dependency identity")
        name = re.sub(r"[-_.]+", "-", name).lower()
        if (name in wheels or item.get("is_direct") is not direct
                or item.get("is_yanked") is not False
                or item.get("requested") is not (direct or name == "claude-agent-sdk")):
            raise ValueError("ambiguous SDK dependency selection")
        url, archive = download.get("url"), download.get("archive_info")
        if (not isinstance(url, str) or len(url) > 2048
                or not re.fullmatch(r"https://files\.pythonhosted\.org/packages/[A-Za-z0-9_./%+!-]+\.whl", url)
                or not re.fullmatch(r"https://files\.pythonhosted\.org/packages/[A-Za-z0-9_./+!-]+\.whl", unquote(url))
                or any(part in {"", ".", ".."} for part in unquote(url).split("/")[3:])
                or re.sub(r"[-_.]+", "-", unquote(url).rsplit("/", 1)[1].split("-")[0]).lower() != name
                or not isinstance(archive, dict) or not isinstance(archive.get("hashes"), dict)):
            raise ValueError("unsafe SDK dependency wheel")
        digest = archive["hashes"].get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("SDK dependency wheel requires SHA-256")
        wheels[name] = {"name": name, "version": chosen, "url": url, "sha256": digest}
    if wheels.get("claude-agent-sdk", {}).get("version") != version:
        raise ValueError("SDK dependency plan differs from requested version")
    return {"pip_version": report["pip_version"], "environment": environment,
            "report_sha256": hashlib.sha256(raw).hexdigest(),
            "wheels": [wheels[name] for name in sorted(wheels)]}


def install_dependencies(tree, python, environment, version):
    # Both pip passes share the original install budget. The outer owned worker
    # still bounds the whole update, including venv creation and compatibility.
    deadline = time.monotonic() + 90
    pip = [str(python), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
           "install", "--no-input", "--no-cache-dir", "--only-binary=:all:",
           "--ignore-installed", "--timeout", "15", "--retries", "1"]

    def bounded(arguments):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("SDK dependency installation exceeded its bound")
        return run(pip + arguments, tree, environment, timeout=remaining)

    bounded(["--dry-run", "--index-url", "https://pypi.org/simple",
             "--report", str(tree / "resolve-report.json"), f"claude-agent-sdk=={version}"])
    plan = dependency_plan(tree / "resolve-report.json", version)
    requirements = "".join(f"{wheel['name']} @ {wheel['url']} --hash=sha256:{wheel['sha256']}\n"
                           for wheel in plan["wheels"])
    lock = tree / "requirements.lock"
    with lock.open("x", encoding="utf-8", newline="\n") as target:
        target.write(requirements)
    evidence = {
        "schema_version": 1, "sdk_version": version, "pip_version": plan["pip_version"],
        "environment": plan["environment"], "wheels": plan["wheels"],
        "resolve_report_sha256": plan["report_sha256"],
        "requirements_sha256": hashlib.sha256(requirements.encode("utf-8")).hexdigest(),
    }
    write_document(tree / "dependency-plan.json", evidence)
    # Exact direct URLs need no index. Keep dependency resolution enabled so an
    # omitted/incompatible dependency fails rather than silently going missing.
    bounded(["--require-hashes", "--no-index", "--report", str(tree / "install-report.json"),
             "--requirement", str(lock)])
    actual = dependency_plan(tree / "install-report.json", version, direct=True)
    if any(actual[key] != plan[key] for key in ("wheels", "pip_version", "environment")):
        raise ValueError("Installed SDK dependencies differ from the dependency plan")
    write_document(tree / "dependency-plan.json", {
        **evidence, "install_report_sha256": actual["report_sha256"],
    })


def check_storage(tree, *, sync=False):
    count = total = 0
    for directory, dirs, files in os.walk(tree, followlinks=False):
        if any((Path(directory) / name).is_symlink() and not (
                Path(directory) / name == tree / "lib64"
                and (tree / "lib64").resolve() == tree / "lib") for name in dirs):
            raise ValueError("SDK environment contains a linked directory")
        for name in files:
            path = Path(directory) / name
            count += 1
            try:
                if not path.is_symlink():
                    total += path.stat().st_size
                    if sync:
                        with path.open("rb") as source:
                            os.fsync(source.fileno())
                elif path.parent != tree / "bin" or not re.fullmatch(r"python(?:[0-9.]+)?", name):
                    raise ValueError("SDK environment contains an unexpected link")
            except FileNotFoundError:
                if sync:
                    raise
                # pip may retire a temporary download between enumeration/stat.
            if count > MAX_FILES or total > MAX_ENV_BYTES:
                raise ValueError("SDK environment exceeds its storage bound")
    if sync:
        for directory, _dirs, _files in os.walk(tree, topdown=False, followlinks=False):
            sync_directory(Path(directory))


def latest_version():
    opener = urllib.request.build_opener(_SameHostRedirectHandler())
    request = urllib.request.Request(SOURCE_URL, headers={"Accept": "application/json"})
    with opener.open(request, timeout=10) as response:
        payload = response.read(4 * 1024**2 + 1)
        if response.status != 200 or len(payload) > 4 * 1024**2:
            raise ValueError("SDK release metadata exceeds its bound")
    version = json.loads(payload)["info"]["version"]
    if (not isinstance(version, str) or not VERSION.fullmatch(version)
            or _version_key(version) < _version_key(MINIMUM_VERSION)):
        raise ValueError("SDK release is unsupported")
    return version


def run(command, directory, environment, *, timeout=90):
    # The startup runner owns this process group. Keep command diagnostics off
    # the UI: no arbitrary pip/provider prose or inherited account settings.
    with tempfile.TemporaryFile(dir=directory) as output:
        process = subprocess.Popen(command, cwd=directory, env=environment,
                                   stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.STDOUT, shell=False)
        try:
            deadline = time.monotonic() + timeout
            check_at = 0.0
            while process.poll() is None:
                if time.monotonic() >= deadline or os.fstat(output.fileno()).st_size > 1024**2:
                    raise RuntimeError("SDK installation command exceeded its bound")
                if time.monotonic() >= check_at:
                    check_storage(directory)
                    check_at = time.monotonic() + 0.5
                time.sleep(0.05)
            if process.returncode:
                raise RuntimeError("SDK installation or compatibility check failed")
            output.seek(0)
            return output.read(1024**2)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)


def install(tree, version):
    environment = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tree / "probe-home"),
                   "PYTHONDONTWRITEBYTECODE": "1", "DISABLE_AUTOUPDATER": "1",
                   "PIP_CONFIG_FILE": os.devnull, "TMPDIR": str(tree / "tmp")}
    Path(environment["HOME"]).mkdir(mode=0o700)
    Path(environment["TMPDIR"]).mkdir(mode=0o700)
    run([base_interpreter(), "-I", "-m", "venv", "--copies", str(tree)], tree, environment, timeout=30)
    python = tree / "bin/python"
    install_dependencies(tree, python, environment, version)
    # Check the installed public adapter surface and bundle without a model call.
    probe = '''import dataclasses, importlib.metadata, json
from pathlib import Path
import claude_agent_sdk as sdk
from claude_agent_sdk.types import StreamEvent
from claude_agent_sdk._cli_version import __cli_version__
required = {'tools','allowed_tools','mcp_servers','strict_mcp_config','permission_mode',
 'setting_sources','effort','skills','plugins','verbatim_prompts','output_format','cli_path',
 'include_partial_messages'}
assert required <= {field.name for field in dataclasses.fields(sdk.ClaudeAgentOptions)}
assert 'message_id' in {field.name for field in dataclasses.fields(sdk.AssistantMessage)}
assert isinstance(StreamEvent, type)
cli = Path(sdk.__file__).parent / '_bundled/claude'
assert cli.is_file() and not cli.is_symlink()
print(json.dumps({'sdk_version':importlib.metadata.version('claude-agent-sdk'),
 'cli_version':__cli_version__, 'cli_path':str(cli)}))'''
    metadata = json.loads(run([str(python), "-I", "-c", probe], tree, environment, timeout=15))
    if metadata["sdk_version"] != version or not VERSION.fullmatch(metadata["cli_version"]):
        raise ValueError("SDK installed version differs from release metadata")
    cli = Path(metadata["cli_path"])
    relative = cli.relative_to(tree).as_posix()
    output = run([str(cli), "--version"], tree, environment, timeout=15).decode().strip()
    if output != metadata["cli_version"] + " (Claude Code)":
        raise ValueError("Bundled Claude CLI version differs from SDK metadata")
    check_storage(tree, sync=True)
    with cli.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    return {"directory": tree.name, "sdk_version": version, "cli_version": metadata["cli_version"],
            "cli_path": relative, "cli_bytes": cli.stat().st_size, "cli_sha256": digest}


def switch_back(store):
    """Make the retained previous SDK current, with no download. Its bundled CLI must still match its record."""
    from .native_cli_upgrade_worker import last_check, status
    latest, checked = last_check(store, COMPONENT)
    try:
        with ExitStack() as updater:
            try:
                updater.enter_context(store.lock(update=True, writer=True))
            except BlockingIOError:
                status(store, COMPONENT, "deferred", latest=latest, checked=checked,
                       detail="A Claude SDK update is active; retry from Runtime updates.")
                return
            record = store.record()
            if record is None or record["previous"] is None:
                raise ValueError("no previous release is kept")
            entry = record["previous"]
            _, cli = store.paths(entry)
            with cli.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != entry["cli_sha256"]:
                    raise ValueError("previous SDK files differ from their record")
            with tempfile.TemporaryDirectory(dir=store.directory()) as home:
                environment = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": home, "DISABLE_AUTOUPDATER": "1"}
                output = run([str(cli), "--version"], Path(home), environment, timeout=HELP_TIMEOUT_SECONDS).decode().strip()
            if output != entry["cli_version"] + " (Claude Code)":
                raise ValueError("previous bundled Claude CLI version differs from its record")
            store.activate(entry)
            status(store, COMPONENT, "updated", latest=latest, checked=checked,
                   detail=f"Switched to SDK {entry['sdk_version']}, Claude Code {entry['cli_version']}. "
                          "The other release is kept, so this can be undone. Login and model support are separate checks.")
    except Exception as error:
        status(store, COMPONENT, "failed", latest=latest, checked=checked,
               detail=f"Switch failed ({type(error).__name__}). The current release is unchanged.")
        raise


def update(store):
    from .native_cli_upgrade_worker import status
    latest = None
    checked = 0
    try:
        with ExitStack() as updater:
            try:
                updater.enter_context(store.lock(update=True, writer=True))
            except BlockingIOError:
                status(store, COMPONENT, "deferred",
                       detail="A Claude SDK update is active; retry from Runtime updates.")
                return
            status(store, COMPONENT, "checking", detail="Checking the official Claude Agent SDK release.")
            latest = latest_version()
            checked = time.time_ns()
            current = store.record()
            if current and _version_key(current["current"]["sdk_version"]) >= _version_key(latest):
                status(store, COMPONENT, "current", latest=latest, checked=checked,
                       detail="Current SDK and its bundled CLI retained; no login or model call performed.")
                # Nothing else clears a release left behind by an update made during a live call.
                store.prune()
                return
            tree = store.directory() / ("release-" + uuid.uuid4().hex)
            tree.mkdir(mode=0o700)
            try:
                status(store, COMPONENT, "downloading", latest=latest, checked=checked,
                       detail="Installing the SDK and its bundled CLI in AR portable storage.")
                entry = install(tree, latest)
                # A running call keeps its own release folder and new calls get
                # this one, so publishing never waits for a call.
                status(store, COMPONENT, "activating", latest=latest, checked=checked,
                       detail="Publishing the checked SDK runtime.")
                store.activate(entry)
                store.prune()
                status(store, COMPONENT, "updated", latest=latest, checked=checked,
                       detail=f"SDK {latest}, Claude Code {entry['cli_version']}. Login and model support are separate checks.")
            finally:
                # Only this attempt's unpublished tree can be removed without
                # the execution lock, so busy/failed attempts do not accumulate.
                store.discard_unpublished(tree)
    except Exception as error:
        status(store, COMPONENT, "failed", latest=latest, checked=checked,
               detail=f"SDK update failed ({type(error).__name__}); retry from Runtime updates.")
        raise
