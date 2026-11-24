"""approve1 on the page: the card's Decline posts the exact reviewed call as "decline" (no reason field: the server's
reason is "declined") and then takes the same resume as Approve; a refusal is read back from the call's status; a new
message is allowed while a card waits. The shipped client under Node; the card's button by its own wiring."""
from pathlib import Path
import shutil
import subprocess

import pytest

UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui"

SCRIPT = """
  import assert from 'node:assert/strict';
  const { ConversationClient } = await import(process.argv[1]);
  const posts = [];
  let declineAnswer = null;
  let statusAnswer = null;
  const invocation = { invocationId: 'inv-1' };
  const applicationClient = {
    async invoke(path, options) {
      if (options?.method === 'POST') {
        posts.push(options.body);
        if (options.body.action === 'decline') {
          if (declineAnswer instanceof Error) throw declineAnswer;
          return declineAnswer;
        }
        if (options.body.action === 'status') return statusAnswer;
      }
      throw new Error('unexpected call ' + path);
    },
    stream() { throw new Error('no stream in this test'); },
  };
  const client = new ConversationClient({ applicationClient,
    orchestratorClient: { resolveCapsule: async (id) => ({ capsuleId: id, sessionId: 'session-' + id,
      status: 'active', capsuleKind: 'master_orchestrator' }) },
    setTimeoutImpl: () => ({}), clearTimeoutImpl: () => {} });
  const sha = 'b'.repeat(64);
  const handle = {
    phase: 'waiting_approval', hydrated: true, activeTurn: null, epoch: 1, error: null,
    capsule: { capsuleId: 'rocko', sessionId: 'session-rocko', status: 'active' },
    turns: [{ requestId: 'r-1', status: 'waiting_approval', pause: { pauseId: 'inv-1' } }],
  };
  client._ensureLive = () => {};
  client._resolveHandle = (h) => h;
  client._suspendActivity = () => () => {};
  client._publish = () => {};
  client.pendingApproval = async () => ({ requestId: 'r-1', invocation, invocationSha256: sha, alreadyApproved: false });
  const resumed = [];
  client._resumeApprovedTurn = async (selected, turn, epoch) => { resumed.push([turn.requestId, epoch]); return 'resumed'; };
  const receipt = { status: 'failed', error_code: 'approval_declined', decision: 'deny' };

  // 1. Decline: one POST of the exact reviewed call, with no reason field (the server's reason is "declined").
  declineAnswer = new Error('network');
  statusAnswer = { state: 'failed', receipt, pending: null };
  await client.decline(handle, { invocationId: 'inv-1', expectedInvocationSha256: sha });
  assert.deepEqual(posts[0], { action: 'decline', capsule_id: 'rocko', request_id: 'r-1', invocation_id: 'inv-1',
                               expected_invocation_sha256: sha });
  assert.equal(Object.hasOwn(posts[0], 'reason'), false);

  // 2. An answer that fails, with the status showing the call declined: the decline stands and the turn resumes.
  posts.length = 0; resumed.length = 0;
  declineAnswer = new Error('network');
  statusAnswer = { state: 'failed', receipt, pending: null };
  handle.phase = 'waiting_approval';
  assert.equal(await client.decline(handle, { invocationId: 'inv-1', expectedInvocationSha256: sha }), 'resumed');
  assert.deepEqual(posts.map((body) => body.action), ['decline', 'status']);
  assert.deepEqual(resumed, [['r-1', 1]]);

  // 3. An answer that fails with the card still waiting: no resume, the card shows again.
  posts.length = 0; resumed.length = 0;
  statusAnswer = { state: 'approval_required', receipt: null, pending: {} };
  handle.phase = 'waiting_approval';
  await assert.rejects(client.decline(handle, { invocationId: 'inv-1', expectedInvocationSha256: sha }), /network/);
  assert.equal(handle.phase, 'waiting_approval');
  assert.deepEqual(resumed, []);

  // 4. A card already approved is not declined; nothing is posted.
  posts.length = 0;
  client.pendingApproval = async () => ({ requestId: 'r-1', invocation, invocationSha256: sha, alreadyApproved: true });
  await assert.rejects(client.decline(handle, { invocationId: 'inv-1', expectedInvocationSha256: sha }),
    /already approved/);
  assert.deepEqual(posts, []);

"""


def _node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped UI client")
    return node


def test_the_client_declines_the_reviewed_call_then_resumes_as_after_approve():
    result = subprocess.run([_node(), "--input-type=module", "--eval", SCRIPT,
                             (UI / "conversation-client.js").as_uri()],
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_a_send_is_allowed_while_a_card_waits_and_never_while_a_turn_runs():
    client = (UI / "conversation-client.js").read_text(encoding="utf-8")
    assert '(handle.phase === "ready" || (handle.phase === "waiting_approval" && handle.activeTurn === null)) &&' in client
    assert 'const replacesCard = selected.phase === "waiting_approval" && selected.activeTurn === null;' in client
    assert 'if ((selected.phase !== "ready" && !replacesCard) || !selected.hydrated' in client


def test_the_card_has_decline_beside_approve_wired_to_the_client():
    page = (UI / "app.js").read_text(encoding="utf-8")
    assert 'approvalActions.append(approve, decline);' in page
    click = page.index('decline.addEventListener("click", () => {')
    handler = page[click:click + 1400]
    assert "conversationClient.decline(handle, {" in handler
    assert "invocationId: approvalReview.invocation.invocationId," in handler
    assert "expectedInvocationSha256: approvalReview.invocationSha256" in handler
    assert "!cardOpen(latest)) return;" in handler  # 5b: a paused card, or one held in a running turn
    assert "approvalReview.alreadyApproved === true" in handler
    review = page.index("    approvalConfirmLabel.hidden = false;\n    approve.hidden = false;")
    assert "decline.hidden = false;" in page[review:review + 300]


def test_the_setting_shows_on_the_settings_page():
    page = (UI / "endpoint-settings.js").read_text(encoding="utf-8")
    assert '"Minutes an approval card waits for an answer", "number",' in page
    assert 'harnessDraft.chat_approval_answer_minutes = Number(value);' in page
    assert 'answerMinutes.min = "1"; answerMinutes.max = "1440";' in page
