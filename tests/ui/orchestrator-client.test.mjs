import assert from "node:assert/strict";
import test from "node:test";

import {
  OrchestratorClient,
  OrchestratorClientError,
  validateExternalIdentifier
} from "../../src/agent_rocko/ui/orchestrator-client.js";


class FakeApplicationClient {
  constructor(responses) {
    this.responses = responses;
    this.calls = [];
  }

  async invoke(path, options) {
    this.calls.push({ path, options });
    const url = new URL(path, "http://agent-rocko.local");
    const action = url.searchParams.get("action");
    return structuredClone(this.responses[action]);
  }
}

function executionFixture() {
  const artifact = { artifact_id: `sha256:${'a'.repeat(64)}`, sha256: 'a'.repeat(64), size_bytes: 100 };
  return {
    operation: { schema_version: 1, operation_id: 'run', owner_capsule_id: 'rocko', status: 'completed',
      workloads: [{ workload_id: 'review', owner_capsule_id: 'reviewer', state: 'completed', attempt: 1, failure_reason: null }] },
    outputs: { review: { operation_id: 'run', workload_id: 'review', capsule_id: 'reviewer', role: 'reviewer', artifact,
      review: { verdict: 'approved' } } },
    output_pages: { review: { operation_id: 'run', workload_id: 'review', artifact, offset: 0,
      content: 'Saved review', offset_unit: 'characters', next_offset: null, complete: true } }
  };
}

test('running execution accepts bounded verified receipts and rejects crossed task states', async () => {
  const fixture = executionFixture();
  fixture.operation.status = 'active';
  fixture.operation.workloads[0].state = 'running';
  fixture.outputs = {}; fixture.output_pages = {};
  fixture.partial_work = { raw_worker_content_included: false, omitted_receipts: 3, unverifiable_receipts: 0,
    tool_receipts: [{ workload_id: 'review', attempt: 1, tool_id: 'repository.search', status: 'succeeded',
      event_hash: 'a'.repeat(64), receipt_sha256: 'b'.repeat(64), content_sha256: 'c'.repeat(64) }] };
  const app = new FakeApplicationClient({ operation: fixture });
  const client = new OrchestratorClient(app);
  assert.deepEqual((await client.readExecution('rocko', 'run')).partial_work, fixture.partial_work);
  for (const state of ['ready', 'completed']) {
    fixture.operation.workloads[0].state = state;
    await assert.rejects(client.readExecution('rocko', 'run'));
  }
  fixture.operation.workloads[0].state = 'running';
  fixture.partial_work.tool_receipts = Array.from({ length: 9 }, () => fixture.partial_work.tool_receipts[0]);
  await assert.rejects(client.readExecution('rocko', 'run'));
});

test('execution inspector retains authorized reviews and rejects crossed or malformed evidence', async () => {
  const fixture = executionFixture();
  const transport = new FakeApplicationClient({ operation: fixture });
  const client = new OrchestratorClient(transport);
  const controller = new AbortController();
  const result = await client.readExecution('rocko', 'run', { signal: controller.signal });
  assert.equal(result.outputs.review.review.verdict, 'approved');
  assert.equal(result.output_pages.review.content, 'Saved review');
  assert.ok(Object.isFrozen(result.operation.workloads));
  assert.equal(transport.calls.length, 1);
  assert.equal(transport.calls[0].options.signal, controller.signal);
  for (const change of [
    x => { x.operation.owner_capsule_id = 'other'; },
    x => { x.operation.operation_id = 'other'; },
    x => { x.operation.workloads.push(x.operation.workloads[0]); },
    x => { x.operation.workloads[0].state = 'invented'; },
    x => { x.outputs.review.capsule_id = 'other'; },
    x => { x.output_pages.review.artifact = { ...x.output_pages.review.artifact, sha256: 'b'.repeat(64), artifact_id: `sha256:${'b'.repeat(64)}` }; },
    x => { x.output_pages.review.next_offset = 3; },
    x => { x.output_pages.review.workload_id = 'other'; }
  ]) {
    const bad = structuredClone(fixture); change(bad); transport.responses.operation = bad;
    await assert.rejects(client.readExecution('rocko', 'run'));
  }
  transport.responses.operation = { ...fixture, output_pages: undefined };
  delete transport.responses.operation.output_pages;
  assert.equal((await client.readExecution('rocko', 'run')).output_pages, undefined, 'no invented preview when content permission is absent');
});

test('output paging binds immutable evidence and counts Unicode characters using server offsets', async () => {
  const fixture = executionFixture();
  const artifact = fixture.outputs.review.artifact;
  const page = { ...fixture.output_pages.review, offset: 20, content: '🌟x', complete: false, next_offset: 22 };
  const transport = new FakeApplicationClient({ output: page });
  const client = new OrchestratorClient(transport);
  assert.equal((await client.readExecutionOutput('run', 'review', artifact, { offset: 20 })).next_offset, 22);
  assert.match(transport.calls[0].path, /offset=20/);
  assert.match(transport.calls[0].path, /limit=8000/);
  transport.responses.output = { ...page, next_offset: 23 };
  await assert.rejects(client.readExecutionOutput('run', 'review', artifact, { offset: 20 }));
});

test("lists bounded owned runs without a Canvas and preserves page identity", async () => {
  const page = { capsule_id: "rocko", operations: [
    { operation_id: "delegated", status: "completed", created_at_ns: 1700000000000000000, workload_count: 3 }
  ], scanned_count: 1, next_cursor: "operation:next" };
  const transport = new FakeApplicationClient({ operations: page });
  const client = new OrchestratorClient(transport);
  const controller = new AbortController();
  const result = await client.listOperations("rocko", { signal: controller.signal });
  assert.equal(result.operations[0].operation_id, "delegated");
  assert.equal(result.nextCursor, "operation:next");
  assert.equal(transport.calls[0].options.signal, controller.signal);
  await client.listOperations("rocko", { cursor: "operation:before" });
  assert.match(transport.calls[1].path, /cursor=operation%3Abefore/);
  for (const malformed of [
    { capsule_id: "someone-else" }, { scanned_count: 65 },
    { operations: [page.operations[0], page.operations[0]] },
    { operations: [{ ...page.operations[0], status: "invented" }] },
    { next_cursor: "operation:before" }
  ]) {
    transport.responses.operations = { ...page, ...malformed };
    await assert.rejects(client.listOperations("rocko", { cursor: "operation:before" }));
  }
});


function capsuleResponse(overrides = {}) {
  return {
    capsule: {
      capsule_id: "rocko-child",
      session: {
        schema_version: 1,
        service_id: "agent_rocko",
        build_id: "durable-v1",
        instance_id: "orchestrator-fabric",
        session_id: "canonical-session-from-authority"
      },
      capsule_kind: "sub_orchestrator",
      status: "active",
      revision: 7,
      name: "Research lead",
      project_ids: ["project-b", "project-a"],
      ...overrides
    },
    mailbox: {}
  };
}


test("resolves the canonical capsule session without deriving or using the UI session", async () => {
  const applicationClient = new FakeApplicationClient({
    capabilities: {
      actions: ["capabilities", "capsule", "operation", "snapshot"],
      graph_id: "agent-rocko",
      master_capsule_id: "rocko"
    },
    capsule: { capsule: capsuleResponse().capsule }
  });
  const client = new OrchestratorClient(applicationClient);

  assert.deepEqual(await client.capabilities(), {
    graphId: "agent-rocko",
    masterCapsuleId: "rocko"
  });
  assert.deepEqual(await client.resolveCapsule("rocko-child"), {
    capsuleId: "rocko-child",
    sessionId: "canonical-session-from-authority",
    capsuleKind: "sub_orchestrator",
    status: "active",
    revision: 7,
    name: "Research lead",
    projectIds: ["project-a", "project-b"]
  });
  assert.match(applicationClient.calls[1].path, /action=capsule/);
  assert.match(applicationClient.calls[1].path, /capsule_id=rocko-child/);
  assert.match(applicationClient.calls[1].path, /view=identity/);
  assert.doesNotMatch(applicationClient.calls[1].path, /ui-/);
});


test("rejects crossed capsule responses and identities outside the shared bound", async () => {
  const client = new OrchestratorClient(
    new FakeApplicationClient({ capsule: capsuleResponse({ capsule_id: "another" }) })
  );
  await assert.rejects(
    client.resolveCapsule("rocko-child"),
    (error) =>
      error instanceof OrchestratorClientError &&
      /crossed identity/.test(error.message)
  );
  assert.equal(validateExternalIdentifier("x".repeat(256), "identity").length, 256);
  assert.throws(
    () => validateExternalIdentifier("x".repeat(257), "identity"),
    /bounded opaque identifier/
  );
});


test("rejects malformed session, state, and capability action authority responses", async () => {
  const malformedSession = new OrchestratorClient(
    new FakeApplicationClient({
      capsule: capsuleResponse({
        session: { schema_version: 2, session_id: "canonical-session" }
      })
    })
  );
  await assert.rejects(
    malformedSession.resolveCapsule("rocko-child"),
    (error) =>
      error instanceof OrchestratorClientError &&
      /schema version/.test(error.message)
  );

  const malformedState = new OrchestratorClient(
    new FakeApplicationClient({
      capsule: capsuleResponse({ status: "invented-state" })
    })
  );
  await assert.rejects(
    malformedState.resolveCapsule("rocko-child"),
    (error) =>
      error instanceof OrchestratorClientError &&
      /status is unsupported/.test(error.message)
  );

  const malformedActions = new OrchestratorClient(
    new FakeApplicationClient({
      capabilities: {
        actions: ["capsule", "capsule"],
        graph_id: "agent-rocko",
        master_capsule_id: "rocko"
      }
    })
  );
  await assert.rejects(
    malformedActions.capabilities(),
    (error) =>
      error instanceof OrchestratorClientError &&
      /actions must be unique/.test(error.message)
  );
});

test('execution previews accept complete and partial pages above the old 2000-character limit', async () => {
  const fixture = executionFixture();
  const page = fixture.output_pages.review;
  page.content = 'x'.repeat(2700) + '\u{1f31f}';
  const client = new OrchestratorClient(new FakeApplicationClient({ operation: fixture }));
  assert.equal((await client.readExecution('rocko', 'run')).output_pages.review.content, page.content);
  page.complete = false;
  page.next_offset = 2701;
  assert.equal((await client.readExecution('rocko', 'run')).output_pages.review.next_offset, 2701);
  page.next_offset = 2702;
  await assert.rejects(client.readExecution('rocko', 'run'), /pagination/);
});

test('execution previews retain a shared encoded-byte budget across outputs', async () => {
  const fixture = executionFixture();
  fixture.output_pages.review.content = 'x'.repeat(7600);
  const secondTask = { ...fixture.operation.workloads[0], workload_id: 'second' };
  fixture.operation.workloads.push(secondTask);
  fixture.outputs.second = { ...fixture.outputs.review, workload_id: 'second' };
  fixture.output_pages.second = { ...fixture.output_pages.review, workload_id: 'second' };
  const client = new OrchestratorClient(new FakeApplicationClient({ operation: fixture }));
  assert.equal(Object.keys((await client.readExecution('rocko', 'run')).output_pages).length, 2);
  fixture.output_pages.second.content = 'x'.repeat(8100);
  await assert.rejects(client.readExecution('rocko', 'run'), /preview byte/);
  // Escaped characters and multibyte content also consume the common byte budget.
  fixture.output_pages.second.content = '\u{1f31f}'.repeat(2100);
  await assert.rejects(client.readExecution('rocko', 'run'), /preview byte/);
});

test('execution preview local cap uses the exact compact UTF8 boundary', async () => {
  const fixture = executionFixture();
  const page = fixture.output_pages.review;
  const bytes = () => new TextEncoder().encode(JSON.stringify(page)).byteLength;
  page.content = '\u{1f31f}\n"';
  page.content += 'x'.repeat(16000 - bytes());
  assert.equal(bytes(), 16000);
  const client = new OrchestratorClient(new FakeApplicationClient({ operation: fixture }));
  assert.equal((await client.readExecution('rocko', 'run')).output_pages.review.content, page.content);
  page.content += 'x';
  assert.equal(bytes(), 16001);
  await assert.rejects(client.readExecution('rocko', 'run'), /preview byte/);
});


test('owner workflow refill counts are bounded independently from result count', async () => {
  const page = { capsule_id: 'rocko', workflows: [], scanned_count: 8, failed_count: 4,
    incomplete: true, has_more: true, next_cursor: 'operation/next' };
  const client = new OrchestratorClient(new FakeApplicationClient({ workflows: page }));
  const result = await client.listWorkflows('rocko', { limit: 2 });
  assert.equal(result.scannedCount, 8);
  assert.equal(result.failedCount, 4);
  for (const change of [
    { scanned_count: 9 }, { failed_count: 9 }, { failed_count: 9, scanned_count: 9 },
    { scanned_count: 3 }, { incomplete: false }, { workflows: [{}, {}, {}] }
  ]) {
    const invalid = new OrchestratorClient(new FakeApplicationClient({ workflows: { ...page, ...change } }));
    await assert.rejects(invalid.listWorkflows('rocko', { limit: 2 }));
  }
});

test('validateWorkflowFileScopes accepts up to 64 paths matching MAX_SCOPE_PATHS', async () => {
  const { validateWorkflowFileScopes } = await import('../../src/agent_rocko/ui/orchestrator-client.js');
  const paths64 = Array.from({ length: 64 }, (_, i) => `src/file_${i}.py`);
  assert.doesNotThrow(() => validateWorkflowFileScopes({ worker_1: paths64 }));
  assert.throws(() => validateWorkflowFileScopes({ worker_1: [...paths64, 'src/file_64.py'] }));
});
