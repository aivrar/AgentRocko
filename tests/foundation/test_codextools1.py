"""codextools1: Codex jobs may get AR's tools, behind the harness setting "cli_job_tools_codex" (off by default). The
job command tells Codex to call AR's own server's tools without asking and keeps approval_policy never for everything
else; image_nodes says it only reads. One reader decides which CLIs get job tools (tools_providers), for the offer, the
routes list's mark and the runner. What no test here can show: that the installed Codex accepts the key and lets the
call through. That is ONE real Codex job (PLACING-codextools1.txt)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab, cli_job_runner, harness_settings, job_tool_server
from agent_rocko.cli_job_runner import JobSettings, job_command, tools_providers
from agent_rocko.harness_settings import HarnessSettingsStore, defaults
from .test_job_stop_keeps_work import POSIX, _runs, project_area  # noqa: F401
from .test_job_tools_4b import JOB_CONTEXT, REAL_TOOLS_PROVIDERS, Service, _image, _real, tools_cli  # noqa: F401
from .test_job_vouched_limit import SANDBOX
from .test_merge_at_capture_merge1 import store  # noqa: F401

CODEX = SimpleNamespace(provider_name="codex", executable="/usr/bin/codex", route=SimpleNamespace(model="configured-default"))
ROWS = [{"id": "codex-main", "transport": "codex_cli"}, {"id": "claude-main", "transport": "claude_agent_sdk"},
        {"id": "grok-main", "transport": "grok_cli"}, {"id": "codex-ar", "transport": "codex_cli"}]
REFS = ["model-route:cli/" + row["id"] for row in ROWS]
REAL_JOB_SETTINGS = fab._job_settings  # The shared job seam puts a fixed stand-in here; the switch needs the real one.


def configs(command) -> list[str]:
    return [command[index + 1] for index, part in enumerate(command[:-1]) if part == "--config"]


def test_the_job_command_approves_only_ar_s_own_server_and_keeps_approval_never(tmp_path):
    command = job_command(CODEX, copy=tmp_path, settings=JobSettings(), prompt_inside="", sdk_cli=None,
                          tools="/usr/bin/python3")
    servers = [value for value in configs(command) if value.startswith("mcp_servers")]
    assert 'approval_policy="never"' in configs(command)
    assert servers == ['mcp_servers={ar={command="/usr/bin/python3",args=["-I","/run/ar-job/tools-bridge.py"],'
                       f'startup_timeout_sec=20,tool_timeout_sec={cli_job_runner.MCP_TOOL_SECONDS},'
                       'default_tools_approval_mode="approve"}}'], "one server, AR's, and only it is approved"
    assert sum("approval" in value for value in configs(command)) == 2
    bare = job_command(CODEX, copy=tmp_path, settings=JobSettings(), prompt_inside="", sdk_cli=None, tools=None)
    assert [value for value in configs(bare) if value.startswith("mcp_servers")] == ["mcp_servers={}"]
    assert "default_tools_approval_mode" not in " ".join(bare)


def gateway(tmp_path, monkeypatch, extra):
    settings = {"cli_worker_tools": "own", "cli_worker_tools_routes": {"codex-ar": "ar"}, **extra}
    monkeypatch.setattr(harness_settings, "HarnessSettingsStore",
                        lambda root: SimpleNamespace(snapshot=lambda: {"settings": settings}))
    return SimpleNamespace(root=tmp_path, snapshot=lambda: {"routes": [dict(row) for row in ROWS]},
                           configured_model_routes=lambda: [{"route_ref": ref} for ref in REFS])


@pytest.fixture
def python_here(monkeypatch):
    monkeypatch.setattr(cli_job_runner, "job_tools_python", lambda: "/usr/bin/python3")


def test_off_codex_is_not_marked_and_not_offered(tmp_path, monkeypatch, python_here):
    comfy = SimpleNamespace(installed=lambda: True)
    for extra in ({}, {"cli_job_tools_codex": False}):
        assert fab.image_worker_routes(gateway(tmp_path, monkeypatch, extra), comfy) == {"model-route:cli/claude-main"}
        assert tools_providers(extra) == ("claude-sdk",)
    assert fab.job_tools_given(SimpleNamespace(), "codex", "w1", object(), providers=tools_providers({})) == (
        None, "provider")


def test_on_codex_is_marked_and_offered_as_a_claude_route(tmp_path, monkeypatch, python_here):
    marked = fab.image_worker_routes(gateway(tmp_path, monkeypatch, {"cli_job_tools_codex": True}),
                                     SimpleNamespace(installed=lambda: True))
    assert marked == {"model-route:cli/claude-main", "model-route:cli/codex-main"}, "codex-ar keeps AR's tools mode"
    monkeypatch.setattr(fab, "job_tool_hooks", lambda *args: None)
    monkeypatch.setattr(fab, "_missing_hook", lambda *args: "binding")
    given = fab.job_tools_given(SimpleNamespace(comfy_supervisors=SimpleNamespace(installed=lambda: True)),
                                "codex", "w1", object(),
                                providers=tools_providers({"cli_job_tools_codex": True}))
    assert given == (None, "no_hooks:binding"), "past the provider check, as Claude is"
    assert fab.job_tools_given(SimpleNamespace(), "grok", "w1", object(),
                               providers=tools_providers({"cli_job_tools_codex": True})) == (None, "provider")


def test_the_setting_saves_and_reads_through_the_real_settings_store(tmp_path):
    store_ = HarnessSettingsStore(tmp_path)
    assert "cli_job_tools_codex" not in store_.snapshot()["settings"]
    store_.save({**defaults(), "cli_job_tools_codex": True}, expected_revision=0, command_id="on", actor_id="user")
    saved = store_.snapshot()["settings"]
    assert saved["cli_job_tools_codex"] is True and tools_providers(saved) == ("claude-sdk", "codex")
    assert "cli_job_tools_codex" not in harness_settings.PERSON_ONLY_SETTINGS, "an ordinary setting"
    with pytest.raises(ValueError, match="Codex jobs get AR's tools must be true or false"):
        store_.save({**defaults(), "cli_job_tools_codex": "yes"}, expected_revision=1, command_id="bad",
                    actor_id="user")


def test_tools_list_says_image_nodes_only_reads_and_claims_nothing_for_the_image_tool():
    assert job_tool_server._NODES["annotations"] == {"readOnlyHint": True}
    assert "annotations" not in job_tool_server._IMAGE
    json.dumps([job_tool_server._NODES, job_tool_server._IMAGE])  # What tools/list sends is plain JSON.


@POSIX
@SANDBOX
def test_with_the_setting_on_a_codex_job_is_offered_and_its_bridge_runs_the_image_tool(tools_cli, store, monkeypatch):
    """The wiring only: a Codex-shaped stand-in CLI reads the job's tool-server setting and calls image_generate through
    AR's real bridge and server. It does not show that the real Codex lets the call through."""
    monkeypatch.setattr(cli_job_runner, "TOOLS_PROVIDERS", REAL_TOOLS_PROVIDERS)
    HarnessSettingsStore(Path(tools_cli.root) / "state").save(
        {**defaults(), "cli_job_tools_codex": True}, expected_revision=0, command_id="on", actor_id="user")
    service = Service()
    run, asked, seen = _real(tools_cli, store, monkeypatch, service)
    monkeypatch.setattr(fab, "_job_settings", REAL_JOB_SETTINGS)  # Reads the saved setting from the route's root.
    commands = []
    real_command = cli_job_runner.job_command
    monkeypatch.setattr(cli_job_runner, "job_command",
                        lambda *a, **k: commands.append(real_command(*a, **k)) or commands[-1])
    run(job_context=JOB_CONTEXT)
    row, = _runs(tools_cli.root)
    assert row["ok"] is True and row.get("ar_tools") == "given", row
    assert 'approval_policy="never"' in commands[0]
    assert [p for p in configs(commands[0]) if p.startswith("mcp_servers=")][0].endswith(
        'default_tools_approval_mode="approve"}}')
    assert service.submitted and _image(store) is not None
