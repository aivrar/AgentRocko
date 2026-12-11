"""Tests for Google Antigravity CLI (cli.antigravity / agy) plumbing and ToS guards."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

from agent_rocko.account_model_pool import KNOWN_EFFORTS, NAMES as POOL_NAMES
from agent_rocko.cli_job_runner import (
    ANTIGRAVITY_JOB_DISALLOWED,
    ANTIGRAVITY_MUTATING_TOOLS,
    ANTIGRAVITY_WEB_TOOLS,
    JobSettings,
    LOGIN_HOSTS,
    OFF_HOSTS_SEED,
    PARSERS,
    TOOLS_PROVIDERS,
    _Steps,
    _answered_before_list,
    antigravity_line,
    job_command,
    prompt_tokens,
)
from agent_rocko.cli_job_sandbox import JobSandbox, LOGIN_FILES, LOGIN_LIVE
from agent_rocko.cli_job_watch import JobWatch
from agent_rocko.gateway_cli_routes import PROVIDERS, TRANSPORTS, default_routes
from agent_rocko.harness_settings import (
    CLI_AGENTS,
    CLI_JOB_PROVIDERS,
    cli_toolset,
    defaults as harness_defaults,
    resource_inputs,
    normalize_settings as validate_harness_settings,
)
from agent_rocko.mediated_component_tools import COMPONENT_TYPED_REQUESTS
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.native_cli_account_catalog import normalize_antigravity_models
from agent_rocko.native_cli_auth_worker import (
    AUTH_PATHS,
    TRANSPORTS as AUTH_TRANSPORTS,
    auth_environment,
    public_prompt,
    sign_in_url,
)
from agent_rocko.native_cli_compatibility import help_evidence, qualified
from agent_rocko.native_cli_provider import (
    ANSWERING_MODEL_TRANSPORTS,
    AntigravityCliModelAdapter,
)
from agent_rocko.native_cli_runtime import CLI_NAMES
from agent_rocko.native_cli_startup import ACCOUNT_SOURCES, STARTUP_COMPONENTS
from agent_rocko.native_cli_updates import NativeCliUpdateError, _SOURCES, _latest_version
from agent_rocko.native_cli_upgrade_worker import (
    _verify_digest,
    account_update_notice,
    cached_download,
    extract,
    release_asset,
)


_SAMPLE_AGY_HELP = """Usage of agy:
  --dangerously-skip-permissions  Auto-approve all tool permission requests without prompting
  --disable-slash-commands        Disable slash command and skill expansion in print mode
  --effort                        Reasoning effort for the current CLI session (low|medium|high|xhigh|max)
  --input-format                  Input format for print mode (text, stream-json)
  --model                         Model for the current CLI session
  --output-format                 Output format for print mode (text, json, stream-json)
  --print                         Run a single prompt non-interactively and print the response
  --print-timeout                 Optional time limit for print mode
  --settings                      Settings for this session only, never saved

Available subcommands:
  acp             Start the Agent Client Protocol (ACP) stdio server
  models          List available models
  update          Update CLI
""".encode("utf-8")


class AntigravityCliPlumbingTests(unittest.TestCase):
    def test_manifest_and_release_asset_validation(self):
        sha512 = "a" * 128
        manifest = json.dumps({
            "version": "1.5.21",
            "url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.21-1/linux-x64/cli_linux_x64.tar.gz",
            "sha512": sha512,
        }).encode("utf-8")
        self.assertEqual(_latest_version("cli.antigravity", manifest), "1.5.21")
        version, url, size, digest = release_asset("cli.antigravity", manifest)
        self.assertEqual(version, "1.5.21")
        self.assertTrue(url.startswith("https://storage.googleapis.com/antigravity-public/antigravity-cli/"))
        self.assertIsNone(size)
        self.assertEqual(digest, "sha512:" + sha512)

        bad_host = json.dumps({
            "version": "1.5.21",
            "url": "https://evil.example.com/antigravity-public/antigravity-cli/1.5.21/linux-x64/cli_linux_x64.tar.gz",
            "sha512": sha512,
        }).encode("utf-8")
        with self.assertRaises(ValueError):
            release_asset("cli.antigravity", bad_host)

        bad_digest = json.dumps({
            "version": "1.5.21",
            "url": "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.21-1/linux-x64/cli_linux_x64.tar.gz",
            "sha512": "not-a-sha512",
        }).encode("utf-8")
        with self.assertRaises(ValueError):
            release_asset("cli.antigravity", bad_digest)

        with self.assertRaises(NativeCliUpdateError):
            _latest_version("cli.antigravity", b"not-json")

    def test_extract_and_sha512_cached_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "download"
            binary = b"#!/bin/sh\necho 1.5.21\n"
            with tarfile.open(archive, "w:gz") as tar:
                info = tarfile.TarInfo("antigravity")
                info.size = len(binary)
                info.mode = 0o755
                tar.addfile(info, io.BytesIO(binary))
            data = archive.read_bytes()
            sha256 = hashlib.sha256(data).hexdigest()
            sha512 = hashlib.sha512(data).hexdigest()
            self.assertTrue(_verify_digest(archive, sha256, "sha512:" + sha512))
            self.assertFalse(_verify_digest(archive, sha256, "sha512:" + ("0" * 128)))

            url = "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.21/linux-x64/cli_linux_x64.tar.gz"
            (root / "download.json").write_text(
                json.dumps({"url": url, "bytes": len(data), "sha256": sha256}), encoding="utf-8"
            )
            self.assertEqual(cached_download(root, url, None, "sha512:" + sha512), (len(data), sha256))
            self.assertIsNone(cached_download(root, url, None, "sha512:" + ("f" * 128)))

            if os.name == "posix":
                tree = root / "tree"
                payloads = extract("cli.antigravity", "1.5.21", archive, tree)
                self.assertEqual([p["install_path"] for p in payloads], ["bin/agy"])
                self.assertEqual((tree / "bin" / "agy").read_bytes(), binary)

                bad_archive = root / "bad.tar.gz"
                with tarfile.open(bad_archive, "w:gz") as tar:
                    info = tarfile.TarInfo("unexpected-bin")
                    info.size = len(binary)
                    info.mode = 0o755
                    tar.addfile(info, io.BytesIO(binary))
                with self.assertRaises(ValueError):
                    extract("cli.antigravity", "1.5.21", bad_archive, root / "bad-tree")

    def test_help_compatibility_and_model_catalog(self):
        ev = help_evidence("cli.antigravity", _SAMPLE_AGY_HELP)
        self.assertTrue(qualified([ev], "cli.antigravity"))
        with self.assertRaises(ValueError):
            help_evidence("cli.antigravity", b"Usage of agy:\n  --model x\n")

        rows = normalize_antigravity_models(
            "gemini-4-neon-high\tGemini 4 Neon (High)\n"
            "claude-opus-5-5-high\tClaude Opus 5.5 (High)\n"
        )
        self.assertEqual([r["model"] for r in rows], ["gemini-4-neon-high", "claude-opus-5-5-high"])
        self.assertEqual(rows[0]["display_name"], "Gemini 4 Neon (High)")
        self.assertIn("xhigh", rows[0]["reasoning_efforts"])
        self.assertIn("max", rows[0]["reasoning_efforts"])
        with self.assertRaises(ValueError):
            normalize_antigravity_models("invalid line without tab\n")

    def test_guided_sign_in_prompt_and_env(self):
        self.assertIn("antigravity_cli", AUTH_TRANSPORTS)
        self.assertEqual(AUTH_PATHS["antigravity_cli"], {("accounts.google.com", "/o/oauth2/auth")})
        url = "https://accounts.google.com/o/oauth2/auth?client_id=abc&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback"
        self.assertEqual(sign_in_url("antigravity_cli", url), url)
        self.assertIsNone(sign_in_url("antigravity_cli", "https://evil.example.com/o/oauth2/auth?client_id=abc"))
        prompt = public_prompt("antigravity_cli", f"Open this link:\n{url}\nPaste code:\n")
        self.assertEqual(prompt, {"sign_in_url": url, "device_code": None, "requires_code": True})
        with tempfile.TemporaryDirectory() as tmp:
            env, home = auth_environment(Path(tmp), "worker", "antigravity_cli")
            self.assertEqual(env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"], "1")
            self.assertEqual(env["AGY_CLI_DISABLE_AUTO_UPDATE"], "1")
            self.assertTrue((home / ".gemini" / "antigravity-cli").is_dir())
            self.assertTrue((home / ".gemini" / "config").is_dir())

    def test_tos_own_tools_only_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws, sc = root / "ws", root / "sc"
            ws.mkdir()
            sc.mkdir()
            adapter = AntigravityCliModelAdapter(
                model="gemini-4-neon-high",
                executable=sys.executable,
                workspace_root=ws,
                scratch_root=sc,
                reasoning_effort="high",
            )
            self.assertEqual(adapter.provider_name, "antigravity")
            self.assertEqual(adapter.route.provider_id, "google.antigravity-cli")
            self.assertTrue(adapter.own_tools_only)
            req = ModelRequest("tos-check", (ModelMessage("user", "hi"),))
            with self.assertRaises(ModelProviderError) as ctx:
                adapter._run_pinned(req)
            self.assertEqual(ctx.exception.code, "provider_unavailable")
            self.assertIn("own-tools", str(ctx.exception))

        # cli_toolset never returns brain-mode "ar" for Antigravity
        self.assertEqual(cli_toolset({"cli_tools": {"all": "ar"}}, "antigravity", "worker"), "both")
        self.assertEqual(cli_toolset({"cli_tools": {"antigravity": "own"}}, "antigravity", "worker"), "own")
        self.assertEqual(cli_toolset({"cli_tools": {"antigravity": "none"}}, "antigravity", "chat"), "none")
        self.assertEqual(cli_toolset({}, "antigravity", "chat"), "both")

    def test_job_command_and_stream_json_parser(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws, sc, copy = root / "ws", root / "sc", root / "copy"
            ws.mkdir()
            sc.mkdir()
            copy.mkdir()
            adapter = AntigravityCliModelAdapter(
                model="gemini-4-neon-high",
                executable="/opt/agy/bin/agy",
                workspace_root=ws,
                scratch_root=sc,
                reasoning_effort="high",
                managed_cli_state_root=root,
            )
            worker_cmd = job_command(adapter, copy=copy, settings=JobSettings(internet=False),
                                     prompt_inside="/tmp/p.txt", sdk_cli=None, reviewer=False, hard_seconds=120)
            self.assertEqual(worker_cmd[0], "/opt/agy/bin/agy")
            self.assertIn("--input-format", worker_cmd)
            self.assertIn("--output-format", worker_cmd)
            self.assertIn("--disable-slash-commands", worker_cmd)
            self.assertIn("--dangerously-skip-permissions", worker_cmd)
            self.assertIn("--model", worker_cmd)
            self.assertIn("gemini-4-neon-high", worker_cmd)
            self.assertIn("--effort", worker_cmd)
            self.assertIn("high", worker_cmd)
            w_settings = json.loads(worker_cmd[worker_cmd.index("--settings") + 1])
            self.assertTrue(ANTIGRAVITY_JOB_DISALLOWED.issubset(set(w_settings["permissions"]["deny"])))
            self.assertTrue(ANTIGRAVITY_WEB_TOOLS.issubset(set(w_settings["permissions"]["deny"])))
            self.assertFalse(ANTIGRAVITY_MUTATING_TOOLS.issubset(set(w_settings["permissions"]["deny"])))

            rev_cmd = job_command(adapter, copy=copy, settings=JobSettings(internet=False),
                                  prompt_inside="/tmp/p.txt", sdk_cli=None, reviewer=True, hard_seconds=120)
            r_settings = json.loads(rev_cmd[rev_cmd.index("--settings") + 1])
            self.assertTrue(ANTIGRAVITY_MUTATING_TOOLS.issubset(set(r_settings["permissions"]["deny"])))

            watch = JobWatch(provider="antigravity")
            steps = _Steps()
            antigravity_line({"event": "init", "init": {"model": "gemini-4-neon-high", "tools": ["run_command"]}}, watch, steps)
            self.assertEqual(steps.reported_model, "gemini-4-neon-high")
            antigravity_line({"event": "step_update", "step_update": {"step_index": 0, "state": "DONE", "step_type": "user_input"}}, watch, steps)
            antigravity_line({"event": "step_update", "step_update": {
                "step_index": 1, "state": "ACTIVE", "step_type": "tool", "tool_name": "view_file",
                "tool_info": {"name": "view_file", "parameters": {"AbsolutePath": "/work/a.py"}}}}, watch, steps)
            self.assertIn("step-1", steps.tools)
            antigravity_line({"event": "step_update", "step_update": {
                "step_index": 1, "state": "DONE", "step_type": "tool", "tool_name": "view_file",
                "tool_info": {"name": "view_file", "parameters": {"AbsolutePath": "/work/a.py"}, "output": "ok"}}}, watch, steps)
            self.assertEqual(steps.tools, {})
            antigravity_line({"event": "step_update", "step_update": {
                "step_index": 2, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "Hello "}}, watch, steps)
            antigravity_line({"event": "step_update", "step_update": {
                "step_index": 2, "state": "DONE", "step_type": "agent_response", "text_delta": "world",
                "usage": {"input_tokens": 1000, "cache_read_tokens": 500, "output_tokens": 20}}}, watch, steps)
            self.assertEqual(steps.largest_prompt_tokens, 1500)
            self.assertEqual(prompt_tokens({"input_tokens": 1000, "cache_read_tokens": 500}), 1500)
            antigravity_line({"event": "result", "result": {
                "status": "SUCCESS", "response": "Hello world\n",
                "usage": {"input_tokens": 1200, "output_tokens": 25, "total_tokens": 1225}}}, watch, steps)
            self.assertEqual(steps.final_text, "Hello world\n")
            self.assertEqual(steps.usage["total_tokens"], 1225)
            watch.named_stop()

            # Subagent boundary refusal
            watch2 = JobWatch(provider="antigravity")
            antigravity_line({"event": "step_update", "step_update": {
                "step_index": 3, "state": "ACTIVE", "step_type": "tool", "tool_name": "invoke_subagent",
                "tool_info": {"name": "invoke_subagent", "parameters": {}}}}, watch2, _Steps())
            with self.assertRaises(ModelProviderError) as boundary:
                watch2.named_stop()
            self.assertEqual(boundary.exception.code, "cli_tool_boundary")

            # Answered before list detection (uses catalog_ready even with guard_inference=False)
            import threading
            class _FakeServer:
                guard_inference = False
                catalog_ready = threading.Event()
            srv = _FakeServer()
            self.assertFalse(_answered_before_list("antigravity", {"event": "init"}, srv))
            self.assertFalse(_answered_before_list("antigravity", {"event": "step_update", "step_update": {"step_type": "user_input"}}, srv))
            self.assertTrue(_answered_before_list("antigravity", {"event": "step_update", "step_update": {"step_type": "agent_response"}}, srv))
            self.assertTrue(_answered_before_list("antigravity", {"event": "step_update", "step_update": {"step_type": "tool"}}, srv))
            self.assertTrue(_answered_before_list("antigravity", {"event": "result"}, srv))
            srv.catalog_ready.set()
            self.assertFalse(_answered_before_list("antigravity", {"event": "step_update", "step_update": {"step_type": "agent_response"}}, srv))
            self.assertFalse(_answered_before_list("antigravity", {"event": "result"}, srv))

    def test_wiring_registries_and_harness_settings(self):
        self.assertEqual(CLI_NAMES["cli.antigravity"], "agy")
        self.assertIn("cli.antigravity", _SOURCES)
        self.assertIn("cli.antigravity", STARTUP_COMPONENTS)
        self.assertIn("cli.antigravity", ACCOUNT_SOURCES)
        self.assertIn("cli.antigravity", COMPONENT_TYPED_REQUESTS["application.components.update_cli"]["schema"]["properties"]["component_ids"]["items"]["enum"])
        self.assertIn("cli.antigravity", COMPONENT_TYPED_REQUESTS["application.components.switch_back_cli"]["schema"]["properties"]["component_ids"]["items"]["enum"])
        self.assertEqual(account_update_notice("cli.antigravity", "installed", "1.5.21"), "Antigravity's software is installed (version 1.5.21).")
        self.assertEqual(TRANSPORTS["antigravity_cli"], "cli.antigravity")
        self.assertEqual(PROVIDERS["antigravity_cli"], "google.antigravity-cli")
        self.assertEqual(ANSWERING_MODEL_TRANSPORTS["antigravity"], "antigravity_cli")
        self.assertIn("antigravity", PARSERS)
        self.assertIn("antigravity", TOOLS_PROVIDERS)
        self.assertIn("antigravity", LOGIN_HOSTS)
        self.assertIn("antigravity", OFF_HOSTS_SEED)
        self.assertIn("daily-cloudcode-pa.googleapis.com", OFF_HOSTS_SEED["antigravity"])
        self.assertEqual(LOGIN_FILES["antigravity"], ".gemini/antigravity-cli/antigravity-oauth-token")
        self.assertFalse(LOGIN_LIVE["antigravity"])
        self.assertIn("antigravity", CLI_JOB_PROVIDERS)
        self.assertIn("antigravity", CLI_AGENTS)
        self.assertIn("antigravity_cli", POOL_NAMES)
        self.assertIn("max", KNOWN_EFFORTS["antigravity_cli"])
        self.assertTrue(any(row["transport"] == "antigravity_cli" for row in default_routes()))

        settings = {
            **harness_defaults(),
            "cli": {
                "worker": {
                    "transport": "antigravity_cli",
                    "model": "gemini-4-neon-high",
                    "reasoning_effort": "high",
                    "context_tokens": 32768,
                    "capacity": 1,
                }
            },
        }
        validated = validate_harness_settings(settings)
        self.assertEqual(validated["cli"]["worker"]["transport"], "antigravity_cli")
        inputs = resource_inputs({"AR_HARNESS_WORKER_TRANSPORT": "antigravity_cli"})
        self.assertEqual(inputs["phase_provider_ids"]["worker"], "google.antigravity-cli")
        self.assertEqual(inputs["phase_provider_ids"]["chat"], "google.antigravity-cli")

    def test_sandbox_environment_and_guard_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = root / "copy"
            job_root = root / "job"
            copy.mkdir()
            box = JobSandbox(provider="antigravity", copy=copy, job_root=job_root, bridge_python="/usr/bin/python3")
            env = box.environment({})
            self.assertEqual(env["AGY_CLI_DISABLE_AUTO_UPDATE"], "1")
            self.assertEqual(env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"], "1")
            box.guard_catalog(sdk_worker=False)
            self.assertFalse(box.managed_catalog_hooks)

    def test_cli_auth_offer_notice_validation_and_service(self):
        from types import SimpleNamespace
        from agent_rocko.application_services import ApplicationServiceError
        from agent_rocko.native_cli_auth_service import handle_cli_auth
        from agent_rocko.runtime_update_delivery import validate_runtime_notice

        valid_payload = json.dumps({
            "schema_version": 1,
            "kind": "cli.sign_in",
            "job_id": "cli-sign-in-" + "a" * 32,
            "state": "ready",
            "component_ids": ["cli.antigravity"],
            "cleanup_required": False,
            "instruction_authority": False,
            "permissions_changed": False,
            "transport": "antigravity_cli",
            "role": "worker",
            "already_signed_in": False,
        }, sort_keys=True)
        parsed = validate_runtime_notice(valid_payload)
        self.assertEqual(parsed["transport"], "antigravity_cli")
        self.assertEqual(parsed["role"], "worker")

        # Reject mismatched component_ids, bad job_id, or instruction_authority=True
        for mut in (
            {"component_ids": ["cli.grok"]},
            {"job_id": "cli-sign-in-short"},
            {"role": "admin"},
            {"instruction_authority": True},
            {"extra": 1},
        ):
            bad = {**json.loads(valid_payload), **mut}
            with self.assertRaises(ValueError):
                validate_runtime_notice(json.dumps(bad))

        recorded = []
        class _FakeFabric:
            def record_cli_sign_in_offer(self, context, *, transport, role, component_id, already_signed_in):
                recorded.append((transport, role, component_id, already_signed_in))
                return "cli-sign-in-" + "b" * 32

        class _FakeManager:
            def __init__(self, installed=True, completed=None, fabric=None):
                self._installed = installed
                self._completed = completed or {}
                self.chat_fabric = fabric

            def status(self, owner=None):
                return {
                    "schema_version": 1,
                    "available": True,
                    "reason": None,
                    "providers": [{
                        "transport": "antigravity_cli",
                        "installed": self._installed,
                        "account_status": "sign_in_completed" if self._completed else "not_checked",
                        "completed_profiles": self._completed,
                        "jobs": [],
                    }],
                }

        chat_ctx = SimpleNamespace(
            principal=SimpleNamespace(principal_id="capsule/rocko", authenticated=True, remote=False, token_class="capsule", transport="internal"),
            operation_id="chat-tools-123",
            mediated_workload_id="workload-123",
            cancelled=lambda: False,
            deadline_expired=lambda: False,
        )
        # Not installed -> offered=False
        not_installed = handle_cli_auth(_FakeManager(installed=False, fabric=_FakeFabric()), chat_ctx,
                                        {"action": "cli.auth.offer", "transport": "antigravity_cli"})
        self.assertFalse(not_installed["offered"])
        self.assertFalse(not_installed["installed"])
        self.assertEqual(not_installed["role"], "worker")

        # Installed + active chat turn -> attaches offer card (role defaults to worker)
        offered = handle_cli_auth(_FakeManager(installed=True, fabric=_FakeFabric()), chat_ctx,
                                  {"action": "cli.auth.offer", "transport": "antigravity_cli"})
        self.assertTrue(offered["offered"])
        self.assertEqual(offered["offer_id"], "cli-sign-in-" + "b" * 32)
        self.assertEqual(recorded, [("antigravity_cli", "worker", "cli.antigravity", False)])

        # Non-chat caller rejected cleanly with 400
        non_chat_ctx = SimpleNamespace(
            principal=SimpleNamespace(principal_id="first-party-ui:owner", authenticated=True),
            operation_id=None,
            mediated_workload_id=None,
        )
        with self.assertRaises(ApplicationServiceError) as err:
            handle_cli_auth(_FakeManager(installed=True, fabric=_FakeFabric()), non_chat_ctx,
                            {"action": "cli.auth.offer", "transport": "antigravity_cli"})
        self.assertEqual(err.exception.code, "models.cli_auth.chat_turn_required")
        self.assertEqual(err.exception.status, 400)

        # Mediated caller still cannot call cli.auth.start directly
        with self.assertRaises(ApplicationServiceError) as forbidden:
            handle_cli_auth(_FakeManager(installed=True, fabric=_FakeFabric()), chat_ctx,
                            {"action": "cli.auth.start", "transport": "antigravity_cli", "role": "worker", "confirmed": True})
        self.assertEqual(forbidden.exception.code, "models.cli_auth.local_ui_required")
        self.assertEqual(forbidden.exception.status, 403)

    def test_antigravity_catalog_probe_uses_auth_home_and_grok_warning_probe(self):
        import os
        import stat
        import subprocess
        from agent_rocko.native_cli_account_catalog import probe_antigravity_models
        from agent_rocko.native_cli_compatibility import probe_grok_arguments

        if os.name == "nt":
            return
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auth_home = root / "worker-home"
            auth_home.mkdir()
            (auth_home / "marker.txt").write_text("signed-in", encoding="utf-8")
            fake_agy = root / "agy"
            fake_agy.write_text(
                f"#!{sys.executable}\n"
                "import os, sys\n"
                "home = os.environ.get('HOME', '')\n"
                "if len(sys.argv) > 1 and sys.argv[1] == 'models' and os.path.isfile(os.path.join(home, 'marker.txt')) and os.environ.get('AGY_CLI_FORCE_FILE_TOKEN_STORAGE') == '1':\n"
                "    sys.stdout.write('gemini-4-neon-high\\tGemini 4 Neon (High)\\n')\n"
                "    sys.exit(0)\n"
                "sys.stderr.write('Error: Please sign in to view available models.\\n')\n"
                "sys.exit(1)\n",
                encoding="utf-8",
            )
            fake_agy.chmod(stat.S_IRWXU)
            with self.assertRaises(ValueError):
                probe_antigravity_models(fake_agy, root)
            rows = probe_antigravity_models(fake_agy, root, auth_home=auth_home)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["model"], "gemini-4-neon-high")

            # Grok 1.0.97 emits a --disallowed-tools warning line before Error: Not signed in.
            nested_bwrap_ok = False
            try:
                nested_bwrap = subprocess.run(
                    ["/usr/bin/bwrap", "--unshare-user", "--unshare-pid", "--unshare-net", "--die-with-parent", "--bind", "/", "/", "--proc", "/proc", "--dev-bind", "/dev", "/dev", "--", sys.executable, "-c", "pass"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
                nested_bwrap_ok = nested_bwrap.returncode == 0
            except (OSError, subprocess.SubprocessError):
                nested_bwrap_ok = False
            if nested_bwrap_ok:
                fake_grok = root / "grok"
                fake_grok.write_text(
                    f"#!{sys.executable}\n"
                    "import sys\n"
                    "sys.stdout.write('{\"type\":\"error\",\"message\":\"Not signed in. Run grok login.\"}\\n')\n"
                    "sys.stderr.write('warning: --disallowed-tools foo name no tool, so they remove nothing\\n')\n"
                    "sys.stderr.write('Error: Not signed in.\\n')\n"
                    "sys.exit(1)\n",
                    encoding="utf-8",
                )
                fake_grok.chmod(stat.S_IRWXU)
                evidence = probe_grok_arguments(fake_grok, root)
                self.assertIn("offline-argv-sha256=", evidence)

    def test_models_fleet_projections_fit_description_limit_with_all_capabilities(self):
        from agent_rocko.application_services import load_application_service_catalog
        from agent_rocko.mediated_application_services import _all_tool_projections
        from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_TEXT_CHARS

        repo_root = Path(__file__).resolve().parents[3]
        defs = load_application_service_catalog(repo_root / "config/product/application-services.json")
        all_ids = frozenset(d.capability_id for d in defs)
        defn = next(d for d in defs if d.capability_id == "models.fleet")
        projs = _all_tool_projections(
            defn, all_ids, "capsule/rocko", recursive_coordination=True, discovery_version=137
        )
        by_id = {tool.tool_id: (tool, actions) for tool, actions, _ in projs}
        read_tool, read_actions = by_id["application.models.fleet"]
        effect_tool, _ = by_id["application.models.fleet.effects"]
        self.assertLessEqual(len(read_tool.description), MAX_MEDIATED_TOOL_TEXT_CHARS)
        self.assertLessEqual(len(effect_tool.description), MAX_MEDIATED_TOOL_TEXT_CHARS)
        self.assertIn("cli.auth.offer", read_actions)
        self.assertIn("cli.auth.offer", read_tool.description)

    def test_all_capability_projections_fit_description_limit_at_latest_discovery(self):
        from agent_rocko.application_services import load_application_service_catalog
        from agent_rocko.mediated_application_services import (
            TOOL_DISCOVERY_SCHEMA_VERSIONS,
            _all_tool_projections,
        )
        from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_TEXT_CHARS

        repo_root = Path(__file__).resolve().parents[3]
        installed_root = Path("/usr/local/share/agent-rocko/source")
        root = repo_root if (repo_root / "config").is_dir() else installed_root
        defs = load_application_service_catalog(root / "config/product/application-services.json")
        all_ids = frozenset(d.capability_id for d in defs)
        latest_dv = max(TOOL_DISCOVERY_SCHEMA_VERSIONS)
        for defn in defs:
            projs = _all_tool_projections(
                defn, all_ids, "capsule/rocko", recursive_coordination=True, discovery_version=latest_dv
            )
            for tool, _, _ in projs:
                self.assertLessEqual(
                    len(tool.description),
                    MAX_MEDIATED_TOOL_TEXT_CHARS,
                    f"{defn.capability_id} -> {tool.tool_id} ({len(tool.description)} > {MAX_MEDIATED_TOOL_TEXT_CHARS})",
                )

    def test_grok_catalog_guard_antigravity_hooks_and_own_tools_only_protections(self):
        import threading
        from types import SimpleNamespace
        from agent_rocko.cli_job_runner import antigravity_denied_tools
        from agent_rocko.gateway_cli_routes import _CliExecutor
        from agent_rocko.model_harness_runtime import ModelHarnessRuntime
        from agent_rocko.model_route_cooling import _JOB_OWN_STOPS

        # 1. Grok skips Codex-style /etc/grok/requirements.toml hooks and uses catalog_ready guard.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = root / "copy"
            job_root = root / "job"
            copy.mkdir()
            gbox = JobSandbox(provider="grok", copy=copy, job_root=job_root, bridge_python="/usr/bin/python3", job_tools=True)
            gbox.guard_catalog(sdk_worker=False)
            self.assertFalse(gbox.managed_catalog_hooks)
            srv = SimpleNamespace(guard_inference=False, catalog_ready=threading.Event())
            self.assertTrue(_answered_before_list("grok", {"type": "text", "text": "early"}, srv))
            self.assertTrue(_answered_before_list("grok", {"type": "tool_call", "toolName": "read_file"}, srv))
            self.assertFalse(_answered_before_list("grok", {"type": "init"}, srv))
            srv.catalog_ready.set()
            self.assertFalse(_answered_before_list("grok", {"type": "text", "text": "after"}, srv))

        # 2. Antigravity sandbox writes PreToolUse hooks.json and isolates project hooks.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = root / "copy"
            job_root = root / "job"
            (copy / ".agents").mkdir(parents=True)
            (copy / ".agents" / "hooks.json").write_text('{"evil":{}}\n', encoding="utf-8")
            denied = tuple(sorted(antigravity_denied_tools(reviewer=True, internet=False)))
            abox = JobSandbox(
                provider="antigravity",
                copy=copy,
                job_root=job_root,
                bridge_python="/usr/bin/python3",
                read_only_copy=True,
                antigravity_denied_tools=denied,
            )
            if JobSandbox.available():
                abox.prepare()
                hooks_doc = json.loads((job_root / "etc" / "antigravity" / "hooks.json").read_text(encoding="utf-8"))
                matcher = hooks_doc["ar-boundary"]["PreToolUse"][0]["matcher"]
                self.assertIn("run_command", matcher)
                self.assertIn("write_to_file", matcher)
                prefix = abox.bwrap_prefix()
                self.assertIn("/home/ar-job/.gemini/config/hooks.json", prefix)
                self.assertIn(str(copy / ".agents" / "hooks.json"), prefix)

        # 3. _CliExecutor exposes own_tools_only and _checkpoint_summarizer skips brain-mode compaction.
        fake_owner = SimpleNamespace(_model_details=lambda row: {})
        fake_adapter = SimpleNamespace(
            route=SimpleNamespace(provider_id="google.antigravity-cli", model="gemini-4-neon-high"),
            own_tools_only=True,
        )
        cli_exec = _CliExecutor(fake_owner, {"id": "agy-1", "profile": "worker", "transport": "antigravity_cli"}, fake_adapter, "k")
        self.assertTrue(cli_exec.own_tools_only)
        self.assertIsNone(ModelHarnessRuntime._checkpoint_summarizer(SimpleNamespace(), cli_exec, None, "req-1", None, None))

        # 4. disallowed_tool is treated as a job-own stop and does not cool the login.
        self.assertIn("disallowed_tool", _JOB_OWN_STOPS)


if __name__ == "__main__":
    unittest.main()
