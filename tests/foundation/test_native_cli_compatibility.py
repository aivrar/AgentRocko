"""No-auth help qualification with synthetic processes and real managed files.

Windows update-composition tests stub POSIX leases, the Linux archive extractor's
read-handle fsync, and version launch; they do not qualify Linux durability,
executable execution, containment or live CLIs.
"""
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from agent_rocko import native_cli_compatibility as compatibility
from agent_rocko import native_cli_upgrade_worker as worker
from agent_rocko.native_cli_runtime import NativeCliRuntimeStore, write_document
from agent_rocko.qualified_native_component import QualifiedNativeComponentError
from .test_native_cli_automatic_updates import release


# Independent fixtures include every current optional adapter branch.
CODEX_OPTIONS = "--json --ephemeral --ignore-user-config --config --sandbox --color --skip-git-repo-check --cd --model --output-schema".split()
GROK_OPTIONS = "--cwd --prompt-file --output-format --sandbox --permission-mode --no-subagents --disable-web-search --disallowed-tools --verbatim --model --reasoning-effort --max-turns --json-schema --session-id".split()
OPTIONS = {"cli.codex": CODEX_OPTIONS, "cli.grok": GROK_OPTIONS}


def help_text(component, *, without=None):
    return ("Usage: fixture\nOptions:\n" + "\n".join(
        "    " + option + " <VALUE>" for option in OPTIONS[component] if option != without
    ) + "\n").encode()


def _allow_mock_bwrap(monkeypatch):
    """Report /usr/bin/bwrap as executable; only for tests whose mocked Popen stands in for it."""
    sandbox = str(Path("/usr/bin/bwrap"))
    real_is_file = Path.is_file
    real_access = compatibility.os.access
    monkeypatch.setattr(Path, "is_file", lambda self: True if str(self) == sandbox else real_is_file(self))
    monkeypatch.setattr(compatibility.os, "access",
                        lambda path, mode, *args, **kwargs: True if str(path) == sandbox else real_access(path, mode, *args, **kwargs))


@pytest.mark.parametrize("component,option", [(component, option) for component, options in OPTIONS.items() for option in options])
def test_each_adapter_option_must_have_its_own_declaration(component, option):
    text = help_text(component, without=option)
    text += (f"    {option}-extra <VALUE>\n        Previously mentioned {option} in prose.\n"
             f"        {option} is no longer supported.\n        {option}  is no longer supported.\n").encode()
    with pytest.raises(ValueError, match="lacks required adapter options"):
        compatibility.help_evidence(component, text)


@pytest.mark.parametrize("component", OPTIONS)
def test_valid_help_evidence_is_bound_to_the_exact_contract_and_help(component):
    payload = help_text(component).replace(b"    --model ", b"  -m, --model ")
    evidence = compatibility.help_evidence(component, payload)
    assert compatibility.qualified([evidence], component) == (component == "cli.codex")
    assert hashlib.sha256(payload).hexdigest() in evidence
    assert not compatibility.qualified([evidence + " trailing text"], component)
    other = "cli.grok" if component == "cli.codex" else "cli.codex"
    assert not compatibility.qualified([evidence], other)


@pytest.mark.parametrize("section", ["Examples:", "Arguments:", ""])
def test_flag_headers_outside_options_are_not_qualification(section):
    text = help_text("cli.codex").replace(b"Options:", section.encode())
    with pytest.raises(ValueError, match="lacks required adapter options"):
        compatibility.help_evidence("cli.codex", text)


@pytest.mark.parametrize("payload", [b"", b"\xff", b"\x00", b"x" * (compatibility.MAX_HELP_BYTES + 1)],
                         ids=["empty", "invalid_utf8", "null", "oversized"])
def test_help_rejects_empty_malformed_or_oversized_output(payload):
    with pytest.raises(ValueError):
        compatibility.help_evidence("cli.grok", payload)


def test_saved_grok_help_advertises_the_current_adapter_options():
    path = Path(__file__).resolve().parents[2] / "artifacts/maintenance/four-donor-b03-cli-20260927/grok-help.txt"
    if not path.is_file():
        pytest.skip("git-ignored historical grok-help.txt capture is absent in a clean checkout")
    # Historical PowerShell capture is UTF-16; Linux stdout is checked as UTF-8.
    evidence = compatibility.help_evidence("cli.grok", path.read_text(encoding="utf-16").encode())
    assert not compatibility.qualified([evidence], "cli.grok")  # Help alone cannot qualify Grok.


@pytest.mark.parametrize("component", OPTIONS)
def test_contract_covers_real_adapter_commands_including_optional_modes(tmp_path, monkeypatch, component):
    from agent_rocko import native_cli_provider as native
    from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelToolDefinition, ModelProviderError
    from agent_rocko.native_cli_provider import CodexCliModelAdapter, GrokCliModelAdapter
    request = ModelRequest("help-contract", (ModelMessage("user", "Inspect."),),
                           tools=(ModelToolDefinition("inspect", "Read.", {"type": "object", "properties": {},
                                                                         "required": [], "additionalProperties": False}),),
                           require_json_object=True)
    cls = CodexCliModelAdapter if component == "cli.codex" else GrokCliModelAdapter
    optional = {"service_tier": "fast"} if component == "cli.codex" else {"max_turns": 3}
    adapter = cls(model="explicit-model", reasoning_effort="high", executable=sys.executable,
                  workspace_root=tmp_path, scratch_root=tmp_path, **optional)
    commands = []
    def run(command, **kwargs):
        commands.append(command)
        raise ModelProviderError('compatibility_probe', 'actual command observed')
    monkeypatch.setattr(native, '_run_bounded_process', run)
    with pytest.raises(ModelProviderError, match='actual command observed'):
        adapter.execute(request)
    command = commands[0]
    # Grok takes --no-memory but doesn't list it in help, so the help check can't require it.
    # probe_grok_arguments runs this exact command offline, so a release that drops it fails there.
    unlisted = {"--no-memory"} if component == "cli.grok" else set()
    assert {word for word in command if word.startswith("--")} == compatibility.REQUIRED_OPTIONS[component] | unlisted
    assert compatibility.HELP_ARGUMENTS[component] == (("exec", "--help") if component == "cli.codex" else ("--help",))


class Process:
    def __init__(self, returncode=0):
        self.returncode = returncode
        self.killed = False
        self.waited = False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout):
        assert timeout == 5
        self.waited = True
        return self.returncode


@pytest.mark.parametrize("failure", [None, "terminated", "stderr", "running_oversize", "finished_oversize", "timeout"])
def test_help_probe_is_isolated_bounded_and_reaps_its_process(tmp_path, monkeypatch, failure):
    process = Process(None if failure in {"running_oversize", "timeout"} else -15 if failure == "terminated" else 0)
    observed = []
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-be-inherited")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "must-not-be-read"))

    def popen(argv, **kwargs):
        assert argv == ["candidate", "exec", "--help"]
        assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["shell"] is False
        home = kwargs["cwd"]
        assert home.parent == tmp_path
        assert set(kwargs["env"]) == {"PATH", "HOME", "CODEX_HOME", "GROK_HOME", "NO_COLOR",
                                     "GROK_NO_AUTO_UPDATE", "GROK_DISABLE_AUTOUPDATER", "AGY_CLI_DISABLE_AUTO_UPDATE"}
        assert kwargs["env"]["AGY_CLI_DISABLE_AUTO_UPDATE"] == "1"
        assert kwargs["env"]["GROK_NO_AUTO_UPDATE"] == kwargs["env"]["GROK_DISABLE_AUTOUPDATER"] == "1"
        assert kwargs["env"]["HOME"] == str(home)
        for name in (".codex", ".grok", ".gemini"):
            assert (home / name).is_dir() and not list((home / name).iterdir())
        payload = b"x" * (compatibility.MAX_HELP_BYTES + 1) if failure and "oversize" in failure else help_text("cli.codex")
        kwargs["stdout"].write(payload)
        kwargs["stdout"].flush()
        if failure == "stderr":
            kwargs["stderr"].write(b"warning")
            kwargs["stderr"].flush()
        observed.append(home)
        return process

    monkeypatch.setattr(compatibility.subprocess, "Popen", popen)
    if failure == "timeout":
        moments = iter((0, compatibility.HELP_TIMEOUT_SECONDS + 1))
        monkeypatch.setattr(compatibility.time, "monotonic", lambda: next(moments))
    if failure:
        with pytest.raises((ValueError, RuntimeError)):
            compatibility.probe_help(Path("candidate"), "cli.codex", tmp_path)
    else:
        assert compatibility.qualified([compatibility.probe_help(Path("candidate"), "cli.codex", tmp_path)], "cli.codex")
    assert process.waited
    assert process.killed == (failure in {"running_oversize", "timeout"})
    assert len(observed) == 1 and not observed[0].exists()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", [None, "old_conflict", "unexpected_success", "bad_json", "auth_only_stderr",
                                     "running_oversize", "finished_oversize", "timeout"])
def test_grok_argument_probe_has_no_auth_or_network_and_reaps(tmp_path, monkeypatch, failure):
    process = Process(None if failure in {"running_oversize", "timeout"} else
                      2 if failure == "old_conflict" else 0 if failure == "unexpected_success" else 1)
    observed = []
    candidate = tmp_path / "candidate"
    candidate.write_bytes(b"synthetic candidate")
    monkeypatch.setenv("XAI_API_KEY", "must-not-be-inherited")
    monkeypatch.setenv("GROK_HOME", str(tmp_path / "must-not-be-read"))

    def popen(argv, **kwargs):
        assert argv[:5] == ["/usr/bin/bwrap", "--unshare-user", "--unshare-pid", "--unshare-net", "--die-with-parent"]
        command = argv[argv.index("--") + 1:]
        assert command[0] == str(candidate.resolve())
        assert "--no-plan" not in command
        for option, value in (("--sandbox", "read-only"), ("--permission-mode", "plan"),
                              ("--reasoning-effort", "high"), ("--max-turns", "3")):
            assert command[command.index(option) + 1] == value
        assert "--json-schema" in command and "--no-subagents" in command and "--disable-web-search" in command
        assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["shell"] is False
        home = kwargs["cwd"].parent
        assert home.parent == tmp_path.resolve()
        assert kwargs["env"] == {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home),
            "GROK_HOME": str(home/".grok"), "NO_COLOR": "1", "GROK_NO_AUTO_UPDATE": "1",
            "GROK_DISABLE_AUTOUPDATER": "1"}
        assert not list((home/".grok").iterdir())
        assert Path(command[command.index("--prompt-file") + 1]).is_relative_to(home)
        stdout = b'{"type":"error","message":"Not signed in."}'
        stderr = b"Error: Not signed in.\n"
        if failure == "old_conflict":
            stdout, stderr = b"", b"--permission-mode plan cannot be combined with --no-plan\n"
        elif failure == "bad_json":
            stdout = b"not JSON"
        elif failure == "auth_only_stderr":
            stdout = b'{"type":"result","message":"OK"}'
        elif failure in {"running_oversize", "finished_oversize"}:
            stdout = b"x" * (compatibility.MAX_HELP_BYTES + 1)
        kwargs["stdout"].write(stdout)
        kwargs["stdout"].flush()
        kwargs["stderr"].write(stderr)
        kwargs["stderr"].flush()
        observed.append(home)
        return process

    _allow_mock_bwrap(monkeypatch)
    monkeypatch.setattr(compatibility.subprocess, "Popen", popen)
    if failure == "timeout":
        moments = iter((0, compatibility.HELP_TIMEOUT_SECONDS + 1))
        monkeypatch.setattr(compatibility.time, "monotonic", lambda: next(moments))
    help_receipt = compatibility.help_evidence("cli.grok", help_text("cli.grok"))
    if failure:
        with pytest.raises((ValueError, RuntimeError)):
            compatibility.probe_grok_arguments(candidate, tmp_path)
    else:
        evidence = compatibility.probe_grok_arguments(candidate, tmp_path)
        assert compatibility.qualified([help_receipt + evidence], "cli.grok")
        assert not compatibility.qualified([help_receipt, evidence], "cli.grok")
        assert not compatibility.qualified([help_receipt + evidence + "extra"], "cli.grok")
    assert process.waited
    assert process.killed == (failure in {"running_oversize", "timeout"})
    assert len(observed) == 1 and not observed[0].exists()
    assert list(tmp_path.iterdir()) == [candidate]


@pytest.mark.parametrize("changed", [False, True])
def test_argument_incompatible_upgrade_keeps_working_release(tmp_path, monkeypatch, changed):
    store, control = updater_fixture(tmp_path, monkeypatch, "cli.grok")
    original = store.record("cli.grok")
    calls = release(monkeypatch, "cli.grok", "1.2.4")
    control["argument_failure"] = True
    with pytest.raises(ValueError, match="offline missing-login boundary"):
        worker.update(store, "cli.grok")
    assert store.record("cli.grok") == original
    status = json.loads((store.directory("cli.grok")/"status.json").read_text())
    assert status["phase"] == "failed" and "1.2.4" in status["detail"]
    assert calls.count("download") == 1
    rejected = json.loads((store.directory("cli.grok") / "rejected.json").read_text())
    assert rejected["sha256"] == hashlib.sha256((store.directory("cli.grok")/"staging/download").read_bytes()).hexdigest()
    if changed:
        download = worker.download
        def replacement(url, destination, size, digest):
            download(url, destination, size, digest)
            data = bytearray(destination.read_bytes())
            data[4] ^= 1  # A different valid gzip timestamp.
            destination.write_bytes(data)
            return len(data), hashlib.sha256(data).hexdigest()
        monkeypatch.setattr(worker, "download", replacement)
    control["argument_failure"] = False
    worker.update(store, "cli.grok")
    assert store.record("cli.grok")["previous"] == original["current"]
    assert calls.count("download") == 2
    assert json.loads((store.directory("cli.grok") / "rejected.json").read_text()) == rejected
    assert ("file changed." if changed else "file is unchanged.") in json.loads((store.directory("cli.grok")/"status.json").read_text())["detail"]


def test_grok_contract_tracks_actual_adapter_argv_without_scratch_writes(tmp_path, monkeypatch):
    from agent_rocko.native_cli_provider import GrokCliModelAdapter
    original = GrokCliModelAdapter._command
    baseline = compatibility.contract_sha256("cli.grok")
    monkeypatch.chdir(tmp_path)
    assert compatibility.contract_sha256("cli.grok") == baseline
    def changed(self, request, prompt):
        return [*original(self, request, prompt), "--future-option", "value"]
    monkeypatch.setattr(GrokCliModelAdapter, "_command", changed)
    assert compatibility.contract_sha256("cli.grok") != baseline
    assert not list(tmp_path.iterdir())


def test_grok_argument_probe_names_missing_containment(tmp_path, monkeypatch):
    original = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda path: False if str(path) == "/usr/bin/bwrap" else original(path))
    with pytest.raises(RuntimeError, match="offline argument sandbox unavailable"):
        compatibility.probe_grok_arguments(Path(sys.executable), tmp_path)
    assert not list(tmp_path.iterdir())


def test_active_requalification_does_not_depend_on_upstream(tmp_path, monkeypatch):
    component = "cli.grok"
    store, control = updater_fixture(tmp_path, monkeypatch, component)
    record = store.record(component)
    record["current"]["lock"]["qualification"]["evidence"] = [row for row in record["current"]["lock"]["qualification"]["evidence"]
        if not row.startswith(compatibility.EVIDENCE_PREFIX)]
    write_document(store.directory(component)/"active.json", record)
    def offline(*args, **kwargs):
        raise ValueError("upstream offline")
    monkeypatch.setattr(worker.BoundedNativeCliUpdateFetcher, "fetch", offline)
    monkeypatch.setattr(store, "activate", lambda *args: pytest.fail("cached release must not reactivate"))
    with pytest.raises(ValueError, match="upstream offline"):
        worker.update(store, component)
    refreshed = store.record(component)
    assert compatibility.qualified(refreshed["current"]["lock"]["qualification"]["evidence"], component)
    assert refreshed["current"]["directory"] == record["current"]["directory"]
    assert refreshed["previous"] == record["previous"]
    assert control["calls"] == 2
    assert not (store.directory(component)/"staging").exists()


def test_active_requalification_survives_rejected_newer_candidate(tmp_path, monkeypatch):
    component = "cli.grok"
    store, control = updater_fixture(tmp_path, monkeypatch, component)
    record = store.record(component)
    record["current"]["lock"]["qualification"]["evidence"] = [row for row in record["current"]["lock"]["qualification"]["evidence"]
        if not row.startswith(compatibility.EVIDENCE_PREFIX)]
    write_document(store.directory(component)/"active.json", record)
    calls = release(monkeypatch, component, "1.2.4")
    original = worker.probe_help
    def reject_new_candidate(executable, component, work):
        if "tree" in executable.parts:
            raise ValueError("new candidate incompatible")
        return original(executable, component, work)
    monkeypatch.setattr(worker, "probe_help", reject_new_candidate)
    with pytest.raises(ValueError, match="new candidate incompatible"):
        worker.update(store, component)
    refreshed = store.record(component)
    assert compatibility.qualified(refreshed["current"]["lock"]["qualification"]["evidence"], component)
    assert refreshed["current"]["directory"] == record["current"]["directory"]
    assert refreshed["previous"] == record["previous"]
    assert control["calls"] == 2 and calls.count("download") == 1


def updater_fixture(tmp_path, monkeypatch, component):
    store = NativeCliRuntimeStore(tmp_path)
    if os.name == "nt":
        monkeypatch.setattr(store, "lock", lambda *args, **kwargs: nullcontext())
        extract = worker.extract

        def windows_extract(*args):
            with monkeypatch.context() as patch:
                patch.setattr(worker.os, "fsync", lambda descriptor: None)
                return extract(*args)

        monkeypatch.setattr(worker, "extract", windows_extract)
    monkeypatch.setattr(worker, "probe_version", lambda executable, component, version, work:
                        ("codex-cli " if component == "cli.codex" else "grok ") + version + "\n")
    control = {"payload": help_text(component), "returncode": 0, "calls": 0}

    def popen(argv, **kwargs):
        if argv[0] == "/usr/bin/bwrap":
            assert component == "cli.grok" and "--unshare-net" in argv
            assert "--no-plan" not in argv
            if control.get("argument_failure"):
                kwargs["stderr"].write(b"--permission-mode plan cannot be combined with --no-plan\n")
                return Process(2)
            kwargs["stdout"].write(b'{"type":"error","message":"Not signed in."}')
            kwargs["stderr"].write(b"Error: Not signed in.\n")
            return Process(1)
        assert tuple(argv[1:]) == compatibility.HELP_ARGUMENTS[component]
        control["calls"] += 1
        if control.get("on_probe"):
            control["on_probe"]()
        kwargs["stdout"].write(control["payload"])
        kwargs["stdout"].flush()
        return Process(control["returncode"])

    if component == "cli.grok":
        _allow_mock_bwrap(monkeypatch)
    monkeypatch.setattr(compatibility.subprocess, "Popen", popen)
    release(monkeypatch, component, "1.2.3")
    worker.update(store, component)
    return store, control


@pytest.mark.parametrize("component", OPTIONS)
@pytest.mark.parametrize("failure", ["missing_option", "terminated"])
def test_rejected_or_terminated_candidate_keeps_working_release(tmp_path, monkeypatch, component, failure):
    store, control = updater_fixture(tmp_path, monkeypatch, component)
    original = store.record(component)
    calls = release(monkeypatch, component, "1.2.4")
    if failure == "missing_option":
        control["payload"] = help_text(component, without="--model")
    else:
        control["returncode"] = -15
    with pytest.raises(ValueError):
        worker.update(store, component)
    assert store.record(component) == original
    assert json.loads((store.directory(component) / "status.json").read_text())["phase"] == "failed"
    source = worker._SOURCES[component][0]
    assert control["calls"] == 2
    assert calls == [source, "download"]
    if component == "cli.grok":
        directory = store.directory(component)
        rejected_path = directory / "rejected.json"
        rejected = {"version": "1.2.4", "sha256": hashlib.sha256((directory / "staging/download").read_bytes()).hexdigest()}
        assert json.loads(rejected_path.read_text()) == rejected

    calls.clear()
    control.update(payload=help_text(component), returncode=0)
    worker.update(store, component)
    final = store.record(component)
    assert final["current"]["lock"]["target"]["version"] == "1.2.4"
    assert final["previous"] == original["current"]
    if component == "cli.grok":
        assert calls == [source, "download"]
        assert json.loads(rejected_path.read_text()) == rejected
    else:
        assert calls == [source]  # The legacy Codex archive has an upstream digest and can be reused.


@pytest.mark.parametrize("component", OPTIONS)
@pytest.mark.parametrize("receipt", ["legacy", "old_contract"])
def test_same_version_requalifies_once_without_downloading_or_reactivating(tmp_path, monkeypatch, component, receipt):
    store, control = updater_fixture(tmp_path, monkeypatch, component)
    record = store.record(component)
    evidence = record["current"]["lock"]["qualification"]["evidence"]
    evidence[:] = [row for row in evidence if not row.startswith(compatibility.EVIDENCE_PREFIX)]
    if receipt == "old_contract":
        evidence.append(compatibility.EVIDENCE_PREFIX + "0" * 64 + "; help-sha256=" + "0" * 64 + "; advertised options only")
    write_document(store.directory(component) / "active.json", record)
    original_directory = record["current"]["directory"]
    original_payloads = record["current"]["lock"]["payloads"]
    calls = release(monkeypatch, component, "1.2.3")
    monkeypatch.setattr(store, "activate", lambda *args: pytest.fail("same-version release must not reactivate"))
    worker.update(store, component)
    refreshed = store.record(component)
    assert refreshed["current"]["directory"] == original_directory
    assert refreshed["current"]["lock"]["payloads"] == original_payloads
    assert refreshed["previous"] == record["previous"]
    assert compatibility.qualified(refreshed["current"]["lock"]["qualification"]["evidence"], component)
    assert control["calls"] == 2 and "download" not in calls
    worker.update(store, component)
    assert control["calls"] == 2 and store.record(component) == refreshed
    assert not (store.directory(component) / "staging").exists()


@pytest.mark.parametrize("failure", ["missing_option", "terminated", "changed_bytes", "probe_changed_bytes", "publication"])
def test_same_version_refusal_keeps_identity_and_does_not_download(tmp_path, monkeypatch, failure):
    component = "cli.grok"
    store, control = updater_fixture(tmp_path, monkeypatch, component)
    record = store.record(component)
    evidence = record["current"]["lock"]["qualification"]["evidence"]
    evidence[:] = [row for row in evidence if not row.startswith(compatibility.EVIDENCE_PREFIX)]
    write_document(store.directory(component) / "active.json", record)
    calls = release(monkeypatch, component, "1.2.3")
    if failure == "missing_option":
        control["payload"] = help_text(component, without="--json-schema")
    elif failure == "terminated":
        control["returncode"] = -15
    elif failure in {"changed_bytes", "probe_changed_bytes"}:
        executable = store.directory(component) / record["current"]["directory"] / "bin/grok"
        content = executable.read_bytes()
        if failure == "changed_bytes":
            executable.write_bytes(content.replace(b"Usage", b"usage", 1))
        else:
            control["on_probe"] = lambda: executable.write_bytes(content.replace(b"Usage", b"usage", 1))
    elif failure == "publication":
        original_write = worker.write_document

        def fail_publication(path, document):
            if path.name == "active.json":
                raise OSError("publication failed")
            return original_write(path, document)

        monkeypatch.setattr(worker, "write_document", fail_publication)
    with pytest.raises((ValueError, QualifiedNativeComponentError, OSError)):
        worker.update(store, component)
    assert store.record(component) == record
    assert control["calls"] == (1 if failure == "changed_bytes" else 2)
    assert "download" not in calls
    assert json.loads((store.directory(component) / "status.json").read_text())["phase"] == "failed"
    assert not (store.directory(component) / "staging").exists()


def test_live_call_does_not_stop_requalification(tmp_path, monkeypatch):
    component = "cli.grok"
    store, control = updater_fixture(tmp_path, monkeypatch, component)
    record = store.record(component)
    evidence = record["current"]["lock"]["qualification"]["evidence"]
    evidence[:] = [row for row in evidence if not row.startswith(compatibility.EVIDENCE_PREFIX)]
    write_document(store.directory(component) / "active.json", record)
    calls = release(monkeypatch, component, "1.2.3")
    with store.execution(component, "/missing/fallback") as running:
        worker.update(store, component)
        assert Path(running).is_file()
    assert compatibility.qualified(store.record(component)["current"]["lock"]["qualification"]["evidence"], component)
    assert "download" not in calls
    assert json.loads((store.directory(component) / "status.json").read_text())["phase"] == "current"


def test_explicit_grok_retry_clears_unpublished_trees_before_metadata(tmp_path, monkeypatch):
    component = "cli.grok"
    store, _ = updater_fixture(tmp_path, monkeypatch, component)
    directory = store.directory(component)
    original = store.record(component)
    for i in range(18):
        (directory / ("release-" + f"{i:064x}")).mkdir()
    partial = directory / "staging/tree"
    partial.mkdir(parents=True)
    def unavailable(*args, **kwargs):
        assert not partial.exists()
        assert [p.name for p in directory.glob("release-*")] == [original["current"]["directory"]]
        raise RuntimeError("offline fixture")
    monkeypatch.setattr(worker.BoundedNativeCliUpdateFetcher, "fetch", unavailable)
    with pytest.raises(RuntimeError, match="offline fixture"):
        worker.update(store, component)
    assert store.record(component) == original
