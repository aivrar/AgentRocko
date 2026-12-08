"""Switching a CLI back to its previous release. Linux runtime locks, so these run in the distro."""
import hashlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import native_cli_upgrade_worker as worker
from agent_rocko.claude_sdk_runtime import COMPONENT as CLAUDE, ClaudeSdkRuntimeStore
from agent_rocko.native_cli_runtime import NativeCliRuntimeStore, read_bounded_json
from agent_rocko.native_cli_startup import NativeCliStartupUpdates
from agent_rocko.qualified_native_component import QualifiedNativeComponentError
from tests.foundation.test_native_cli_automatic_updates import release

linux = pytest.mark.skipif(os.name != "posix", reason="Linux runtime locks and process lifetime")


def two_releases(monkeypatch, tmp_path, component):
    store = NativeCliRuntimeStore(tmp_path)
    for version in ("1.2.3", "1.2.4"):
        release(monkeypatch, component, version)
        worker.update(store, component)
    return store


def version(entry):
    return entry["lock"]["target"]["version"]


@linux
@pytest.mark.parametrize("component", ["cli.codex", "cli.grok"])
def test_switch_back_restores_the_old_release_and_can_be_undone(monkeypatch, tmp_path, component):
    store = two_releases(monkeypatch, tmp_path, component)
    calls = []
    monkeypatch.setattr(worker.BoundedNativeCliUpdateFetcher, "fetch", lambda *a, **k: calls.append("fetch"))
    monkeypatch.setattr(worker, "download", lambda *a: calls.append("download"))
    worker.switch_back(store, component)
    record = store.record(component)
    assert (version(record["current"]), version(record["previous"])) == ("1.2.3", "1.2.4")
    with store.execution(component, "/missing") as path:
        assert record["current"]["directory"] in path
    worker.switch_back(store, component)
    record = store.record(component)
    assert (version(record["current"]), version(record["previous"])) == ("1.2.4", "1.2.3")
    assert calls == [], "Switching back never touches the network"
    assert not (store.directory(component) / "staging").exists()
    assert len(list(store.directory(component).glob("release-*"))) == 2


@linux
def test_switch_back_shows_a_newer_release_still_exists(monkeypatch, tmp_path):
    store = two_releases(monkeypatch, tmp_path, "cli.grok")
    worker.switch_back(store, "cli.grok")
    state = read_bounded_json(store.directory("cli.grok") / "status.json")
    assert state["phase"] == "updated" and state["latest_version"] == "1.2.4"
    assert state["notice"] == "Grok is back on its previous software (version 1.2.3)."


@linux
def test_with_no_previous_release_it_refuses_and_changes_nothing(monkeypatch, tmp_path):
    store = NativeCliRuntimeStore(tmp_path)
    release(monkeypatch, "cli.grok", "1.2.3")
    worker.update(store, "cli.grok")
    before = store.record("cli.grok")
    with pytest.raises(ValueError, match="no previous release"):
        worker.switch_back(store, "cli.grok")
    assert store.record("cli.grok") == before
    assert read_bounded_json(store.directory("cli.grok") / "status.json")["phase"] == "failed"


@linux
def test_a_release_the_adapter_cannot_drive_is_refused_and_the_working_one_stays(monkeypatch, tmp_path):
    store = two_releases(monkeypatch, tmp_path, "cli.grok")
    before = store.record("cli.grok")
    monkeypatch.setattr(worker, "probe_help", lambda *a: (_ for _ in ()).throw(ValueError("CLI help lacks required adapter options")))
    with pytest.raises(ValueError, match="adapter options"):
        worker.switch_back(store, "cli.grok")
    assert store.record("cli.grok") == before
    state = read_bounded_json(store.directory("cli.grok") / "status.json")
    assert state["phase"] == "failed" and state["notice"] == "Could not switch Grok back to its previous software."


@linux
def test_a_changed_previous_release_is_refused(monkeypatch, tmp_path):
    store = two_releases(monkeypatch, tmp_path, "cli.grok")
    before = store.record("cli.grok")
    executable = store.directory("cli.grok") / before["previous"]["directory"] / "bin/grok"
    executable.chmod(0o755)
    executable.write_bytes(executable.read_bytes() + b"# changed\n")
    with pytest.raises(QualifiedNativeComponentError):
        worker.switch_back(store, "cli.grok")
    assert store.record("cli.grok") == before


@linux
def test_a_live_call_does_not_stop_it_and_keeps_its_own_release(monkeypatch, tmp_path):
    store = two_releases(monkeypatch, tmp_path, "cli.grok")
    with store.execution("cli.grok", "/missing") as running:
        worker.switch_back(store, "cli.grok")
        assert version(store.record("cli.grok")["current"]) == "1.2.3"
        assert Path(running).is_file(), "The call keeps the folder it started from"


@linux
def test_another_update_of_the_same_cli_defers_it(monkeypatch, tmp_path):
    store = two_releases(monkeypatch, tmp_path, "cli.grok")
    before = store.record("cli.grok")
    with store.lock("cli.grok", writer=True, update=True):
        worker.switch_back(store, "cli.grok")
    assert store.record("cli.grok") == before
    assert read_bounded_json(store.directory("cli.grok") / "status.json")["phase"] == "deferred"


@linux
def test_a_later_update_can_go_forward_again(monkeypatch, tmp_path):
    store = two_releases(monkeypatch, tmp_path, "cli.grok")
    worker.switch_back(store, "cli.grok")
    calls = release(monkeypatch, "cli.grok", "1.2.4")
    worker.update(store, "cli.grok")
    assert version(store.record("cli.grok")["current"]) == "1.2.4"
    assert len(list(store.directory("cli.grok").glob("release-*"))) == 2
    assert calls.count("download") == 1


def sdk_entry(tree, version_text):
    python = tree / "bin/python"
    cli = tree / "lib/python3.14/site-packages/claude_agent_sdk/_bundled/claude"
    for path in (python, cli):
        path.parent.mkdir(parents=True, exist_ok=True)
    python.write_bytes(b"fixture")
    cli.write_text(f"#!/bin/sh\necho '{version_text} (Claude Code)'\n", encoding="utf-8")
    cli.chmod(0o755)
    return {"directory": tree.name, "sdk_version": version_text, "cli_version": version_text,
            "cli_path": cli.relative_to(tree).as_posix(), "cli_bytes": cli.stat().st_size,
            "cli_sha256": hashlib.sha256(cli.read_bytes()).hexdigest()}


def sdk_store(tmp_path):
    store = ClaudeSdkRuntimeStore(tmp_path)
    for name, version_text in (("release-" + "a" * 32, "1.0.1"), ("release-" + "b" * 32, "1.0.2")):
        store.activate(sdk_entry(store.directory() / name, version_text))
    return store


@linux
def test_the_claude_sdk_switches_back_and_can_be_undone(tmp_path):
    from agent_rocko.claude_sdk_upgrade_worker import switch_back
    store = sdk_store(tmp_path)
    switch_back(store)
    record = store.record()
    assert (record["current"]["sdk_version"], record["previous"]["sdk_version"]) == ("1.0.1", "1.0.2")
    switch_back(store)
    record = store.record()
    assert (record["current"]["sdk_version"], record["previous"]["sdk_version"]) == ("1.0.2", "1.0.1")
    assert not list(store.directory().glob("tmp*")), "No probe home is left behind"


@linux
def test_a_changed_previous_sdk_is_refused(tmp_path):
    from agent_rocko.claude_sdk_upgrade_worker import switch_back
    store = sdk_store(tmp_path)
    before = store.record()
    previous = before["previous"]
    cli = store.directory() / previous["directory"] / previous["cli_path"]
    cli.write_text(cli.read_text(encoding="utf-8").replace("1.0.1", "9.9.9"), encoding="utf-8")
    with pytest.raises(ValueError, match="differ"):
        switch_back(store)
    assert store.record() == before


def fake_authority(tmp_path):
    return NativeCliStartupUpdates(SimpleNamespace(state_root=tmp_path))


@linux
def test_releases_lists_installed_and_previous_versions(monkeypatch, tmp_path):
    two_releases(monkeypatch, tmp_path, "cli.grok")
    sdk_store(tmp_path)
    rows = {row["component_id"]: row for row in fake_authority(tmp_path).releases()}
    assert rows["cli.grok"] == {"component_id": "cli.grok", "installed_version": "1.2.4", "previous_version": "1.2.3"}
    assert rows["cli.codex"] == {"component_id": "cli.codex", "installed_version": None, "previous_version": None}
    assert rows[CLAUDE]["previous_version"] == "1.0.1"


def test_the_worker_flag_reaches_the_owned_process(monkeypatch, tmp_path):
    from agent_rocko import native_cli_startup as startup
    from agent_rocko.resource_contracts import ResourceVector
    import threading
    calls = []

    class Runner:
        def __init__(self, broker, root, **kwargs):
            pass

        def run(self, request, argv, **kwargs):
            calls.append(argv)
            return SimpleNamespace(status="completed", log_path="log")

    monkeypatch.setattr(startup, "ResourceGovernedNativeProcessRunner", Runner)
    vector = ResourceVector(10, 1024, 1, 0, 0, {})
    config = SimpleNamespace(owner_instance_id="owner", activity_resources={"component_download": vector, "component_probe": vector})
    composition = SimpleNamespace(state_root=tmp_path, log_root=tmp_path / "logs", resource_configuration=config,
                                  resource_broker="broker", containment="containment",
                                  operation_log=SimpleNamespace(emit=lambda **kw: None))
    authority = NativeCliStartupUpdates(composition)
    authority.run_selected(["cli.grok"], threading.Event(), switch_back=True)
    authority.run_selected(["cli.grok"], threading.Event())
    assert "--switch-back" in calls[0] and "--switch-back" not in calls[1]


class Work:
    def __init__(self):
        self.calls = []

    def run_selected(self, components, cancellation, **options):
        self.calls.append((list(components), options))
        return {"components": [{"component_id": value, "update_phase": "updated"} for value in components]}

    def releases(self):
        return [{"component_id": "cli.grok", "installed_version": "2", "previous_version": "1"}]


def test_the_job_needs_confirmation_and_asks_for_the_switch(tmp_path):
    from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
    import time
    work = Work()
    jobs = RuntimeUpdateJobs(tmp_path, inventory=None, cli_updates=work)
    try:
        arguments = dict(owner_id="user", operation_id="one", component_ids=["cli.grok"])
        with pytest.raises(ValueError, match="confirm"):
            jobs.submit("cli_switch_back", **arguments)
        row = jobs.submit("cli_switch_back", **arguments, confirmed=True)
        deadline = time.monotonic() + 5
        while jobs.status(row["job_id"])["active"] and time.monotonic() < deadline:
            time.sleep(.01)
        assert work.calls == [(["cli.grok"], {"switch_back": True})]
        assert jobs.cli_releases()[0]["previous_version"] == "1"
    finally:
        jobs.stop()


def test_an_agent_can_ask_to_switch_back_from_discovery_94():
    from agent_rocko.mediated_application_services import _typed_request
    from agent_rocko.runtime_update_service import MANAGE_ACTIONS
    tool = "application.components.switch_back_cli"
    assert _typed_request(tool, "rocko", discovery_version=93) is None
    request = _typed_request(tool, "rocko", discovery_version=94)
    assert request["action"] == "runtime_cli_switch_back" and request["action"] in MANAGE_ACTIONS
    assert request["effect"] == "external_effect"
    assert request["schema"]["properties"]["component_ids"]["items"]["enum"] == ["cli.codex", "cli.grok", "cli.claude", "cli.antigravity"]
    assert set(request["schema"]["required"]) == {"component_ids", "confirmed", "operation_id"}
