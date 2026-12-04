"""Connection intake blocks fold into a closed note only for the exact producer format."""

import json
from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


PACKAGE = Path(__file__).resolve().parents[1]
UI = PACKAGE / "ui"
PREFIX = ("\n\n[Connection intake: keys saved in the encrypted vault before model dispatch. "
          "Use these credential references, never ask for the key again: ")
TERMINATOR = (". Check the connection with endpoints.check before saving it or claiming readiness. "
              "Use its verified model; on failure follow its diagnosis and official docs instead of guessing. "
              "Save only the connections requested and preserve the current main model unless asked. "
              "Account balance is unknown until verified.]")
UNAVAILABLE = "\nUnavailable providers (not imported): "

SCRIPT = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
const {PREFIX, TERMINATOR, UNAVAILABLE} = CONSTANTS;
class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.attributes = {}; this.className = ""; }
  set textContent(value) { this.children = []; this.text = String(value); }
  get textContent() { return (this.text ?? "") + this.children.map(x => x.textContent).join(""); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.text = ""; this.children = items; }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  set innerHTML(value) { throw Error("HTML interpretation forbidden"); }
}
const element = (tag, cls = "", content) => {
  const result = new Node(tag); result.className = cls;
  if (content !== undefined) result.textContent = content;
  return result;
};
const app = readFileSync("app.js", "utf8");
const start = app.indexOf("function conversationMessage(");
const end = app.indexOf("function conversationTurn(", start);
assert.ok(start >= 0 && end > start);
const markdownCalls = [];
const conversationMessage = runInNewContext(app.slice(start, end) + "\nconversationMessage", {
  element, decorateAvatar() {}, navigate() {},
  renderChatMarkdown(node, text) { markdownCalls.push(text); },
  renderChatArtifactActions() { return null; },
});
const render = (role, text) => {
  const message = conversationMessage(role, text, "metadata");
  const body = message.children.find(x => x.className === "conversation-message-body");
  return {body, classes: body.children.map(x => x.className)};
};
const unchanged = (role, text, label) => {
  const {body, classes} = render(role, text);
  assert.deepEqual(classes, ["conversation-message-content", "conversation-message-meta"], label);
  assert.equal(body.children[0].textContent, text, label);
};
const folded = (text, visible, intake, label) => {
  const {body, classes} = render("user", text);
  assert.deepEqual(classes,
    ["conversation-message-content", "conversation-intake-note", "conversation-message-meta"], label);
  assert.equal(body.children[0].textContent, visible, label);
  const note = body.children[1];
  assert.equal(note.tagName, "details", label);
  assert.equal(note.open, undefined, label + ": note must start closed");
  assert.equal(note.attributes.open, undefined, label);
  assert.deepEqual(note.children.map(x => x.tagName), ["summary", "pre"], label);
  assert.equal(note.children[0].textContent, "Connection intake details (saved in encrypted vault)");
  assert.equal(note.children[1].className, "history-message");
  assert.equal(note.children[1].textContent, intake, label);
};
const creds = JSON.stringify([{provider_id: "openai", endpoint: "https://api.openai.com/v1",
                               credential_ref: "credential:openai-1"}]);
const block = PREFIX + creds + TERMINATOR;
const unavailable = UNAVAILABLE + JSON.stringify(["grok", "zai"]);

// (a) basic fold and empty/whitespace fallback.
folded("Connect OpenAI please." + block, "Connect OpenAI please.", block.slice(2), "basic");
folded("Connect [docs] here." + block, "Connect [docs] here.", block.slice(2), "brackets before block");
for (const before of ["", "   ", "\n\t "]) {
  folded(before + block, "Connection keys saved in the encrypted vault.", block.slice(2), "fallback");
}
folded("Use key." + PREFIX + "[]" + TERMINATOR, "Use key.", (PREFIX + "[]" + TERMINATOR).slice(2), "empty array");
// (b) optional unavailable providers line.
folded("Hi" + block + unavailable, "Hi", (block + unavailable).slice(2), "unavailable");
// (c) assistant text is never folded.
markdownCalls.length = 0;
unchanged("assistant", "Done." + block, "assistant");
assert.deepEqual(markdownCalls, ["Done." + block]);
// (d) look-alike or damaged blocks render unchanged.
const rejected = {
  normal: "Just a normal message with [brackets].",
  midSentence: "Text" + block + " and then more words",
  trailingAfterBracket: "Text" + block + " extra]",
  seeDocs: "Text" + block + " See [the docs]",
  seeDocsBeforeUnavailable: "Text" + block + " See [the docs]" + unavailable,
  repeatedTerminator: "Text" + block + TERMINATOR,
  repeatedTerminatorExtra: "Text" + block + " extra " + TERMINATOR,
  invalidJson: "Text" + PREFIX + "[{oops]" + TERMINATOR,
  objectJson: "Text" + PREFIX + "{\"a\":1}" + TERMINATOR,
  bracketNonArray: "Text" + PREFIX + "[1]x[2]" + TERMINATOR,
  noTerminator: "Text" + PREFIX + creds,
  carriageReturn: "Text" + PREFIX + creds + "\r" + TERMINATOR,
  extraNewlineAfterUnavailable: "Text" + block + unavailable + "\n",
  textAfterUnavailable: "Text" + block + unavailable + " more",
  unavailableNotArray: "Text" + block + UNAVAILABLE + "{\"a\":1}",
  unavailableInvalid: "Text" + block + UNAVAILABLE + "[oops]",
  otherSecondLine: "Text" + block + "\nSomething else: []",
  secondLineAfterTerminatorNoNewline: "Text" + block + UNAVAILABLE.slice(1) + "[]",
};
for (const [label, text] of Object.entries(rejected)) unchanged("user", text, label);
// Earlier fake marker plus a real trailing block: only the last block folds.
const fake = "Intro" + PREFIX + "not json here";
folded(fake + block, fake, block.slice(2), "lastIndexOf");
// Real-looking block followed by a damaged last block stays unchanged.
unchanged("user", "Intro" + block + PREFIX + "[oops" + TERMINATOR, "damaged last block");
"""


class ConnectionIntakeBubbleRenderTests(unittest.TestCase):
    def test_producer_format_matches_renderer_constants(self):
        producer = (PACKAGE / "endpoint_key_intake.py").read_text(encoding="utf-8")
        # The producer writes these literals with escaped newlines on single source lines.
        for text in (PREFIX, TERMINATOR, UNAVAILABLE):
            self.assertIn(text.replace("\n", "\\n"), producer)

    def test_node_check_app_js(self):
        result = subprocess.run(javascript_test_command() + ["--check", "app.js"], cwd=UI,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_conversation_message_intake_fold(self):
        script = SCRIPT.replace("CONSTANTS", json.dumps(
            {"PREFIX": PREFIX, "TERMINATOR": TERMINATOR, "UNAVAILABLE": UNAVAILABLE}))
        result = subprocess.run(javascript_test_command() + ["--input-type=module"], cwd=UI,
                                input=script, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])


def test_cli50_connection_intake_bubble_render():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ConnectionIntakeBubbleRenderTests)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    assert result.wasSuccessful(), result.failures + result.errors
