"""Regressions for queued mid-turn steering prompts in ConversationClient and app.js."""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

from agent_rocko.javascript_runtime import javascript_test_command


UI_DIR = Path(__file__).resolve().parents[1] / "ui"
CLIENT_JS = UI_DIR / "conversation-client.js"
APP_JS = UI_DIR / "app.js"

NODE_TEST_SCRIPT = r"""
import test from "node:test";
import assert from "node:assert/strict";
const { ConversationClient } = await import(UI_MODULE);

const H = (n) => n.toString(16).padStart(64, "0");
const SESSION = "session-main";
const RESULT_META = {
  observed_model: null,
  finish_reason: "stop",
  usage: null,
  latency_ms: 12,
  time_to_first_token_ms: 5,
  response_sha256: H(9),
};
const row = (id, seq, ns, status = "completed") => ({
  request_id: id,
  first_sequence: seq,
  last_sequence: seq + 1,
  submitted_at_ns: ns,
  status,
  user: { sequence: seq, occurred_at_ns: ns, content: `u-${id}` },
  assistant: status === "completed" ? { sequence: seq + 1, occurred_at_ns: ns + 1, content: `a-${id}` } : null,
  result: status === "completed" ? RESULT_META : null,
  pause: null,
  failure: null,
});

function createHarness() {
  const srv = { seq: 0, turns: [], act: [] };
  const posts = [];
  const gates = [];
  let n = 0;
  const client = new ConversationClient({
    requestIdFactory: () => `req-${++n}`,
    setTimeoutImpl: (fn, ms) => setTimeout(fn, Math.min(ms, 2)),
    clearTimeoutImpl: clearTimeout,
    orchestratorClient: {
      async resolveCapsule() {
        return { capsuleId: "main", sessionId: SESSION, capsuleKind: "master_orchestrator", status: "active" };
      },
    },
    applicationClient: {
      stream(path, options) {
        assert.equal(options.body.action, "send");
        posts.push(options.body.request_id);
        return new Promise((resolve) => {
          gates.push(() => resolve({
            result: {
              session_id: SESSION,
              request_id: options.body.request_id,
              status: "completed",
              result: { content: `reply-${options.body.request_id}` },
              context: null,
              replayed: false,
            },
          }));
        });
      },
      async invoke(path, options) {
        if (options?.body?.action === "cancel") {
          return {
            capsule_id: "main",
            session_id: SESSION,
            request_id: options.body.request_id,
            status: "cancelled",
            accepted: true,
          };
        }
        if (path.includes("action=transcript")) {
          return {
            schema_version: 1,
            capsule_id: "main",
            session_id: SESSION,
            stream_sequence: srv.seq,
            stream_head_sha256: srv.seq ? H(srv.seq) : null,
            turns: srv.turns,
            has_older: false,
            older_before_sequence: null,
            has_newer: false,
            newer_after_sequence: null,
          };
        }
        assert.match(path, /action=chat_work_activity/);
        srv.act.push(srv.seq);
        return {
          schema_version: 2,
          capsule_id: "main",
          session_id: SESSION,
          stream_sequence: srv.seq,
          active_requests: [],
          delegated_work: { state: "available", workflows: [] },
        };
      },
    },
  });
  const until = async (pred, msg) => {
    for (let i = 0; i < 1500 && !pred(); i += 1) {
      await new Promise((r) => setTimeout(r, 2));
    }
    assert.ok(pred(), msg);
  };
  return { client, srv, posts, gates, until };
}

test("queued follow-up waits for canonical parent proof and dispatches exactly once", async () => {
  const { client, srv, posts, gates, until } = createHarness();
  const h = await client.open("main");
  const owner = () => {};
  const st = () => client.state(h);
  client.subscribe(h, owner);
  client.watchActivity(h);
  await until(() => st().sendAllowed, "ready");

  // Undefined/null owner on a ready handle must NEVER fall through to ordinary send.
  for (const badOwner of [undefined, null, () => {}]) {
    await assert.rejects(client.queueFollowUp(h, badOwner, "nope"), { code: "conversation.busy" });
  }
  assert.deepEqual(posts, []);

  // Start parent turn; activityWatcher.checking becomes true, yet queueAllowed must stay true.
  void client.send(h, "parent");
  await until(() => posts.length === 1, "parent POST");
  assert.equal(st().phase, "streaming");
  assert.equal(h.activityWatcher.checking, true);
  assert.equal(st().queueAllowed, true);
  assert.equal(st().sendAllowed, false);

  const slot = await client.queueFollowUp(h, owner, "steer next");
  assert.equal(slot, "req-2");
  assert.equal(st().followUp.state, "queued");
  assert.equal(st().queueAllowed, false);
  await assert.rejects(client.queueFollowUp(h, owner, "second"), { code: "conversation.busy" });

  // Release parent stream WHILE canonical row is still withheld: follow-up MUST NOT dispatch yet.
  gates[0]();
  await until(() => st().phase === "unresolved", "parent unresolved without canonical row");
  await new Promise((r) => setTimeout(r, 25));
  assert.deepEqual(posts, ["req-1"]);
  assert.equal(st().followUp.state, "queued");

  // Publish canonical parent row -> refresh observes proof and dispatches follow-up exactly once.
  srv.turns.push(row("req-1", 1, 1000));
  srv.seq = 2;
  await client.refresh(h);
  await until(() => posts.length === 2, "follow-up POST after canonical proof");
  assert.deepEqual(posts, ["req-1", "req-2"]);
  assert.equal(st().followUp.state, "claimed");
  assert.throws(() => client.followUpAction(h, slot, "cancel"), { code: "conversation.follow_up_state" });

  // Provisional pause rows must NOT clear a claimed follow-up across repeated refreshes.
  gates[1]();
  await until(() => st().phase === "unresolved", "follow-up unresolved");
  h.turns.push({
    requestId: slot,
    firstSequence: 3,
    lastSequence: 3,
    submittedAtNs: 3,
    status: "waiting_approval",
    user: null,
    assistant: null,
    pause: { pauseId: "p1", reason: "approval" },
    provisional: true,
    pauseObservedAtMs: Date.now(),
  });
  for (let i = 0; i < 2; i += 1) {
    await client.refresh(h);
    assert.ok(h.turns.some((t) => t.provisional && t.requestId === slot));
    assert.equal(st().followUp.state, "claimed");
  }

  // Canonical completion clears the slot cleanly with matching sequence and head.
  srv.turns.push(row("req-2", 3, 2000));
  srv.seq = 4;
  await client.refresh(h);
  await until(() => st().followUp === null && !h.activityWatcher.checking && srv.act.at(-1) === 4, "settled");
  const finalState = st();
  assert.equal(finalState.streamSequence, srv.act.at(-1));
  assert.equal(finalState.streamHeadSha256, H(4));
  assert.deepEqual(finalState.turns.map((t) => [t.requestId, t.firstSequence, t.submittedAtNs]), [
    ["req-1", 1, 1000],
    ["req-2", 3, 2000],
  ]);
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(posts, ["req-1", "req-2"]);
  client.disposeAll();
});

test("suspended owner does not dispatch and Stop/cancel recover cleanly", async () => {
  const { client, srv, posts, gates, until } = createHarness();
  const h = await client.open("main");
  const owner = () => {};
  const st = () => client.state(h);
  client.subscribe(h, owner);
  client.watchActivity(h);
  await until(() => st().sendAllowed, "ready");

  let active = true;
  void client.send(h, "parent");
  await until(() => posts.length === 1, "parent POST");
  client.setIsolatedBuildDraft(h, 3);
  const slot = await client.queueFollowUp(h, owner, "queued prompt", [], {
    isOwnerActive: () => active,
  });
  assert.equal(st().followUp.slotId, slot);
  assert.equal(h.isolatedBuildDraft, null);

  // Cancel while queued restores one-shot option when unedited afterward.
  const recovered = client.followUpAction(h, slot, "cancel");
  assert.equal(recovered, "queued prompt");
  assert.equal(st().followUp, null);
  assert.equal(h.isolatedBuildDraft, 3);

  // Re-queue, then edit option afterward -> Stop recovers prompt without clobbering newer edit.
  const slot2 = await client.queueFollowUp(h, owner, "second queued", [], {
    isOwnerActive: () => active,
  });
  client.setIsolatedBuildDraft(h, 1);
  // Suspend prevents dispatch even after parent completes.
  active = false;
  srv.turns.push(row("req-1", 1, 1000));
  srv.seq = 2;
  gates[0]();
  await until(() => st().phase === "ready", "parent ready");
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(posts, ["req-1"]);
  assert.equal(st().followUp.slotId, slot2);
  assert.equal(st().followUp.state, "queued");

  // Cancel recovers prompt while keeping the newer isolatedBuildDraft=1.
  client.followUpAction(h, slot2, "cancel");
  assert.equal(st().followUp, null);
  assert.equal(h.isolatedBuildDraft, 1);
  client.disposeAll();
});

test("orphaned queued follow-up recovers when parent never reaches transcript and whitespace draft does not swallow recovery", async () => {
  const { client, srv, posts, gates, until } = createHarness();
  const h = await client.open("main");
  const owner = () => {};
  const st = () => client.state(h);
  client.subscribe(h, owner);
  client.watchActivity(h);
  await until(() => st().sendAllowed, "ready");

  // 1. Whitespace-only composer draft must NOT swallow a recovered queued prompt.
  void client.send(h, "parent-ws");
  await until(() => posts.length === 1, "parent-ws POST");
  const slotWs = await client.queueFollowUp(h, owner, "keep this steering prompt");
  client.setDraft(h, "   \n\t ");
  client.followUpAction(h, slotWs, "cancel");
  assert.equal(st().followUp, null);
  assert.equal(h.composerDraft, "keep this steering prompt");

  // 2. If parent fails before creating any canonical row and refresh settles to ready, queued slot recovers cleanly.
  client.setDraft(h, "");
  const slotOrphan = await client.queueFollowUp(h, owner, "orphaned follow-up");
  assert.equal(st().followUp.slotId, slotOrphan);
  // Seed an older completed turn so refresh sees a ready transcript WITHOUT req-1 (parent).
  srv.turns.push(row("req-older", 1, 500));
  srv.seq = 2;
  gates[0]();
  await until(() => st().phase === "unresolved", "unresolved after missing parent");
  assert.equal(st().followUp.state, "queued");
  await client.refresh(h);
  await until(() => st().phase === "ready" && st().followUp === null && st().sendAllowed, "orphaned slot recovered");
  assert.equal(h.composerDraft, "orphaned follow-up");
  assert.deepEqual(posts, ["req-1"]);
  client.disposeAll();
});
"""


class SteeringFollowUpQueueTests(unittest.TestCase):
    def test_client_follow_up_queue_behavior(self):
        script = f"const UI_MODULE = {json.dumps(CLIENT_JS.as_uri())};\n" + NODE_TEST_SCRIPT
        proc = subprocess.run(
            javascript_test_command() + ["--input-type=module"],
            input=script,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, (proc.stdout + "\n" + proc.stderr)[-4000:])

    def test_composer_admission_checkpoint_and_recovery_guards(self):
        src = APP_JS.read_text(encoding="utf-8")

        def cut(start: str, end: str) -> str:
            i = src.index(start)
            return src[i : src.index(end, i)]

        send_fn = cut("function sendPrompt(", 'composer.addEventListener("submit"')
        self.assertLess(send_fn.index("admitMode()"), send_fn.index("tokenVault.intercept("))
        self.assertLess(send_fn.index("tokenVault.intercept("), send_fn.index("const submittedBuildLimit ="))
        self.assertLess(send_fn.index("const submittedBuildLimit ="), send_fn.index("conversationClient.queueFollowUp("))
        self.assertLess(send_fn.index("tokenVault.intercept("), send_fn.index("const acceptedId ="))
        self.assertLess(send_fn.index("const acceptedId ="), send_fn.index('input.value = "";'))
        self.assertLess(send_fn.index("const acceptedId ="), send_fn.index("allowBuild.checked = false;"))
        self.assertIn("supersedeSlotId: supersede", send_fn)
        self.assertIn("isOwnerActive:", send_fn)

        panel_src = (UI_DIR / "execution-grant-panel.js").read_text(encoding="utf-8")
        self.assertIn("Standing autonomy failed:", panel_src)
        err_start = panel_src.index("Standing autonomy failed:")
        err_block = panel_src[err_start:panel_src.index("finally { busy = false;", err_start)]
        self.assertIn("panel.open = true;", err_block)

        new_chat = cut('newChat.addEventListener("click"', "actions.append(")
        self.assertLess(new_chat.index("checkpointPending = true"), new_chat.index('"hold")'))
        self.assertLess(new_chat.index('"hold")'), new_chat.index("await startNewChat("))
        self.assertIn("f1?.slotId === slotId", new_chat)
        self.assertIn('"ui.request_timeout"', new_chat)

        stop_fn = cut("// Stop returns this view's own message", "conversationClient.cancel(handle)")
        self.assertIn("applyRecovery(rec)", stop_fn)
        self.assertIn('send.textContent = mode === "queue" ? "Queue" : "Send";', src)


if __name__ == "__main__":
    unittest.main()
