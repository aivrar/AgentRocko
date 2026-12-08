"""Exercise structured and legacy approval requests through the conversation card."""

import subprocess
from pathlib import Path
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


UI = Path(__file__).resolve().parents[1] / "ui"
SCRIPT = r"""
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import {personOnlySettingLines, personOnlySettingValues, permissionLevelLines}
  from "./conversation-client.js";
import {accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest}
  from "./connector-accounts.js";

const source = fs.readFileSync("app.js", "utf8").replaceAll("\r\n", "\n");
const start = source.indexOf("  const showApprovalReview =");
const end = source.indexOf("  const updateTranscript =", start);
assert(start >= 0 && end > start);
const card = source.slice(start, end);
assert(card.includes("let decodedPayload = null;") && card.includes("// setparity1:"));

function element(tag, cls, text) {
  return {tag, cls, text, children: [],
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = nodes; }};
}
function flatten(node) {
  return [node, ...node.children.flatMap(flatten)];
}
async function render(toolId, args, revision = 3) {
  const review = {invocation: {toolId, arguments: args, selectedSkillIds: []}};
  const approvalDetails = element("div");
  const context = {review, approvalReview: review, approvalDetails, element,
    personOnlySettingLines, personOnlySettingValues, permissionLevelLines,
    accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest,
    capsule: null,
    applicationClient: {invoke: async () => ({harness: {saved: {revision, settings: {}}}})},
    STORAGE_APPLY_TOOL: "storage", clearApprovalTimer() {}, updateApprovalDeadline() {},
    approvalSubmitting: false, approvalConfirm: {}, reviewApproval: {}, approvalConfirmLabel: {},
    approve: {}, decline: {}};
  vm.runInNewContext(card + "\nshowApprovalReview(review);", context);
  await new Promise(resolve => setImmediate(resolve));
  return flatten(approvalDetails);
}
const settings = {safety_self_install: true, orchestrator_level_default: "ask"};
const payload = {action: "endpoints.harness_save", expected_revision: 3, settings};
const fleet = "application.models.fleet.effects";
const title = nodes => nodes.find(node => node.cls === "approval-tool-name").text;
for (const args of [{payload}, {payload_json: JSON.stringify(payload)}]) {
  for (const revision of [3, 4]) {
    const nodes = await render(fleet, args, revision);
    assert.equal(title(nodes), "Save settings");
    assert(nodes.some(n => n.text === "Request details"));
    assert(nodes.some(n => n.tag === "details" &&
      n.children.some(c => c.tag === "summary" && c.text === "Exact arguments")));
    const expected = revision === 3
      ? [...personOnlySettingLines({}, settings), ...permissionLevelLines({}, settings)]
      : personOnlySettingValues(settings);
    for (const line of expected) assert(nodes.some(n => n.tag === "li" && n.text === line));
    if (revision === 4) assert(nodes.some(n => n.text?.includes("now at revision 4")));
  }
}
assert.equal(title(await render("application.self_build.manage.effects",
  {payload: {action: "prepare"}})), "Prepare candidate");
let nested = {};
for (let i = 0; i < 100; i++) nested = {child: nested};
for (const args of [{payload: []}, {payload: {...payload, n: 9007199254740993}},
                    {payload: {...payload, nested}}, {payload_json: "{", payload}]) {
  const nodes = await render(fleet, args);
  assert.equal(title(nodes), fleet);
  assert(nodes.some(n => n.tag === "strong" && n.text === "Exact arguments"));
  assert(!nodes.some(n => n.text === "Request details"));
}
"""


def test_approval_card_payload_object():
    node = javascript_test_command()
    for args, script in [(["--check", "app.js"], None),
                         (["--input-type=module"], SCRIPT)]:
        result = subprocess.run(node + args, cwd=UI, input=script, text=True,
                                capture_output=True, timeout=30)
        unittest.TestCase().assertEqual(result.returncode, 0, result.stderr)
