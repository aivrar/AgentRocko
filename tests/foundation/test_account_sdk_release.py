"""Offline account-runtime dispatch, publication and fresh-install contracts."""
from contextlib import nullcontext
import hashlib
import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace as Obj

import pytest
from jsonschema import Draft202012Validator

from agent_rocko import claude_sdk_upgrade_worker as installer
from agent_rocko import codex_sdk_worker as worker
from agent_rocko.claude_sdk_runtime import CodexSdkRuntimeStore
from agent_rocko.codex_sdk_provider import CodexSdkModelAdapter, sdk_command
from agent_rocko.native_cli_auth import NativeCliAuth
from agent_rocko.native_cli_auth_worker import official_command, public_prompt
from agent_rocko.native_cli_model_catalog_store import NativeCliModelCatalogStore
from agent_rocko.native_cli_startup import NativeCliStartupUpdates
from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko.runtime_update_inventory import ACCOUNT_SOURCES


def test_catalog_has_three_optional_latest_offers():
    catalog = load_optional_component_catalog()
    schema = Path(__file__).resolve().parents[2] / "contracts/product/optional-component-catalog.schema.json"
    Draft202012Validator(json.loads(schema.read_text("utf-8"))).validate(catalog)
    rows = {row["id"]: row for row in catalog["components"]}
    # cli.antigravity is offered by Runtime updates only: a catalog row needs a new image (immutable catalog).
    assert set(ACCOUNT_SOURCES) - set(rows) == {"cli.antigravity"}
    for name, (_, source) in ACCOUNT_SOURCES.items():
        if name == "cli.antigravity":
            continue
        row = rows[name]
        assert not row["default_installed"]
        assert row["target"] == {"version": None, "ref": "latest-stable", "source": source,
                                 "qualification_status": "pending_ar_qualification", "update_policy": "explicit_check"}
        assert not row["shared_dependency_groups"]


@pytest.mark.parametrize("package", ["openai-codex", "claude-agent-sdk"])
def test_first_resolution_asks_pypi_for_unversioned_package(tmp_path, monkeypatch, package):
    def inspect_plan(command, *_args, **_kwargs):
        assert command[-1] == package
        assert command[command.index("--index-url") + 1] == "https://pypi.org/simple"
        assert "--dry-run" in command and "--only-binary=:all:" in command
        raise RuntimeError("stop at resolution")
    monkeypatch.setattr(installer, "run", inspect_plan)
    with pytest.raises(RuntimeError, match="stop at resolution"):
        installer.install_dependencies(tmp_path, "test-python", {}, "9.8.7", package)


def publish(store):
    tree = store.directory() / ("release-" + "a" * 32)
    binary = tree / "lib/site-packages/codex_cli_bin/bin/codex"
    for path in (tree / "bin/python", binary):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"mock")
    store.activate(dict(directory=tree.name, sdk_version="1.2.3", cli_version="2.3.4",
                        cli_path=binary.relative_to(tree).as_posix(), cli_bytes=4,
                        cli_sha256=hashlib.sha256(b"mock").hexdigest(), installed_at_ns=123))


def test_legacy_catalog_can_be_adopted_with_a_retained_install(tmp_path):
    import copy
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    current = load_optional_component_catalog()
    old = copy.deepcopy(current)
    old["components"] = [row for row in old["components"] if row["id"] != "cli.claude"]
    entry = next(row for row in old["components"] if row["id"] == "cli.codex")
    entry["install_method"] = "native_archive"
    entry["compatibility"]["environment"] = "native_executable"
    entry["target"].update(version="1.2.3", ref="rust-v1.2.3", qualification_status="qualified",
                           source="config/product/component-locks/cli.codex-linux-x86_64.json")
    prior = OptionalComponentStateAuthority(tmp_path, catalog=old)
    state = prior.record_component_state("cli.codex", status="installed", expected_revision=0,
                                         installed_version="1.2.3", installed_ref="rust-v1.2.3")
    target = OptionalComponentStateAuthority(tmp_path, catalog=current)
    review = target._catalog_transition_review(old, state)
    assert review["changes"]["components"]["added"] == ["cli.claude"]
    assert prior.load()["components"]["cli.codex"]["installed_version"] == "1.2.3"


def test_grok_download_follows_stable_authority():
    from agent_rocko.native_cli_upgrade_worker import release_asset
    for version in ("7.1.0", "8.0.1"):
        assert release_asset("cli.grok", version.encode()) == (
            version, f"https://x.ai/cli/grok-{version}-linux-x86_64.gz", None, None)


def test_failed_sdk_probe_keeps_active_and_names_candidate(tmp_path, monkeypatch):
    store = CodexSdkRuntimeStore(tmp_path)
    publish(store)
    before = store.record()
    monkeypatch.setattr(store, "lock", lambda **kw: nullcontext())
    monkeypatch.setattr(installer, "latest_version", lambda source: "8.9.0")
    monkeypatch.setattr(installer, "install_dependencies", lambda *args: None)
    def run(command, *_args, **kwargs):
        if "--probe" in command:
            raise RuntimeError("incompatible event shape")
        assert "venv" in command
    monkeypatch.setattr(installer, "run", run)
    with pytest.raises(RuntimeError, match="incompatible"):
        installer.update(store)
    assert store.record() == before
    assert list(store.root.glob("release-*")) == [store.root / before["current"]["directory"]]
    status = json.loads((store.root / "status.json").read_text())
    assert status["phase"] == "failed" and "8.9.0" in status["detail"]


def test_fresh_start_and_status_have_no_account_io(tmp_path, monkeypatch):
    from agent_rocko import runtime_update_inventory as inventory
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes
    class Offline:
        def fetch(self, *args, **kwargs):
            pytest.fail("fresh startup contacted an account runtime authority")
    composition = Obj(state_root=tmp_path, resource_broker=None, resource_configuration=None)
    updates = NativeCliStartupUpdates(composition)
    assert all(row["update_phase"] == "not_checked" for row in updates.observe()["components"])
    assert all(row["installed_version"] is None for row in updates.releases())
    assert not any(row["installed"] for row in NativeCliAuth(composition).status()["providers"])
    assert not GatewayCliRoutes._installed(Obj(root=tmp_path), "codex_cli")
    assert all(row["status"] == "unavailable" for row in NativeCliModelCatalogStore(tmp_path).snapshot().values())
    assert list(tmp_path.iterdir()) == []
    # Exercise the real inventory startup with only the three authorities under test.
    monkeypatch.setattr(inventory, "UPSTREAM_IDS", ())
    state = Obj(catalog={"components": []}, observe=lambda: {"components": {}})
    observed = inventory.RuntimeUpdateInventory(tmp_path, state, updates, fetcher=Offline())
    observed.start()
    assert observed._thread is None and observed._startup_error is None
    assert list(observed.path.parent.iterdir()) == []
    source = Path(inventory.__file__).with_name("cli.py").read_text("utf-8")
    assert "target=native_cli_updates.startup_housekeeping" not in source


def test_explicit_check_offers_newer_version_without_installing(tmp_path, monkeypatch):
    from agent_rocko import runtime_update_inventory as inventory
    class Metadata:
        def fetch(self, url, **kw):
            return b"3.0.0" if url.endswith("/stable") else json.dumps({"releases": {
                "4.0.0.post1": [{"filename": "sdk-4.0.0.post1-py3-none-any.whl", "packagetype": "bdist_wheel"}]}}).encode()
    monkeypatch.setattr(inventory, "UPSTREAM_IDS", ())
    updates = NativeCliStartupUpdates(Obj(state_root=tmp_path))
    store = CodexSdkRuntimeStore(tmp_path)
    publish(store)
    state = Obj(catalog={"components": []}, observe=lambda: {"components": {}})
    result = inventory.RuntimeUpdateInventory(tmp_path, state, updates, fetcher=Metadata()).refresh()
    assert result["checked_sources"] == len(ACCOUNT_SOURCES) == 4  # Codex, Claude, Grok and Antigravity.
    row = next(row for row in result["inventory"]["cli_updates"]["components"] if row["component_id"] == "cli.codex")
    assert (row["installed_version"], row["latest_version"], row["status"]) == ("1.2.3", "4.0.0.post1", "update_available")
    assert store.record()["current"]["sdk_version"] == "1.2.3"


def test_dispatch_and_login_switch_only_after_publication(tmp_path, monkeypatch):
    from agent_rocko.native_cli_provider import CodexCliModelAdapter
    from agent_rocko.native_cli_runtime import NativeCliRuntimeStore
    store = CodexSdkRuntimeStore(tmp_path)
    adapter = object.__new__(CodexSdkModelAdapter)
    adapter.managed_cli_state_root = tmp_path
    adapter.environment = {"CODEX_HOME": str(tmp_path / "profile")}
    monkeypatch.setattr(CodexCliModelAdapter, "_execute_versioned", lambda *args, **kw: "legacy")
    monkeypatch.setattr(NativeCliRuntimeStore, "execution", lambda *a: nullcontext("legacy-codex"))
    monkeypatch.setattr(CodexSdkRuntimeStore, "lock", lambda *a: nullcontext())
    assert adapter._execute_versioned(None) == "legacy"
    with official_command(tmp_path, "codex_cli") as command:
        assert command[-2:] == ["login", "--device-auth"]
    publish(store)
    monkeypatch.setattr(CodexSdkModelAdapter, "_execute_pinned", lambda self, req: (self._sdk_bound, self.executable))
    python, _ = store.paths(store.record()["current"])
    assert adapter._execute_versioned(None) == (True, str(python))
    with official_command(tmp_path, "codex_cli") as command:
        assert command[0] == str(python) and command[-1] == "--login"


def test_worker_login_and_subscription_only(tmp_path, monkeypatch, capsys):
    login = Obj(verification_url="https://auth.openai.com/codex/device", user_code="ABCD-1234",
                wait=lambda: Obj(success=True))
    kind = ["chatgpt"]
    account = Obj(model_dump=lambda **kw: {"type": kind[0]})
    sdk = Obj(CodexConfig=lambda **kw: kw, Codex=lambda cfg: nullcontext(Obj(
        login_chatgpt_device_code=lambda: login, account=lambda: Obj(account=account))))
    monkeypatch.setitem(sys.modules, "openai_codex", sdk)
    monkeypatch.setattr(sys, "argv", ["worker", "--login"])
    environment = {"CODEX_HOME": str(tmp_path), "OPENAI_API_KEY": "fake", "CODEX_API_KEY": "fake",
                   "OPENAI_BASE_URL": "fake", "CODEX_ACCESS_TOKEN": "fake", "UNRELATED_TOKEN": "fake"}
    monkeypatch.setattr(worker.os, "environ", environment)
    assert worker.main() == 0
    assert environment == {"CODEX_HOME": str(tmp_path)}
    prompt = public_prompt("codex_cli", capsys.readouterr().out)
    assert (prompt["sign_in_url"], prompt["device_code"]) == (login.verification_url, login.user_code)
    kind[0] = "apiKey"
    assert worker.main() == 1


def test_worker_streams_fresh_thread_and_usage(tmp_path, monkeypatch, capsys):
    item = Obj(model_dump=lambda **kw: {"type": "agentMessage", "id": "m", "text": "reply", "phase": "final_answer"})
    def event(method, **fields):
        return Obj(method=method, payload=Obj(**fields))
    events = [event("item/completed", item=item), event("thread/tokenUsage/updated", token_usage=Obj(
        total=Obj(input_tokens=4, output_tokens=2, cached_input_tokens=1))),
        event("turn/completed", turn=Obj(status=Obj(value="completed")))]
    def start(**kw):
        assert kw == dict(cwd=str(tmp_path), model=None, sandbox="read", approval_mode="deny", ephemeral=True)
        return Obj(turn=lambda text, output_schema: Obj(stream=lambda: iter(events)))
    client = Obj(thread_start=start, account=lambda: Obj(account=Obj(model_dump=lambda **kw: {"type":"chatgpt"})))
    def config(**kw):
        import tomllib
        overrides = tomllib.loads("\n".join(kw["config_overrides"]))
        client._client = Obj(request=lambda *args, **kwargs: Obj(root={"config": overrides}))
        assert "check_for_update_on_startup=false" in kw["config_overrides"]
        assert {"features.multi_agent=false", "agents.enabled=false", "features.multi_agent_v2=false"} <= set(kw["config_overrides"])
        assert 'forced_login_method="chatgpt"' in kw["config_overrides"]
        return kw
    sdk = Obj(CodexConfig=config, Codex=lambda cfg: nullcontext(client), ApprovalMode=Obj(deny_all="deny"),
              Sandbox=Obj(read_only="read", workspace_write="write"))
    monkeypatch.setitem(sys.modules, "openai_codex", sdk)
    monkeypatch.setattr(worker.os, "environ", {"CODEX_HOME": str(tmp_path)})
    monkeypatch.setattr(sys, "stdin", Obj(buffer=io.BytesIO(b"prompt")))
    monkeypatch.setattr(sys, "argv", sdk_command("python", tmp_path, "configured-default", None, None)[2:])
    assert worker.main() == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines[1]["item"] == {"id":"m", "text":"reply", "type":"agent_message"}
    assert lines[-1] == {"type":"turn.completed","usage":{"input_tokens":4,"output_tokens":2,"cached_input_tokens":1}}


def test_host_mediated_turn_disables_native_bridges(tmp_path):
    import tomllib
    adapter = object.__new__(CodexSdkModelAdapter)
    adapter._sdk_bound = True
    adapter.executable = "sdk-python"
    adapter.mcp_executable = "ar-mcp"
    adapter.reasoning_effort = adapter.service_tier = None
    adapter.workspace_root = tmp_path
    adapter.route = Obj(model="configured-default")
    adapter.environment = {}
    def settings(request):
        command = adapter._command(request, None)
        return tomllib.loads("\n".join(command[i + 1] for i, arg in enumerate(command) if arg == "--config"))
    assert "--mediated" in adapter._command(Obj(tools=["one"]), None)
    native = Obj(model_dump=lambda **kw: {"type": "commandExecution", "id": "one"})
    assert worker.stream_turn([Obj(method="item/started", payload=Obj(item=native))], mediated=True) == 1
    options = settings(Obj(tools=["one"]))
    assert not options["mcp_servers"] and options["web_search"] == "disabled"
    assert all(options["features"][key] is False for key in ("apps", "shell_tool", "view_image", "plugins", "goals"))
    assert options["features"]["code_mode"]["enabled"] is False
    assert settings(Obj(tools=[]))["mcp_servers"] == {
        "agent_rocko": {"command": "ar-mcp", "args": [], "required": True, "startup_timeout_sec": 30}}


def test_sdk_job_preserves_ar_tool_selection_and_runs_read_only_chat(tmp_path, monkeypatch):
    # Only command construction runs. Linux file-open flags are evaluated at module import.
    for flag in ("O_NOFOLLOW", "O_NONBLOCK", "O_NOCTTY", "O_CLOEXEC", "O_DIRECTORY"):
        if not hasattr(os, flag):
            monkeypatch.setattr(os, flag, 0, raising=False)
    from agent_rocko.cli_job_runner import JobSettings, job_command
    adapter = Obj(provider_name="codex", route=Obj(model="configured-default"), executable="sdk-python")
    args = dict(copy=tmp_path, settings=JobSettings(), prompt_inside="/tmp/prompt", sdk_cli="bundled-codex")
    assert "mcp_servers={}" in job_command(adapter, **args)
    command = job_command(adapter, tools="/usr/bin/python3", **args)
    tables = [arg for arg in command if arg.startswith("mcp_servers=")]
    assert len(tables) == 1 and tables[0].startswith('mcp_servers={ar={command="/usr/bin/python3"')
    assert command[command.index("--sandbox") + 1] == "workspace-write"
    assert "workspace-write" not in job_command(adapter, reviewer=True, **args)
    chat = job_command(adapter, chat=True, tools="/usr/bin/python3", **{**args, "settings": JobSettings(internet=False)})
    assert chat[chat.index("--sandbox") + 1] == "read-only"
    # A chat turn's bridge runs through the traced launcher (bridge_stdio); the same bridge program and arguments.
    assert "features.shell_tool=false" in chat and ('mcp_servers={ar={command="/bin/sh",args=["/run/ar-job/bridge-launch",'
                                                    '"-I","/run/ar-job/tools-bridge.py"],required=true,') in " ".join(chat)


def test_unsigned_probe_opens_each_real_call_policy_without_starting_a_turn():
    configs, threads = [], []
    def config(**kwargs):
        configs.append(kwargs["config_overrides"])
    import tomllib
    def request(method, params, **kwargs):
        assert method == "config/read" and params == {"includeLayers": False}
        return Obj(root={"config": tomllib.loads("\n".join(configs[-1]))})
    sdk = Obj(CodexConfig=config, Codex=lambda _: nullcontext(Obj(account=lambda: None, _client=Obj(request=request),
        thread_start=lambda **kw: threads.append(kw))), Sandbox=Obj(workspace_write="write", read_only="read"),
        ApprovalMode=Obj(deny_all="deny"))
    worker.probe_threads(sdk)
    assert [t["sandbox"] for t in threads] == ["read", "read", "write"]
    assert all(t["ephemeral"] and t["approval_mode"] == "deny" for t in threads)
    assert all(set(worker.BASE_CONFIG) <= set(cfg) for cfg in configs)
    with pytest.raises(ValueError, match="overrides"):
        worker.verify_overrides({"features": {"apps": True}}, ("features.apps=false",))
    assert "tools.update_plan.enabled=false" in configs[1]
    assert any(value.startswith("mcp_servers={ar=") for value in configs[2])


@pytest.mark.parametrize("late", [False, True])
def test_governed_update_checks_actual_profile_before_publication(tmp_path, monkeypatch, late):
    from agent_rocko.native_cli_startup import codex_update_environment
    from agent_rocko.resource_governed_native_process import _environment
    custom = tmp_path / "custom"
    config = custom / "home/.codex/config.toml"
    config.parent.mkdir(parents=True)
    monkeypatch.setenv("AR_HARNESS_WORKER_CLI_ROOT", str(custom))
    env = _environment(codex_update_environment(tmp_path))
    monkeypatch.setattr(os, "environ", env)
    store = CodexSdkRuntimeStore(tmp_path)
    monkeypatch.setattr(store, "lock", lambda **kw: nullcontext())
    monkeypatch.setattr(installer, "latest_version", lambda *_: "2.0.0")
    def install(*args):
        assert late
        config.touch()
        return {"sdk_version": "2.0.0"}
    if not late:
        config.touch()
    monkeypatch.setattr(installer, "install", install)
    with pytest.raises(installer.CustomCodexConfiguration, match="worker"):
        installer.update(store)
    assert store.record() is None
    state = json.loads((store.root / "status.json").read_text())
    assert "worker profile" in state["detail"]
    assert state["notice"] == (
        "Codex's software could not be changed because its worker profile has a custom config.toml. "
        "Move that file out of the profile's .codex folder."
    )


def test_first_sdk_switch_back_selects_retained_codex_cli(tmp_path, monkeypatch):
    legacy = tmp_path / "components/runtime/components/cli.codex/bin/codex"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"legacy")
    legacy.chmod(0o755)
    store = CodexSdkRuntimeStore(tmp_path)
    publish(store)
    updates = NativeCliStartupUpdates(Obj(state_root=tmp_path))
    row = next(row for row in updates.releases() if row["component_id"] == "cli.codex")
    assert row["previous_version"] == "retained Codex CLI"
    monkeypatch.setattr(store, "lock", lambda **kw: nullcontext())
    monkeypatch.setattr(installer, "sync_directory", lambda *_: None)
    installer.switch_back(store)
    assert store.record() is None and legacy.read_bytes() == b"legacy"
    assert updates._status("cli.codex")["notice"] == "Codex is back on its previous software."
    assert all("notice" not in row for row in updates.observe()["components"])


def test_relocated_account_check_reads_fresh_offers_and_rejects_install_attempt(tmp_path):
    import runpy
    root = Path(__file__).resolve().parents[2]
    check = runpy.run_path(str(root / "packaging/linux/qualify_relocated_backend.py"))["_fresh_account_offers"]
    product = Obj(state_root=tmp_path, install_root=tmp_path / "components/runtime",
                  catalog=load_optional_component_catalog())
    offers = check(product)
    assert set(offers) == {"cli.claude", "cli.codex", "cli.grok"}
    fresh = runpy.run_path(str(root / "packaging/linux/qualify_fresh_portable.py"))["_account_offers"]
    rows = [dict(item, installed_status="absent") for item in product.catalog["components"]]
    assert fresh(rows) == offers
    with pytest.raises(RuntimeError, match="all three"):
        fresh([row for row in rows if row["id"] != "cli.claude"])
    assert list(tmp_path.iterdir()) == []
    CodexSdkRuntimeStore(tmp_path).directory()
    with pytest.raises(RuntimeError, match="cli.codex"):
        check(product)


@pytest.mark.parametrize("transport", ["codex_cli", "grok_cli", "claude_agent_sdk"])
def test_configured_missing_runtime_leaves_profile_uncreated(tmp_path, monkeypatch, transport):
    from agent_rocko import harness_bootstrap as bootstrap
    monkeypatch.setenv("AR_HARNESS_WORKER_TRANSPORT", transport)
    monkeypatch.setenv("AR_HARNESS_WORKER_CLI_ROOT", str(tmp_path / "custom"))
    monkeypatch.setattr(bootstrap, "_native_mcp_executable", lambda: None)
    adapter = bootstrap._adapter("AR_HARNESS_WORKER", timeout_seconds=15, state_root=tmp_path)
    assert adapter.route.provider_id
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(Exception, match="Install the account runtime"):
        adapter.prepare_profile()
    # The closure sees the actual store when the person installs; supply an installed CLI fixture.
    if transport != "claude_agent_sdk":
        name = transport.split("_")[0]
        binary = tmp_path / f"components/runtime/components/cli.{name}/bin/{name}"
        binary.parent.mkdir(parents=True)
        binary.touch()
        binary.chmod(0o755)
        adapter.prepare_profile()
        assert adapter.workspace_root.is_dir()


def test_only_installed_and_routed_grok_is_prewarmed(tmp_path, monkeypatch):
    updates = NativeCliStartupUpdates(Obj(state_root=tmp_path))
    calls = []
    monkeypatch.setattr(updates, "warm_installed", calls.append)
    monkeypatch.setenv("AR_HARNESS_WORKER_TRANSPORT", "grok_cli")
    assert updates.warm_configured_grok(None) is None and list(tmp_path.iterdir()) == []
    binary = tmp_path / "components/runtime/components/cli.grok/bin/grok"
    binary.parent.mkdir(parents=True)
    binary.touch()
    binary.chmod(0o755)
    monkeypatch.delenv("AR_HARNESS_WORKER_TRANSPORT")
    assert updates.warm_configured_grok(None) is None
    monkeypatch.setenv("AR_HARNESS_REVIEWER_TRANSPORT", "grok_cli")
    task = updates.warm_configured_grok(None)
    task.join(5)
    assert calls == [("cli.grok",)]
    monkeypatch.delenv("AR_HARNESS_REVIEWER_TRANSPORT")
    resolver = Obj(configured_model_routes=lambda: [{"provider_id": "xai.grok-cli"}])
    updates.warm_configured_grok(Obj(model_route_execution_resolver=resolver)).join(5)
    assert calls == [("cli.grok",), ("cli.grok",)]


@pytest.mark.parametrize("status_fault", [False, True])
def test_job_after_selection_survives_stop_and_failed_status_write(tmp_path, monkeypatch, status_fault):
    from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
    from tests.foundation.test_runtime_update_controls import finish
    controller = NativeCliStartupUpdates(Obj(state_root=tmp_path))
    def publish_then_stop(components, cancellation, **kwargs):
        publish(CodexSdkRuntimeStore(tmp_path))
        cancellation.set()
        monkeypatch.setattr(controller, "_mark", lambda *args: (_ for _ in ()).throw(OSError("write fault")))
    monkeypatch.setattr(controller, "_run", publish_then_stop)
    jobs = RuntimeUpdateJobs(tmp_path / "jobs", inventory=None, cli_updates=controller)
    update = jobs._update
    def write(job_id, **kw):
        if status_fault and kw.get("state") == "completed":
            raise OSError("job receipt unavailable")
        return update(job_id, **kw)
    monkeypatch.setattr(jobs, "_update", write)
    try:
        job = jobs.submit("cli_update", owner_id="user", operation_id="install", component_ids=["cli.codex"], confirmed=True)
        result = finish(jobs, job["job_id"])
        assert result["state"] == "completed"
        account = result["result"]["components"][0]
        assert account["installed_version"] == "1.2.3"
        assert account["notice"] == "Codex's software is installed (version 1.2.3)."
        assert "Stop arrived after selection." in account["detail"]
        if status_fault:
            assert "could not be saved" in result["message"]
    finally:
        jobs.stop()


def test_overrides_accept_0172_echo_but_stay_strict():
    import tomllib
    server = '{ar={command="ar-probe",args=[],enabled=false,startup_timeout_sec=20,tool_timeout_sec=60}}'
    overrides = (*worker.call_overrides("workspace-write", True, server, True, "medium", "fast"), *worker.BASE_CONFIG)
    actual = tomllib.loads("\n".join(overrides))
    # openai-codex 0.172.0 echoes integer timeouts as floats and omits tools.update_plan.
    actual["mcp_servers"]["ar"].update(startup_timeout_sec=20.0, tool_timeout_sec=60.0)
    actual["tools"] = {"web_search": None}
    worker.verify_overrides(actual, overrides)
    actual.pop("tools")
    worker.verify_overrides(actual, overrides)
    assert "tools.update_plan.enabled=false" in overrides
    for echoed, sent in (({"a": 1}, "a=true"), ({"a": True}, "a=1"), ({"a": 1.0}, "a=true"),
                         ({"a": 20.5}, "a=20"), ({"a": "20"}, "a=20")):
        with pytest.raises(ValueError, match="overrides"):
            worker.verify_overrides(echoed, (sent,))
    actual["features"]["shell_tool"] = True
    with pytest.raises(ValueError, match="overrides"):
        worker.verify_overrides(actual, overrides)


@pytest.mark.parametrize("probe", [True, False])
def test_only_unsigned_probe_reports_failure_cause_on_stderr(monkeypatch, capsys, probe):
    monkeypatch.setattr(sys, "argv", ["worker", "--probe"] if probe else ["worker"])
    monkeypatch.setattr(worker, "main", lambda: (_ for _ in ()).throw(ValueError("did not return overrides")))
    assert worker.run_main() == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"type": "turn.failed", "error": {"message": "Codex SDK operation failed."}}
    assert captured.err == ("ValueError: did not return overrides\n" if probe else "")


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name != "posix", reason="probe links are a Linux runtime fact")
@pytest.mark.parametrize("fail", [False, True])
def test_codex_probe_home_is_outside_release_tree_and_removed(tmp_path, monkeypatch, fail):
    tree = tmp_path / ("release-" + "c" * 32)
    tree.mkdir()
    binary = tree / "lib/site-packages/codex_cli_bin/bin/codex"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"codex")
    monkeypatch.setattr(installer, "install_dependencies", lambda *args: "0.172.0")
    homes = []
    def run(command, directory, environment, *, timeout=90):
        if "venv" in command:
            return b""
        home = Path(environment["CODEX_HOME"])
        assert home.is_dir() and home.parent == tmp_path and home.name.startswith("probe-codex-home-")
        homes.append(home)
        if "--probe" in command:
            link = home / "tmp/arg0-linux/codex-arg0abc/apply_patch"
            link.parent.mkdir(parents=True)
            link.symlink_to(binary)
            installer.check_storage(directory)
            return json.dumps({"sdk_version": "0.172.0", "cli_version": "0.172.0", "cli_path": str(binary)}).encode()
        if fail:
            raise RuntimeError("version failed")
        return b"codex-cli 0.172.0\n"
    monkeypatch.setattr(installer, "run", run)
    if fail:
        with pytest.raises(RuntimeError, match="version failed"):
            installer.install(tree, "0.172.0", "openai-codex")
    else:
        entry = installer.install(tree, "0.172.0", "openai-codex")
        assert (entry["cli_version"], entry["cli_path"]) == ("0.172.0", binary.relative_to(tree).as_posix())
    assert len(homes) == 2 and homes[0] == homes[1] and not homes[0].exists()
    assert not list(tmp_path.glob("probe-codex-home-*"))


def test_failed_sdk_step_logs_exit_code_and_bounded_output_tail(tmp_path):
    # Raw bytes: a text-mode print would end each line with CR LF on Windows (the installer runs on Linux).
    script = "import sys; sys.stdout.buffer.write(b'x' * 5000 + b'\\npip said: boom\\x1b[31m\\n'); sys.exit(3)"
    with pytest.raises(RuntimeError, match=r"compatibility check failed \(exit 3\)") as caught:
        installer.run([sys.executable, "-I", "-c", script], tmp_path, {"PATH": "/usr/bin:/bin"}, timeout=10)
    message = str(caught.value)
    assert message.endswith("pip said: boom?[31m") and "\x1b" not in message
    assert len(message) < installer.MAX_DIAGNOSTIC_BYTES + 100
