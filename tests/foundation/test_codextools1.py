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
from .test_job_stop_keeps_work import POSIX, project_area  # noqa: F401
from .test_job_tools_4b import JOB_CONTEXT, REAL_TOOLS_PROVIDERS, Service, _image, _worker_bridge, tools_cli  # noqa: F401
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
                       f'required=true,startup_timeout_sec=30,tool_timeout_sec={cli_job_runner.MCP_TOOL_SECONDS},'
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


def test_ar_capable_routes_are_marked_even_when_native_tools_are_off(tmp_path, monkeypatch, python_here):
    monkeypatch.setattr(cli_job_runner.JobSandbox, "available", staticmethod(lambda: True))
    comfy = SimpleNamespace(installed=lambda: True)
    for old_opt_in in ({}, {"cli_job_tools_codex": False}, {"cli_job_tools_codex": True}):
        assert fab.image_worker_routes(gateway(tmp_path, monkeypatch, old_opt_in), comfy) == {REFS[3]}
    assert fab.image_worker_routes(gateway(tmp_path, monkeypatch, {"cli_tools": {"all": "own"}}), comfy) == set()


def test_the_setting_saves_and_reads_through_the_real_settings_store(tmp_path):
    store_ = HarnessSettingsStore(tmp_path)
    assert "cli_job_tools_codex" not in store_.snapshot()["settings"]
    store_.save({**defaults(), "cli_job_tools_codex": True}, expected_revision=0, command_id="on", actor_id="user")
    saved = store_.snapshot()["settings"]
    assert saved["cli_job_tools_codex"] is True and set(tools_providers(saved)) == {"claude-sdk", "codex", "grok", "antigravity"}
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
def test_saved_codex_setting_selects_the_bridge_for_the_private_image_worker(tools_cli, store, monkeypatch):
    """A Codex-shaped worker discovers its authorized AR catalog and writes an image in its private tree."""
    monkeypatch.setattr(cli_job_runner, "TOOLS_PROVIDERS", REAL_TOOLS_PROVIDERS)
    HarnessSettingsStore(Path(tools_cli.root) / "state").save(
        {**defaults(), "cli_job_tools_codex": True}, expected_revision=0, command_id="on", actor_id="user")
    commands = []
    real_command = cli_job_runner.job_command
    monkeypatch.setattr(cli_job_runner, "job_command",
                        lambda *a, **k: commands.append(real_command(*a, **k)) or commands[-1])
    row = _worker_bridge(tools_cli, store, monkeypatch)
    assert row["ok"] is True and row.get("ar_tools") == "given", row
    assert 'approval_policy="never"' in commands[0]
    assert [p for p in configs(commands[0]) if p.startswith("mcp_servers=")][0].endswith(
        'default_tools_approval_mode="approve"}}')
    assert _image(store) is not None
