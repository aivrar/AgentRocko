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

from packaging.utils import parse_wheel_filename
from packaging.version import Version

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .group_launch import base_interpreter
from .claude_sdk_runtime import CODEX_COMPONENT, SOURCE_URL, RELEASE, VERSION, latest_compatible_version, stable_sdk_version
from .native_cli_compatibility import HELP_TIMEOUT_SECONDS
from .native_cli_runtime import sync_directory, write_document
from .native_cli_updates import _SameHostRedirectHandler, _version_key

MAX_ENV_BYTES = 1024**3
MAX_FILES = 16000
MAX_REPORT_BYTES = 2 * 1024**2
MAX_DEPENDENCIES = 64
MAX_DIAGNOSTIC_BYTES = 2048
PACKAGE_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?")
PACKAGE_VERSION = re.compile(r"[0-9][A-Za-z0-9.!+_-]{0,127}")


def dependency_plan(path, version, *, direct=False, package="claude-agent-sdk"):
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
                or item.get("requested") is not (direct or name == package)):
            raise ValueError("ambiguous SDK dependency selection")
        url, archive = download.get("url"), download.get("archive_info")
        if (not isinstance(url, str) or len(url) > 2048
                or not re.fullmatch(r"https://files\.pythonhosted\.org/packages/[A-Za-z0-9_./%+!-]+\.whl", url)
                or not re.fullmatch(r"https://files\.pythonhosted\.org/packages/[A-Za-z0-9_./+!-]+\.whl", unquote(url))
                or any(part in {"", ".", ".."} for part in unquote(url).split("/")[3:])
                or re.sub(r"[-_.]+", "-", unquote(url).rsplit("/", 1)[1].split("-")[0]).lower() != name
                or not isinstance(archive, dict) or not isinstance(archive.get("hashes"), dict)):
            raise ValueError("unsafe SDK dependency wheel")
        if parse_wheel_filename(unquote(url).rsplit("/", 1)[1])[1] != Version(chosen):
            raise ValueError("SDK dependency wheel version mismatch")
        digest = archive["hashes"].get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("SDK dependency wheel requires SHA-256")
        wheels[name] = {"name": name, "version": chosen, "url": url, "sha256": digest}
    if package not in wheels or (version is not None and wheels[package]["version"] != version):
        raise ValueError("SDK dependency plan differs from requested version")
    return {"pip_version": report["pip_version"], "environment": environment,
            "report_sha256": hashlib.sha256(raw).hexdigest(),
            "wheels": [wheels[name] for name in sorted(wheels)]}


def install_dependencies(tree, python, environment, version, package="claude-agent-sdk"):
    # Both pip passes share the original install budget. The outer owned worker
    # still bounds the whole update, including venv creation and compatibility.
    deadline = time.monotonic() + 90
    pip = [str(python), "-I", str(Path(__file__).with_name("sdk_pip.py")), "--isolated", "--disable-pip-version-check",
           "install", "--no-input", "--no-cache-dir", "--only-binary=:all:",
           "--ignore-installed", "--timeout", "15", "--retries", "1"]

    def bounded(arguments):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("SDK dependency installation exceeded its bound")
        return run(pip + arguments, tree, environment, timeout=remaining)

    bounded(["--dry-run", "--index-url", "https://pypi.org/simple",
             "--report", str(tree / "resolve-report.json"), package])
    plan = dependency_plan(tree / "resolve-report.json", None, package=package)
    for wheel in plan["wheels"]:
        chosen = wheel["version"]
        name = wheel["name"]
        release = pypi_json(f"https://pypi.org/pypi/{name}/{chosen}/json")
        if (re.sub(r"[-_.]+", "-", release["info"]["name"]).lower() != name
                or Version(release["info"]["version"]) != Version(chosen)):
            raise ValueError("PyPI dependency release identity differs")
        matches = [file["digests"].get("sha256") for file in release["urls"]
                   if file["url"] == wheel["url"] and file["packagetype"] == "bdist_wheel"
                   and not file.get("yanked") and file["filename"] == unquote(wheel["url"]).rsplit("/", 1)[1]]
        if matches != [wheel["sha256"]]:
            raise ValueError("SDK dependency wheel differs from the PyPI release hash")
        wheel["sha256"] = matches[0]
    version = stable_sdk_version(next(w["version"] for w in plan["wheels"] if w["name"] == package))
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
    actual = dependency_plan(tree / "install-report.json", version, direct=True, package=package)
    if any(actual[key] != plan[key] for key in ("wheels", "pip_version", "environment")):
        raise ValueError("Installed SDK dependencies differ from the dependency plan")
    write_document(tree / "dependency-plan.json", {
        **evidence, "install_report_sha256": actual["report_sha256"],
    })
    return version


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


def pypi_json(source_url):
    if not source_url.startswith("https://pypi.org/pypi/"):
        raise ValueError("Expected the official PyPI release endpoint")
    opener = urllib.request.build_opener(_SameHostRedirectHandler())
    request = urllib.request.Request(source_url, headers={"Accept": "application/json"})
    with opener.open(request, timeout=10) as response:
        payload = response.read(4 * 1024**2 + 1)
        if response.status != 200 or len(payload) > 4 * 1024**2:
            raise ValueError("SDK release metadata exceeds its bound")
    return json.loads(payload)


def latest_version(source_url=SOURCE_URL):
    return latest_compatible_version(pypi_json(source_url))


def output_tail(output):
    """A bounded, printable tail of a failed step's output for the updater's log.

    The status file keeps its generic wording, so this never reaches the UI.
    """
    output.seek(0, os.SEEK_END)
    output.seek(max(0, output.tell() - MAX_DIAGNOSTIC_BYTES))
    text = output.read().decode("utf-8", "replace")
    text = "".join(char if char.isprintable() or char in "\n\t" else "?" for char in text).strip()
    return ": " + text if text else ""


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
                raise RuntimeError(f"SDK installation or compatibility check failed (exit {process.returncode})"
                                   + output_tail(output))
            output.seek(0)
            return output.read(1024**2)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)


def install(tree, version, package="claude-agent-sdk"):
    environment = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tree / "probe-home"),
                   "PYTHONDONTWRITEBYTECODE": "1", "DISABLE_AUTOUPDATER": "1",
                   "PIP_CONFIG_FILE": os.devnull, "TMPDIR": str(tree / "tmp")}
    Path(environment["HOME"]).mkdir(mode=0o700)
    Path(environment["TMPDIR"]).mkdir(mode=0o700)
    run([base_interpreter(), "-I", "-m", "venv", "--copies", str(tree)], tree, environment, timeout=30)
    python = tree / "bin/python"
    version = install_dependencies(tree, python, environment, version, package)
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
    is_codex = package == "openai-codex"
    with ExitStack() as probe_home:
        if is_codex:
            # The app-server links its bundled helpers under CODEX_HOME/tmp. Keep those
            # short-lived links outside the checked release tree, and always remove them.
            environment["CODEX_HOME"] = probe_home.enter_context(
                tempfile.TemporaryDirectory(dir=tree.parent, prefix="probe-codex-home-"))
        probe_args = ([str(Path(__file__).with_name("codex_sdk_worker.py")), "--probe"] if is_codex else ["-c", probe])
        metadata = json.loads(run([str(python), "-I", *probe_args], tree, environment, timeout=90 if is_codex else 30))
        if metadata["sdk_version"] != version or not VERSION.fullmatch(metadata["cli_version"]):
            raise ValueError("SDK installed version differs from release metadata")
        cli = Path(metadata["cli_path"])
        relative = cli.relative_to(tree).as_posix()
        output = run([str(cli), "--version"], tree, environment, timeout=15).decode().strip()
    if output != version_output(package, metadata["cli_version"]):
        raise ValueError("Bundled CLI version differs from SDK metadata")
    check_storage(tree, sync=True)
    with cli.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    return {"directory": tree.name, "sdk_version": version, "cli_version": metadata["cli_version"],
            "cli_path": relative, "installed_at_ns": time.time_ns(), "cli_bytes": cli.stat().st_size, "cli_sha256": digest}


def version_output(package, version):
    return "codex-cli " + version if package == "openai-codex" else version + " (Claude Code)"


def switch_back(store):
    """Make the retained previous SDK current, with no download. Its bundled CLI must still match its record."""
    from .native_cli_upgrade_worker import account_update_notice, last_check, status
    latest, checked = last_check(store, store.component)
    target = None
    restoring_cli = False
    try:
        with ExitStack() as updater:
            try:
                updater.enter_context(store.lock(update=True, writer=True))
            except BlockingIOError:
                status(store, store.component, "deferred", latest=latest, checked=checked,
                       notice=account_update_notice(store.component, "busy"),
                       detail="An SDK update is active; retry from Runtime updates.")
                return
            record = store.record()
            if store.component == CODEX_COMPONENT and store.cli_rollback(record):
                restoring_cli = True
                (store.root / "active.json").unlink()
                sync_directory(store.root)
                status(store, store.component, "updated", latest=latest, checked=checked,
                       notice=account_update_notice(store.component, "switched"),
                       detail="The retained Codex CLI is selected with the same account folder.")
                return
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
            if output != version_output(store.package, entry["cli_version"]):
                raise ValueError("previous bundled CLI version differs from its record")
            if store.component == CODEX_COMPONENT:
                check_codex_profiles(store.state_root)
            target = entry["directory"]
            store.activate(entry)
            status(store, store.component, "updated", latest=latest, checked=checked,
                   notice=account_update_notice(store.component, "switched", entry["sdk_version"]),
                   detail=f"Switched to SDK {entry['sdk_version']}, bundled runtime {entry['cli_version']}. "
                          "The other release is kept, so this can be undone. Login and model support are separate checks.")
    except Exception as error:
        saved = store.record()
        if (restoring_cli and saved is None) or (target and saved and saved["current"]["directory"] == target):
            name = "The retained Codex CLI" if restoring_cli else f"SDK {entry['sdk_version']}"
            try:
                status(store, store.component, "updated", latest=latest, checked=checked,
                       notice=account_update_notice(store.component, "switched",
                                                    None if restoring_cli else entry["sdk_version"])
                       + " The last step did not finish.",
                       detail=f"{name} is selected. A final switch step failed.")
            except OSError:
                pass
            return
        if isinstance(error, CustomCodexConfiguration):
            status(store, store.component, "failed", latest=latest, checked=checked,
                   notice=error.notice, detail=str(error))
            raise
        status(store, store.component, "failed", latest=latest, checked=checked,
               notice=account_update_notice(store.component, "switch_failed"),
               detail=f"Switch failed ({type(error).__name__}). The current release is unchanged.")
        raise


class CustomCodexConfiguration(ValueError):
    def __init__(self, role):
        super().__init__(f"The {role} profile has a custom config.toml that the Codex SDK cannot ignore.")
        self.notice = (f"Codex's software could not be changed because its {role} profile has a custom config.toml."
                       " Move that file out of the profile's .codex folder.")


def check_codex_profiles(state_root):
    from .gateway_cli_routes import cli_root
    for role in ("worker", "reviewer"):
        profile = cli_root(state_root, {"profile": role})
        if os.path.lexists(profile / "home/.codex/config.toml"):
            raise CustomCodexConfiguration(role)


def update(store):
    from .native_cli_upgrade_worker import RELEASE_CLEANUP_INCOMPLETE, account_update_notice, status
    latest = tree = None
    checked = 0
    try:
        with ExitStack() as updater:
            try:
                updater.enter_context(store.lock(update=True, writer=True))
            except BlockingIOError:
                status(store, store.component, "deferred",
                       notice=account_update_notice(store.component, "busy"),
                       detail="An SDK update is active; retry from Runtime updates.")
                return
            pending = store.directory() / "pending.json"
            if pending.exists():
                name = loads_bounded_json(read_bounded_bytes(pending, max_bytes=256), max_bytes=256)["directory"]
                if not isinstance(name, str) or not RELEASE.fullmatch(name):
                    raise ValueError("Invalid pending SDK release")
                store.discard_unpublished(store.root / name)
                pending.unlink()
            store.prune()
            status(store, store.component, "checking", detail=f"Checking PyPI for {store.package}.")
            latest = latest_version(store.source_url) if store.component == CODEX_COMPONENT else latest_version()
            checked = time.time_ns()
            current = store.record()
            if current and _version_key(current["current"]["sdk_version"]) >= _version_key(latest):
                # Nothing else clears a release left behind by an update made during a live call.
                cleaned = store.prune()
                status(store, store.component, "current", latest=latest, checked=checked,
                       notice=account_update_notice(store.component, "current" if cleaned else "current_cleanup_pending",
                                                    current["current"]["sdk_version"]),
                       detail="Current SDK and its bundled CLI retained; no login or model call performed."
                              + ("" if cleaned else RELEASE_CLEANUP_INCOMPLETE))
                return
            if store.component == CODEX_COMPONENT:
                check_codex_profiles(store.state_root)
            tree = store.directory() / ("release-" + uuid.uuid4().hex)
            write_document(pending, {"directory": tree.name})
            tree.mkdir(mode=0o700)
            try:
                status(store, store.component, "downloading", latest=latest, checked=checked,
                       detail="Installing the SDK and its bundled CLI in AR portable storage.")
                entry = install(tree, latest, store.package) if store.component == CODEX_COMPONENT else install(tree, latest)
                # A running call keeps its own release folder and new calls get
                # this one, so publishing never waits for a call.
                status(store, store.component, "activating", latest=latest, checked=checked,
                       detail="Publishing the checked SDK runtime.")
                latest = entry["sdk_version"]
                if current and _version_key(current["current"]["sdk_version"]) >= _version_key(latest):
                    status(store, store.component, "current", latest=latest, checked=checked,
                           notice=account_update_notice(store.component, "current", current["current"]["sdk_version"]),
                           detail="The installed SDK already satisfies the newest compatible resolution.")
                    return
                if store.component == CODEX_COMPONENT:
                    check_codex_profiles(store.state_root)
                store.activate(entry)
                cleaned = store.prune()
                status(store, store.component, "updated", latest=latest, checked=checked,
                       notice=account_update_notice(store.component, "installed" if cleaned else "installed_cleanup_pending", latest),
                       detail=f"SDK {latest} was installed and selected with bundled runtime {entry['cli_version']}. Login and model support are separate checks."
                              + ("" if cleaned else RELEASE_CLEANUP_INCOMPLETE))
            finally:
                # Only this attempt's unpublished tree can be removed without
                # the execution lock, so busy/failed attempts do not accumulate.
                plan_path = tree / "dependency-plan.json"
                if plan_path.is_file():
                    latest = stable_sdk_version(json.loads(read_bounded_bytes(plan_path, max_bytes=MAX_REPORT_BYTES))["sdk_version"])
                store.discard_unpublished(tree)
                pending.unlink(missing_ok=True)
    except CustomCodexConfiguration as error:
        status(store, store.component, "failed", latest=latest, checked=checked,
               notice=error.notice,
               detail=f"Codex SDK {latest}: {error} The current release was kept.")
        raise
    except Exception:
        selected = store.record()
        if tree and selected and selected["current"]["directory"] == tree.name:
            try:
                status(store, store.component, "updated", latest=latest, checked=checked,
                       notice=account_update_notice(store.component, "installed", latest) + " The last update step did not finish.",
                       detail=f"SDK {latest} was installed and selected. A final update step failed.")
            except OSError:
                pass  # The parent also reads active.json after the process exits.
            return
        status(store, store.component, "failed", latest=latest, checked=checked,
               notice=account_update_notice(store.component, "update_failed" if latest else "check_failed"),
               detail=(f"{store.package} {latest} failed its installation checks. The current release was kept." if latest
                       else f"Could not check PyPI for {store.package}."))
        raise
