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
        self.assertEqual(LOGIN_FILES["antigravity"], ".gemini/antigravity-cli/auth.json")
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


if __name__ == "__main__":
    unittest.main()
