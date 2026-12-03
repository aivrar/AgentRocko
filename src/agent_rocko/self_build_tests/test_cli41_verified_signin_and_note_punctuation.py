"""CLI41: sign-ins confirmed by a chat reply read as verified, and CLI status notes never print doubled periods."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from agent_rocko.cli_job_sandbox import LOGIN_FILES
from agent_rocko.javascript_runtime import javascript_test_command
from agent_rocko.native_cli_auth import NativeCliAuth, record_cli_reply

UI = Path(__file__).resolve().parent.parent / "ui"
SETUP_JS = UI / "setup-options.js"
PANEL_JS = UI / "server-access-panel.js"

WORKER_UNVERIFIED = "A sign-in was completed earlier; the first chat reply confirms it still works."
WORKER_VERIFIED = "Signed in and confirmed by a chat reply."
WORKER_FINISHED = "Sign-in finished. The first chat reply confirms the account."
REVIEW_UNVERIFIED = "A sign-in was completed earlier. It is used when this account reviews work."
REVIEW_VERIFIED = "Review sign-in confirmed. It is used when this account reviews work."
REVIEW_FINISHED = "Review sign-in finished. It is used when this account reviews work."
NOT_SIGNED_IN = "Sign in to Codex if you haven't already. Your first chat reply checks model access."

FAKE_DOM = r'''
class FakeNode {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.children = []; this.parentNode = null; this.attributes = {};
    this.listeners = {}; this.className = ""; this.ownText = ""; this.hidden = false; this.disabled = false;
    this.value = ""; this.dataset = {};
  }
  get textContent() { return this.ownText + this.children.map(child => child.textContent).join(""); }
  set textContent(value) { this.ownText = String(value ?? ""); for (const child of this.children) child.parentNode = null; this.children = []; }
  append(...nodes) {
    for (const node of nodes) {
      if (typeof node === "string") { this.ownText += node; continue; }
      if (node.parentNode) node.parentNode.children = node.parentNode.children.filter(child => child !== node);
      node.parentNode = this; this.children.push(node);
    }
  }
  replaceChildren(...nodes) { for (const child of this.children) child.parentNode = null; this.children = []; this.ownText = ""; this.append(...nodes); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); }
  removeEventListener(type, listener) { this.listeners[type] = (this.listeners[type] || []).filter(item => item !== listener); }
  dispatch(type) { for (const listener of this.listeners[type] || []) listener({ target: this, type }); }
  click() { this.dispatch("click"); }
  focus() {}
  querySelectorAll() { return []; }
}
const created = [];
const fakeDocument = {
  visibilityState: "visible",
  createElement(tag) { const node = new FakeNode(tag); created.push(node); return node; },
  addEventListener() {}, removeEventListener() {},
};
const settle = async () => { for (let i = 0; i < 6; i += 1) await new Promise(resolve => setTimeout(resolve, 0)); };
function walk(node, out = []) { out.push(node); for (const child of node.children) walk(child, out); return out; }
'''

SETUP_HARNESS = FAKE_DOM + r'''
import { pathToFileURL } from "node:url";
const { createSetupOptions } = await import(pathToFileURL(__SETUP_PATH__).href);
const scenarios = __SCENARIOS__;
const notes = [];
for (const scenario of scenarios) {
  created.length = 0;
  const container = fakeDocument.createElement("div");
  const snapshot = { available: true, cli_model_catalogs: {}, harness: { primary: null, saved: { settings: { cli: { worker: null }, lm_studio: null } } } };
  const job = { job_id: "cli-auth-0123456789abcdef", role: scenario.role, phase: "completed", started_at_ns: 1, updated_at_ns: 2,
    detail: "The official CLI completed sign-in.", sign_in_url: null, device_code: null, requires_code: false, seconds_remaining: 0, elapsed_seconds: 1 };
  const applicationClient = {
    async invoke(path, options = {}) {
      const action = options.body?.action;
      if (path === "/models/fleet" && action === "cli.auth.status") return JSON.parse(JSON.stringify(scenario.status));
      if (path === "/models/fleet" && action === "cli.auth.start") return { schema_version: 1, job };
      throw new Error("offline test client");
    },
  };
  const view = createSetupOptions({ container, documentRef: fakeDocument, applicationClient, makeIdentity: () => "test-id",
    getSnapshot: () => snapshot, refreshStatus: async () => {}, onBusy() {}, same: () => false, navigate() {},
    prepareChat: () => true, useLocalEndpoint() {} });
  try {
    view.setPath("cli");
    view.setSnapshot();
    await settle();
    const profile = created.find(node => node.getAttribute("aria-label") === "Sign-in profile");
    if (scenario.role !== "worker") { profile.value = scenario.role; profile.dispatch("change"); await settle(); }
    if (scenario.start) {
      const start = created.find(node => node.tagName === "BUTTON" && /^Sign in( again)?$/.test(node.textContent));
      start.click();
      await settle();
    }
    const code = created.find(node => node.getAttribute("aria-label") === "Sign-in authorization code");
    notes.push(code.parentNode.parentNode.children[0].textContent);
  } finally {
    view.dispose();
  }
}
console.log(JSON.stringify(notes));
'''

PANEL_HARNESS = FAKE_DOM + r'''
import { pathToFileURL } from "node:url";
globalThis.document = fakeDocument;
const { createServerAccessPanel } = await import(pathToFileURL(__PANEL_PATH__).href);
const status = __STATUS__;
const data = { local_url: "https://127.0.0.1:1", public_url: null, openai_base_url: "https://127.0.0.1:1/v1", state: "off",
  last_error: null, certificate_pem: null, port: 1, network_addresses: [], windows_forwarding_required: false,
  config: { enabled: false, listen_address: "", public_host: "" },
  cli: { routes: [], list_version: "v1", status, accounts: {}, reported_context: {}, configuration_error: null, automatic_note: null } };
const client = { async invoke(path) { if (path === "/server") return JSON.parse(JSON.stringify(data)); throw new Error("offline test client"); } };
let lines = [];
try {
  const { element } = createServerAccessPanel({ client, mode: "server" });
  await settle();
  lines = walk(element).filter(node => node.tagName === "P" && node.textContent.startsWith("model-route:cli/")).map(node => node.textContent);
} finally {
  globalThis.document = undefined;
}
console.log(JSON.stringify(lines));
'''

ROUTE_PREFIX = ("model-route:cli/r{n}: ready; 32768 working context tokens; 2/2 shared profile slots (automatic: 2); "
                "global provider limit 4; ")


def _clean_env():
    return {key: value for key, value in os.environ.items() if not key.startswith("AR_HARNESS_")}


def _provider(completed, verified=None):
    row = {"transport": "codex_cli", "installed": True, "account_status": "sign_in_completed" if completed else "not_checked",
           "completed_profiles": completed, "credential_profiles": [], "jobs": []}
    if verified is not None:
        row["verified_profiles"] = verified
    return {"schema_version": 1, "available": True, "reason": None, "providers": [row]}


class TestCli41VerifiedSignInAndNotePunctuation(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        env = mock.patch.dict(os.environ, _clean_env(), clear=True)
        env.start()
        self.addCleanup(env.stop)
        for target in ("_installed", "_available"):
            patcher = mock.patch.object(NativeCliAuth, target, return_value=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _home(self, role):
        return self.root / "harness/native-cli" / role / "home"

    def _login(self, role):
        return self._home(role) / LOGIN_FILES["codex"]

    def _sign_in_guided(self, roles):
        for role in roles:
            self._login(role).parent.mkdir(parents=True, exist_ok=True)
            self._login(role).write_text("cli41-test-not-a-real-token", encoding="utf-8")
        record = {role: {"completed_at_ns": 1_700_000_000_000_000_000, "verified": False} for role in roles}
        (self.root / "cli-sign-in.json").write_text(json.dumps({"codex_cli": record}), encoding="utf-8")

    def _reply(self, role):
        environment = {"HOME": str(self._home(role)), "CODEX_HOME": str(self._login(role).parent)}
        record_cli_reply(str(self.root), "codex_cli", environment, time.time_ns(), failed=False, signed_out=False)

    def _status(self):
        auth = NativeCliAuth(SimpleNamespace(state_root=str(self.root), resource_broker=object(),
                                             resource_configuration=object()))
        result = auth.status(None)
        return result, {row["transport"]: row for row in result["providers"]}

    def _node(self, script):
        result = subprocess.run(javascript_test_command() + ["--input-type=module"], input=script, text=True,
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-4000:])
        return json.loads(result.stdout.strip().splitlines()[-1])

    def _notes(self, scenarios):
        script = (SETUP_HARNESS.replace("__SETUP_PATH__", json.dumps(str(SETUP_JS)))
                  .replace("__SCENARIOS__", json.dumps(scenarios)))
        return self._node(script)

    def _panel_lines(self, status):
        script = (PANEL_HARNESS.replace("__PANEL_PATH__", json.dumps(str(PANEL_JS)))
                  .replace("__STATUS__", json.dumps(status)))
        return self._node(script)

    def test_ui_sources_parse(self):
        for path in (SETUP_JS, PANEL_JS):
            result = subprocess.run(javascript_test_command() + ["--check", str(path)], capture_output=True,
                                    text=True, timeout=60)
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-3000:])

    def test_status_reports_verified_profiles_and_keeps_numeric_completions(self):
        self._sign_in_guided(("worker", "reviewer"))
        _, rows = self._status()
        row = rows["codex_cli"]
        self.assertEqual(row.get("verified_profiles"), [])
        self.assertEqual(sorted(row["completed_profiles"]), ["reviewer", "worker"])
        for value in row["completed_profiles"].values():
            self.assertIs(type(value), int)
            self.assertEqual(value, 1_700_000_000_000)
        self._reply("reviewer")
        _, rows = self._status()
        self.assertEqual(rows["codex_cli"].get("verified_profiles"), ["reviewer"])
        self._reply("worker")
        _, rows = self._status()
        self.assertEqual(rows["codex_cli"].get("verified_profiles"), ["worker", "reviewer"])
        self.assertEqual(rows["codex_cli"]["completed_profiles"], {"worker": 1_700_000_000_000,
                                                                   "reviewer": 1_700_000_000_000})
        self.assertEqual(rows["grok_cli"].get("verified_profiles"), [])

    def test_missing_login_invalidates_completion_and_verification(self):
        self._sign_in_guided(("worker", "reviewer"))
        self._reply("worker")
        self._reply("reviewer")
        self._login("worker").unlink()
        _, rows = self._status()
        row = rows["codex_cli"]
        self.assertEqual(row["completed_profiles"], {"reviewer": 1_700_000_000_000})
        self.assertEqual(row.get("verified_profiles"), ["reviewer"])
        saved = json.loads((self.root / "cli-sign-in.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(saved["codex_cli"]), ["reviewer"])

    def test_setup_copy_follows_real_status_end_to_end(self):
        self._sign_in_guided(("worker", "reviewer"))
        unverified, _ = self._status()
        self._reply("worker")
        self._reply("reviewer")
        verified, _ = self._status()
        self._login("worker").unlink()
        invalidated, _ = self._status()
        notes = self._notes([
            {"status": unverified, "role": "worker", "start": False},
            {"status": unverified, "role": "reviewer", "start": False},
            {"status": verified, "role": "worker", "start": False},
            {"status": verified, "role": "reviewer", "start": False},
            {"status": invalidated, "role": "worker", "start": False},
            {"status": invalidated, "role": "reviewer", "start": False},
        ])
        self.assertEqual(notes, [WORKER_UNVERIFIED, REVIEW_UNVERIFIED, WORKER_VERIFIED, REVIEW_VERIFIED,
                                 NOT_SIGNED_IN, REVIEW_VERIFIED])

    def test_setup_copy_handles_object_legacy_orphan_and_finished_now(self):
        verified_status = _provider({"worker": 1_700_000_000_000, "reviewer": 1_700_000_000_000},
                                    ["worker", "reviewer"])
        notes = self._notes([
            {"status": _provider({"worker": {"completed_at_ns": 1, "verified": True}}), "role": "worker", "start": False},
            {"status": _provider({"reviewer": {"completed_at_ns": 1, "verified": True}}), "role": "reviewer",
             "start": False},
            {"status": _provider({"worker": {"completed_at_ns": 1, "verified": False}}), "role": "worker", "start": False},
            {"status": _provider({"worker": 1_700_000_000_000}), "role": "worker", "start": False},
            {"status": _provider({"reviewer": 1_700_000_000_000}), "role": "reviewer", "start": False},
            {"status": _provider({}, ["worker", "reviewer"]), "role": "worker", "start": False},
            {"status": _provider({}, ["worker", "reviewer"]), "role": "reviewer", "start": False},
            {"status": _provider({"worker": 1_700_000_000_000}, ["reviewer"]), "role": "worker", "start": False},
            {"status": verified_status, "role": "worker", "start": True},
            {"status": verified_status, "role": "reviewer", "start": True},
        ])
        self.assertEqual(notes, [WORKER_VERIFIED, REVIEW_VERIFIED, WORKER_UNVERIFIED, WORKER_UNVERIFIED,
                                 REVIEW_UNVERIFIED, NOT_SIGNED_IN, NOT_SIGNED_IN, WORKER_UNVERIFIED,
                                 WORKER_FINISHED, REVIEW_FINISHED])

    def test_status_notes_join_without_doubled_periods(self):
        base = {"state": "ready", "context_tokens": 32768, "available_capacity": 2, "capacity": 2,
                "automatic_capacity": 2, "global_resource_limit": 4, "account_access": "signed in"}
        cases = [
            ({"last_call": "Rate limited."}, "signed in; Rate limited."),
            ({"last_call": "Signed out. Sign in again."}, "signed in; Signed out. Sign in again."),
            ({"last_call": "Rate limited.", "list_note": "Model list is stale."},
             "signed in; Rate limited; Model list is stale."),
            ({"last_call": "Signed out. Sign in again.", "list_note": "Model list is stale."},
             "signed in; Signed out. Sign in again; Model list is stale."),
            ({"list_note": "Model list is stale."}, "signed in; Model list is stale."),
            ({"list_note": "Model list is stale.", "cli_tools": {"mode": "read_only", "reason": "sandboxed"}},
             "signed in; Model list is stale; tools: read_only (sandboxed)."),
            ({"held_note": "Held until the account is free.", "account_note": "Account is busy."},
             "signed in; Held until the account is free; Account is busy."),
            ({"account_access": "", "last_call": "", "list_note": " . ", "held_note": None, "account_note": "..."},
             "not checked yet."),
            ({"account_access": ".", "account_note": "Account is busy. "}, "not checked yet; Account is busy."),
        ]
        status = [{**base, **extra, "route_ref": f"model-route:cli/r{index}"} for index, (extra, _) in enumerate(cases)]
        lines = self._panel_lines(status)
        self.assertEqual(len(lines), len(cases))
        for index, ((_, tail), line) in enumerate(zip(cases, lines)):
            with self.subTest(index=index):
                self.assertEqual(line, ROUTE_PREFIX.format(n=index) + tail)
                self.assertNotIn("..", line)
                self.assertNotIn(".;", line)
                self.assertTrue(line.endswith(".") and not line.endswith(".."))


if __name__ == "__main__":
    unittest.main()
