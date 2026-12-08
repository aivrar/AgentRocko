import test from "node:test";
import assert from "node:assert/strict";
import { OrchestratorClient } from "../../src/agent_rocko/ui/orchestrator-client.js";
import { GovernanceClient } from "../../src/agent_rocko/ui/governance-client.js";

class FakeApplicationClient {
  constructor(response) {
    this.response = response;
    this.calls = [];
    this.failure = null;
  }
  async invoke(path, options) {
    this.calls.push({ path, options });
    if (this.failure) throw this.failure;
    this.lastReturned = structuredClone(this.response);
    return this.lastReturned;
  }
}

test('scoped workflow remains viewable and manual creation preserves exact scopes', async () => {
  const response = projection();
  response.workflow.policy.file_scopes = {wa: ['logic.js']};
  const application = new FakeApplicationClient(response);
  const client = new OrchestratorClient(application);
  const view = await client.readWorkflow('owner', 'flow:1');
  assert.deepEqual(view.workflow.policy.file_scopes, {wa: ['logic.js']});
  const create = createPayload({file_scopes: {wa: ['logic.js']}});
  await new GovernanceClient(application).manageOrchestrator(create);
  assert.deepEqual(application.calls.at(-1).options.body.policy.file_scopes, {wa: ['logic.js']});
  for (const scopes of [{}, {wa: ['../outside.js']}, {wa: ['logic.js','logic.js']}, {wa: []}]) {
    application.response = projection();
    application.response.workflow.policy.file_scopes = scopes;
    await assert.rejects(client.readWorkflow('owner', 'flow:1'));
    const before = application.calls.length;
    await assert.rejects(new GovernanceClient(application).manageOrchestrator(createPayload({file_scopes: scopes})));
    assert.equal(application.calls.length, before);
  }
});

test('a workflow naming files to delete stays viewable; a removal path outside its scopes is refused', async () => {
  const response = projection();  // Source232
  response.workflow.policy.file_scopes = {wa: ['logic.js', 'old.js']};
  response.workflow.policy.remove_paths = ['old.js'];
  const client = new OrchestratorClient(new FakeApplicationClient(response));
  assert.deepEqual((await client.readWorkflow('owner', 'flow:1')).workflow.policy.remove_paths, ['old.js']);
  for (const remove of [['other.js'], [], ['old.js', 'old.js']]) {
    const bad = projection();
    bad.workflow.policy.file_scopes = {wa: ['logic.js', 'old.js']};
    bad.workflow.policy.remove_paths = remove;
    await assert.rejects(new OrchestratorClient(new FakeApplicationClient(bad)).readWorkflow('owner', 'flow:1'));
  }
});

test('campaign read binds the owner and selected version to its current parent plan', async () => {
  const value = {schema_version:1, campaign_id:'parent', owner_capsule_id:'owner', current_workflow_id:'v2',
    version:2, max_versions:4, versions:[{workflow_id:'v1'},{workflow_id:'v2'}], workloads:[], suggestions:[],
    policy:{max_repair_rounds:2,max_workers:2,deadline_seconds:600,task_list_requested:true}};
  const application = new FakeApplicationClient(value);
  const client = new OrchestratorClient(application);
  assert.equal((await client.readCampaign('owner','v1')).current_workflow_id, 'v2');
  assert.match(application.calls[0].path, /action=campaign/);
  for (const change of [{owner_capsule_id:'someone-else'}, {versions:[{workflow_id:'foreign'},{workflow_id:'v2'}]},
    {version:17}, {suggestions:[{suggestion_id:'not-a-hash',title:'x',reason:'x'}]}]) {
    application.response = {...value,...change};
    await assert.rejects(client.readCampaign('owner','v1'));
  }
});

test('partial work validates failed task identity, receipt hashes and private-content exclusion', async () => {
  const payload = { operation: { schema_version: 1, operation_id: 'operation', owner_capsule_id: 'owner',
    status: 'failed', workloads: [{ workload_id: 'author', owner_capsule_id: 'writer', state: 'failed', attempt: 1 }] },
    outputs: {}, partial_work: { raw_worker_content_included: false, omitted_receipts: 0,
      unverifiable_receipts: 0, tool_receipts: [{ workload_id: 'author', attempt: 1,
        tool_id: 'application.self_build.prepare_saved', status: 'succeeded',
        event_hash: 'a'.repeat(64), receipt_sha256: 'b'.repeat(64), content_sha256: 'c'.repeat(64),
        observed_build_result: { candidate_id: 'candidate-existing' } }] } };
  const read = value => new OrchestratorClient(new FakeApplicationClient(value)).readExecution('owner', 'operation');
  assert.equal((await read(payload)).partial_work.tool_receipts[0].observed_build_result.candidate_id, 'candidate-existing');
  for (const mutate of [
    value => { value.partial_work.raw_worker_content_included = true; },
    value => { value.partial_work.tool_receipts[0].workload_id = 'another'; },
    value => { value.partial_work.tool_receipts[0].receipt_sha256 = 'invalid'; },
    value => { value.operation.workloads[0].state = 'completed'; },
  ]) {
    const changed = structuredClone(payload); mutate(changed);
    await assert.rejects(read(changed));
  }
});

function directory() {
  return {
    capsule_id: "owner", workflows: [{ workflow_id: "flow:1", owner_capsule_id: "owner",
      status: "ready", desired_control: "paused", has_run_request: true }],
    next_cursor: null, has_more: false, scanned_count: 1, incomplete: false, failed_count: 0
  };
}

function projection() {
  return {
    workflow: {
      schema_version: 1, workflow_id: "flow:1", owner_capsule_id: "owner",
      status: "ready", resource_status: "clear", reason: null, desired_control: "active",
      has_run_request: false,
      revision: 0,
      policy: { max_repair_rounds: 2, max_workers: 4, deadline_seconds: 1800, task_list_requested: false },
      rounds: [], current_operation_id: null, outputs: {}, suggested_tasks: [], task_list: null
    },
    completion: null, dispatch: { state: "future_dispatch_state", active: false }
  };
}

test('delivery service health survives projection and rejects malformed retry state', async () => {
  const value = projection();
  value.delivery = { workflow_id: 'flow:1', request_id: null, revision: 0,
    state: 'waiting_workflow', reason: null, deferrals: 0,
    remaining_automatic_turns: 1, remaining_workflows: 1,
    service: { state: 'retrying', retry_attempt: 1, retry_at_ms: 1700000000000,
      active: false, reason: 'scan_retry', error_type: 'OSError' } };
  const read = payload => new OrchestratorClient(new FakeApplicationClient(payload)).readWorkflow('owner', 'flow:1');
  assert.deepEqual((await read(value)).delivery.service, value.delivery.service);
  for (const change of [{ state: 'invented' }, { retry_attempt: 4 }, { retry_at_ms: -1 }, { active: 'yes' }]) {
    const invalid = structuredClone(value); Object.assign(invalid.delivery.service, change);
    await assert.rejects(read(invalid));
  }
});

test('repeated workflow projection rejects duplicate runs and invented completion counts', async () => {
  const value = projection();
  value.workflow.repeat = { count: 2, completed: 1, interval_seconds: 60, next_at_ms: 1700000000000,
    runs: [{ index: 1, workflow_id: 'repeat:1', status: 'accepted' }] };
  const read = payload => new OrchestratorClient(new FakeApplicationClient(payload)).readWorkflow('owner', 'flow:1');
  assert.equal((await read(value)).workflow.repeat.completed, 1);
  for (const mutate of [
    payload => { payload.workflow.repeat.completed = 2; },
    payload => { payload.workflow.repeat.runs.push({ index: 2, workflow_id: 'repeat:1', status: 'accepted' }); },
    payload => { payload.workflow.repeat.count = 999; },
    payload => { payload.workflow.repeat_parent = { workflow_id: 'flow:1', index: 1 }; },
  ]) {
    const changed = structuredClone(value); mutate(changed); await assert.rejects(read(changed));
  }
});

test('message start uses the same ID contract in requests and saved responses', async () => {
  const response = projection(), trigger = {message_id: 'worker/done', sender_capsule_id: 'team/worker'};
  Object.assign(response.workflow, {has_run_request: true, wait_for_message: trigger, message_received: false});
  const app = new FakeApplicationClient(response);
  const client = new OrchestratorClient(app), writer = new GovernanceClient(app);
  const request = {action: 'run_workflow', workflow_id: 'flow:1', run_id: 'once', wait_for_message: trigger};
  await writer.manageOrchestrator(request);
  assert.deepEqual(app.calls[0].options.body.wait_for_message, trigger);
  assert.deepEqual((await client.readWorkflow('owner', 'flow:1')).workflow.wait_for_message, trigger);
  for (const value of [null, {}, {...trigger, extra: 1}, {...trigger, message_id: 'done\n'},
      {...trigger, sender_capsule_id: 'x'.repeat(129)}, {...trigger, message_id: 'with space'}]) {
    app.response.workflow.wait_for_message = value;
    await assert.rejects(client.readWorkflow('owner', 'flow:1'));
    await assert.rejects(writer.manageOrchestrator({...request, wait_for_message: value}));
  }
});

test('scheduled workflow time is exact and requires durable run intent', async () => {
  const response = projection();
  response.workflow.has_run_request = true;
  response.workflow.not_before_at_ms = 1789349730000;
  const read = () => new OrchestratorClient(new FakeApplicationClient(response)).readWorkflow('owner', 'flow:1');
  assert.equal((await read()).workflow.not_before_at_ms, 1789349730000);
  for (const value of [null, true, '1789349730000', 0, 1.5, 253402300800000]) {
    response.workflow.not_before_at_ms = value;
    await assert.rejects(read());
  }
  response.workflow.not_before_at_ms = 1789349730000;
  response.workflow.has_run_request = false;
  await assert.rejects(read(), /lacks run intent/);
});

function terminalProjection() {
  const response = projection();
  Object.assign(response.workflow, {
    status: "accepted", revision: 1,
    rounds: [{ round_index: 0, operation_id: "operation:1", operation_status: "completed" }],
    current_operation_id: "operation:1",
    outputs: { wa: { artifact: { sha256: "a".repeat(64) } } }
  });
  response.completion = { schema_version: 1, workflow_id: "flow:1", owner_capsule_id: "owner",
    status: "accepted", reason: "accepted", current_operation_id: "operation:1", round_count: 1 };
  return response;
}

test('workflow recovery has a bounded exact request and validates optional dispatch feedback', async () => {
  const payload = projection(); payload.dispatch.recovery_required = true;
  const fake = new FakeApplicationClient(payload);
  const reader = new OrchestratorClient(fake), writer = new GovernanceClient(fake);
  assert.equal((await reader.readWorkflow('owner', 'flow:1')).dispatch.recovery_required, true);
  await writer.manageOrchestrator({ action: 'recover_workflow', workflow_id: 'flow:1' });
  assert.deepEqual(fake.calls.at(-1).options.body, { action: 'recover_workflow', workflow_id: 'flow:1' });
  await assert.rejects(writer.manageOrchestrator({ action: 'recover_workflow', workflow_id: 'flow:1', force: true }));
  await assert.rejects(writer.manageOrchestrator({ action: 'recover_workflow', workflow_id: '../other' }));
  fake.response.dispatch.recovery_required = 'true';
  await assert.rejects(reader.readWorkflow('owner', 'flow:1'), /cleanup recovery/);
});

test('manual workflow permission sends exact grant and validates read bounds', async () => {
  const fake = new FakeApplicationClient({ workflow_id: 'flow:1', build_authorization: {
    state: 'granted', max_candidates: 2, reserved_candidates: 1 } });
  const reader = new OrchestratorClient(fake);
  assert.equal((await reader.readWorkflowBuilds('owner', 'flow:1')).max_candidates, 2);
  assert.match(fake.calls[0].path, /action=workflow_builds/);
  const writer = new GovernanceClient(fake);
  const request = { action: 'authorize_workflow_builds', workflow_id: 'flow:1', isolated_builds: { max_candidates: 2 } };
  await writer.manageOrchestrator(request);
  assert.deepEqual(fake.calls[1].options.body, request);
  for (const bad of [true, -1, 9, 1.5]) {
    await assert.rejects(writer.manageOrchestrator({ ...request, isolated_builds: { max_candidates: bad } }));
  }
  await assert.rejects(writer.manageOrchestrator({ ...request, isolated_builds: { max_candidates: 2, promotion: true } }));
  assert.equal(fake.calls.length, 2);
  fake.response.build_authorization.reserved_candidates = 3;
  await assert.rejects(reader.readWorkflowBuilds('owner', 'flow:1'), /reservations exceed/);
  fake.response.workflow_id = 'foreign';
  await assert.rejects(reader.readWorkflowBuilds('owner', 'flow:1'), /crossed workflow identity/);
});

test('saved-candidate review permission is explicit and validated on read and write', async () => {
  const fake = new FakeApplicationClient({ workflow_id: 'flow:1', build_authorization: {
    state: 'granted', max_candidates: 1, reserved_candidates: 0, review_candidate_ids: ['saved-one'] } });
  const reader = new OrchestratorClient(fake), writer = new GovernanceClient(fake);
  const grant = await reader.readWorkflowBuilds('owner', 'flow:1');
  assert.deepEqual(grant.review_candidate_ids, ['saved-one']);
  assert.ok(Object.isFrozen(grant.review_candidate_ids));
  const request = { action: 'authorize_workflow_builds', workflow_id: 'flow:1',
    isolated_builds: { max_candidates: 1, review_candidate_ids: ['saved-one'] } };
  await writer.manageOrchestrator(request);
  assert.deepEqual(fake.calls.at(-1).options.body, request);
  for (const ids of [['a', 'a'], ['a b'], [null], ['a'.repeat(193)]]) {
    await assert.rejects(writer.manageOrchestrator({ ...request, isolated_builds: { max_candidates: 1, review_candidate_ids: ids } }));
  }
  fake.response.build_authorization.review_candidate_ids = ['duplicate', 'duplicate'];
  await assert.rejects(reader.readWorkflowBuilds('owner', 'flow:1'));
});

test('saved check permission round trips independently of review and disallows malformed IDs', async () => {
  const fake = new FakeApplicationClient({ workflow_id: 'flow:1', build_authorization: {
    state: 'granted', max_candidates: 0, reserved_candidates: 0, qualify_candidate_ids: ['saved-one'] } });
  const reader = new OrchestratorClient(fake), writer = new GovernanceClient(fake);
  const grant = await reader.readWorkflowBuilds('owner', 'flow:1');
  assert.deepEqual(grant.qualify_candidate_ids, ['saved-one']);
  assert.ok(Object.isFrozen(grant.qualify_candidate_ids));
  assert.equal(Object.hasOwn(grant, 'review_candidate_ids'), false);
  const request = { action: 'authorize_workflow_builds', workflow_id: 'flow:1',
    isolated_builds: { max_candidates: 0, qualify_candidate_ids: ['saved-one'] } };
  await writer.manageOrchestrator(request);
  assert.deepEqual(fake.calls.at(-1).options.body, request);
  for (const ids of [['a', 'a'], ['a b'], [null], ['a'.repeat(193)]]) {
    await assert.rejects(writer.manageOrchestrator({ ...request, isolated_builds: { max_candidates: 0, qualify_candidate_ids: ids } }));
  }
  fake.response.build_authorization.qualify_candidate_ids = ['duplicate', 'duplicate'];
  await assert.rejects(reader.readWorkflowBuilds('owner', 'flow:1'));
});

test("nested waiting is visible with no worker output or requested task list", async () => {
  const response = projection();
  Object.assign(response.workflow, { status: "waiting_children", has_run_request: true,
    rounds: [{ round_index: 0, operation_id: "operation:1", operation_status: "active", supervisor_status: "waiting_children" }],
    current_operation_id: "operation:1" });
  const result = await new OrchestratorClient(new FakeApplicationClient(response)).readWorkflow("owner", "flow:1");
  assert.equal(result.workflow.status, "waiting_children");
  assert.deepEqual(result.workflow.outputs, {});
  assert.equal(result.workflow.task_list, null);
});

function createPayload(policy = {}) {
  return {
    action: "create_workflow", workflow_id: "flow:1", owner_capsule_id: "owner",
    workloads: [
      { workload_id: "wa", capsule_id: "worker", role: "worker", routing_phase: "workflow.worker",
        prompt: "Produce a result", depends_on: [], max_output_tokens: 1024 },
      { workload_id: "review", capsule_id: "reviewer", role: "reviewer", routing_phase: "workflow.reviewer",
        prompt: "Review the result", depends_on: ["wa"], max_output_tokens: 1024 }
    ],
    policy, command_id: "command:create"
  };
}

function freezeTree(value) {
  if (value !== null && typeof value === "object") {
    for (const child of Object.values(value)) freezeTree(child);
    Object.freeze(value);
  }
  return value;
}

test("create workflow preserves nested workloads and an explicit empty policy", async () => {
  const fake = new FakeApplicationClient({ accepted: true });
  const payload = freezeTree(createPayload());
  const before = structuredClone(payload);
  const signal = new AbortController().signal;
  assert.deepEqual(await new GovernanceClient(fake).manageOrchestrator(payload, { signal }), { accepted: true });
  assert.deepEqual(payload, before);
  assert.deepEqual(payload.policy, {});
  assert.deepEqual(fake.calls, [{ path: "/orchestrators/actions", options: { method: "POST", body: before, signal } }]);
});

for (const policy of [
  { max_workers: 0 }, { max_workers: 17 }, { max_workers: true },
  { max_repair_rounds: -1 }, { max_repair_rounds: 5 }, { max_repair_rounds: false },
  { deadline_seconds: 29 }, { deadline_seconds: 7201 }, { deadline_seconds: true },
  { task_list_requested: 1 }, { unknown: true }
]) {
  test(`create policy rejects ${JSON.stringify(policy)} before POST`, async () => {
    const fake = new FakeApplicationClient({});
    await assert.rejects(new GovernanceClient(fake).manageOrchestrator(createPayload(policy)));
    assert.equal(fake.calls.length, 0);
  });
}

test("create accepts all policy endpoints without normalizing its payload", async () => {
  const fake = new FakeApplicationClient({});
  const client = new GovernanceClient(fake);
  const payloads = [
    createPayload({ max_repair_rounds: 0, max_workers: 1, deadline_seconds: 30, task_list_requested: false }),
    createPayload({ max_repair_rounds: 4, max_workers: 16, deadline_seconds: 7200, task_list_requested: true })
  ];
  for (const payload of payloads) await client.manageOrchestrator(freezeTree(payload));
  assert.deepEqual(fake.calls, payloads.map((body) => ({ path: "/orchestrators/actions", options: { method: "POST", body, signal: null } })));
});

test("create rejects the aggregate UTF-8 plan budget on otherwise valid workloads", async () => {
  const fake = new FakeApplicationClient({});
  const client = new GovernanceClient(fake);
  const payload = createPayload();
  for (const row of payload.workloads) row.prompt = "é".repeat(17000);
  const serialized = JSON.stringify(payload.workloads);
  assert.ok(serialized.length < 65536);
  assert.ok(new TextEncoder().encode(serialized).byteLength > 65536);
  await assert.rejects(client.manageOrchestrator(payload));
  assert.equal(fake.calls.length, 0);
  for (const row of payload.workloads) row.prompt = "é".repeat(15000);
  assert.ok(new TextEncoder().encode(JSON.stringify(payload.workloads)).byteLength < 65536);
  await client.manageOrchestrator(payload);
  assert.equal(fake.calls.length, 1);
});

test("final partial directory page retains its native cursor and counts the failed stream", async () => {
  const fake = new FakeApplicationClient({ capsule_id: "owner", workflows: [], failed_count: 1,
    next_cursor: "last-stream", has_more: false, incomplete: true, scanned_count: 1 });
  const result = await new OrchestratorClient(fake).listWorkflows("owner", { cursor: "prior-stream", limit: 1 });
  assert.deepEqual(result, { workflows: [], nextCursor: "last-stream", hasMore: false,
    incomplete: true, failedCount: 1, scannedCount: 1 });
  assert.deepEqual(fake.calls, [{ path: "/orchestrators?action=workflows&capsule_id=owner&limit=1&cursor=prior-stream",
    options: { method: "GET", signal: null } }]);
});

test("final successful directory page also retains its native cursor", async () => {
  const fake = new FakeApplicationClient({ ...directory(), next_cursor: "last-stream" });
  const result = await new OrchestratorClient(fake).listWorkflows("owner");
  assert.equal(result.nextCursor, "last-stream");
  assert.equal(result.hasMore, false);
  assert.equal(fake.calls.length, 1);
});

for (const changes of [
  { incomplete: true },
  { failed_count: 1, scanned_count: 2, incomplete: false },
  { has_more: true, next_cursor: null },
  { has_more: true, next_cursor: "" }
]) {
  test(`directory rejects inconsistent page ${JSON.stringify(changes)}`, async () => {
    const fake = new FakeApplicationClient({ ...directory(), ...changes });
    await assert.rejects(new OrchestratorClient(fake).listWorkflows("owner"));
    assert.equal(fake.calls.length, 1);
  });
}

test("nonterminal resource status is closed and startup reason remains null", async () => {
  for (const resourceStatus of ["clear", "active", "cleanup_required", "unknown"]) {
    const response = projection();
    response.workflow.resource_status = resourceStatus;
    const client = new OrchestratorClient(new FakeApplicationClient(response));
    if (resourceStatus === "unknown") {
      await assert.rejects(client.readWorkflow("owner", "flow:1"));
    } else {
      const result = await client.readWorkflow("owner", "flow:1");
      assert.equal(result.workflow.resource_status, resourceStatus);
      assert.equal(result.workflow.reason, null);
    }
  }
  const response = terminalProjection();
  response.completion.reason = null;
  const result = await new OrchestratorClient(new FakeApplicationClient(response)).readWorkflow("owner", "flow:1");
  assert.equal(result.completion.reason, null);
});

test("ordinary metadata keys remain harmless own properties on frozen copies", async () => {
  const response = projection();
  response.workflow.outputs = JSON.parse('{"__proto__":{},"constructor":{},"prototype":{}}');
  const prototypeBefore = Object.getOwnPropertyDescriptors(Object.prototype);
  const fake = new FakeApplicationClient(response);
  const result = await new OrchestratorClient(fake).readWorkflow("owner", "flow:1");
  assert.deepEqual(result.workflow.outputs, response.workflow.outputs);
  assert.equal(Object.getPrototypeOf(result.workflow.outputs), Object.prototype);
  for (const key of ["__proto__", "constructor", "prototype"]) {
    assert.equal(Object.hasOwn(result.workflow.outputs, key), true);
    assert.ok(Object.isFrozen(result.workflow.outputs[key]));
  }
  assert.deepEqual(Object.getOwnPropertyDescriptors(Object.prototype), prototypeBefore);
  assert.equal(Object.isFrozen(fake.lastReturned.workflow.outputs), false);
});

test("suggestions preserve bounded UTF-8 text and workload references", async () => {
  const response = projection();
  response.workflow.suggested_tasks = [{ title: "é".repeat(80), reason: "é".repeat(512),
    workload_ids: Array.from({ length: 64 }, (_, i) => `w${i}`) }];
  const result = await new OrchestratorClient(new FakeApplicationClient(response)).readWorkflow("owner", "flow:1");
  assert.deepEqual(result.workflow.suggested_tasks, response.workflow.suggested_tasks);
  assert.ok(Object.isFrozen(result.workflow.suggested_tasks[0].workload_ids));
});

for (const [name, mutate] of [
  ["row", (p) => { p.workflow.suggested_tasks = [null]; }],
  ["title bytes", (p) => { p.workflow.suggested_tasks[0].title = "é".repeat(81); }],
  ["reason bytes", (p) => { p.workflow.suggested_tasks[0].reason = "é".repeat(513); }],
  ["missing title", (p) => { delete p.workflow.suggested_tasks[0].title; }],
  ["empty IDs", (p) => { p.workflow.suggested_tasks[0].workload_ids = []; }],
  ["duplicate IDs", (p) => { p.workflow.suggested_tasks[0].workload_ids = ["wa", "wa"]; }],
  ["invalid ID", (p) => { p.workflow.suggested_tasks[0].workload_ids = ["bad id"]; }],
  ["too many IDs", (p) => { p.workflow.suggested_tasks[0].workload_ids = Array.from({ length: 65 }, (_, i) => `w${i}`); }]
]) {
  test(`suggestions reject ${name}`, async () => {
    const response = projection();
    response.workflow.suggested_tasks = [{ title: "Review", reason: "Check result", workload_ids: ["wa"] }];
    mutate(response);
    const fake = new FakeApplicationClient(response);
    await assert.rejects(new OrchestratorClient(fake).readWorkflow("owner", "flow:1"));
    assert.equal(fake.calls.length, 1);
  });
}

test("requested task roles accept workers and reviewers and reject other roles", async () => {
  for (const role of ["worker", "reviewer", "invented"]) {
    const response = projection();
    response.workflow.policy.task_list_requested = true;
    response.workflow.task_list = [{ workload_id: "wa", prompt: "Task", role, depends_on: [], status: "pending" }];
    const client = new OrchestratorClient(new FakeApplicationClient(response));
    if (role === "invented") await assert.rejects(client.readWorkflow("owner", "flow:1"));
    else assert.equal((await client.readWorkflow("owner", "flow:1")).workflow.task_list[0].role, role);
  }
} );

test("workflow directory passes exact query and signal and preserves server truth", async () => {
  const fake = new FakeApplicationClient(directory());
  const client = new OrchestratorClient(fake);
  const signal = new AbortController().signal;
  const result = await client.listWorkflows("owner", { signal });
  assert.deepEqual(fake.calls, [{ path: "/orchestrators?action=workflows&capsule_id=owner&limit=16", options: { method: "GET", signal } }]);
  assert.deepEqual(result, { workflows: directory().workflows, nextCursor: null, hasMore: false,
    scannedCount: 1, incomplete: false, failedCount: 0 });
  assert.equal(result.workflows[0].status, "ready");
  assert.equal(result.workflows[0].desired_control, "paused");
  assert.ok(Object.isFrozen(result));
  assert.ok(Object.isFrozen(result.workflows));
  assert.ok(Object.isFrozen(result.workflows[0]));
  assert.equal(Object.isFrozen(fake.lastReturned.workflows[0]), false);
});

test("empty partial pages retain advancing opaque cursors without another request", async () => {
  const fake = new FakeApplicationClient({ ...directory(), workflows: [], scanned_count: 2,
    failed_count: 1, incomplete: true, has_more: true, next_cursor: "next/+= token" });
  const result = await new OrchestratorClient(fake).listWorkflows("owner", { cursor: "old/+= token", limit: 2 });
  assert.deepEqual(fake.calls, [{ path: "/orchestrators?action=workflows&capsule_id=owner&limit=2&cursor=old%2F%2B%3D+token", options: { method: "GET", signal: null } }]);
  assert.deepEqual(result, { workflows: [], nextCursor: "next/+= token", hasMore: true,
    scannedCount: 2, incomplete: true, failedCount: 1 });
});

for (const [name, mutate] of [
  ["owner", (p) => { p.workflows[0].owner_capsule_id = "foreign"; }],
  ["capsule", (p) => { p.capsule_id = "foreign"; }],
  ["duplicate", (p) => { p.workflows.push({ ...p.workflows[0] }); p.scanned_count = 2; }],
  ["slash ID", (p) => { p.workflows[0].workflow_id = "flow/1"; }],
  ["long ID", (p) => { p.workflows[0].workflow_id = "a".repeat(129); }],
  ["status", (p) => { p.workflows[0].status = "active"; }],
  ["control", (p) => { p.workflows[0].desired_control = "resume"; }],
  ["run flag", (p) => { p.workflows[0].has_run_request = 1; }],
  ["scan count", (p) => { p.scanned_count = 65; }],
  ["failed count", (p) => { p.failed_count = true; }],
  ["partial flag", (p) => { delete p.incomplete; }],
  ["cursor", (p) => { p.next_cursor = "x".repeat(257); p.has_more = true; }]
]) {
  test(`workflow directory rejects ${name}`, async () => {
    const response = directory();
    mutate(response);
    const fake = new FakeApplicationClient(response);
    await assert.rejects(new OrchestratorClient(fake).listWorkflows("owner"));
    assert.equal(fake.calls.length, 1);
  });
}

test("directory rejects repeated cursor and invalid request bounds", async () => {
  const fake = new FakeApplicationClient({ ...directory(), next_cursor: "same", has_more: true });
  const client = new OrchestratorClient(fake);
  await assert.rejects(client.listWorkflows("owner", { cursor: "same" }));
  for (const limit of [0, 33, true, 1.5]) await assert.rejects(client.listWorkflows("owner", { limit }));
  await assert.rejects(client.listWorkflows("owner", { cursor: 1 }));
  assert.equal(fake.calls.length, 1);
});

test("read query omits capsule, preserves receipts and completion, and freezes its copy", async () => {
  const response = terminalProjection();
  const fake = new FakeApplicationClient(response);
  const signal = new AbortController().signal;
  const result = await new OrchestratorClient(fake).readWorkflow("owner", "flow:1", { signal });
  assert.deepEqual(fake.calls, [{ path: "/orchestrators?action=workflow&workflow_id=flow%3A1", options: { method: "GET", signal, poll: false } }]);
  assert.deepEqual(result, response);
  assert.ok(Object.isFrozen(result.workflow.outputs.wa.artifact));
  assert.ok(Object.isFrozen(result.workflow.rounds[0]));
  assert.ok(Object.isFrozen(result.completion));
  assert.equal(Object.isFrozen(fake.lastReturned.workflow.outputs.wa.artifact), false);
});

test("read preserves null completion and waiting/busy overrides", async () => {
  for (const status of ["ready", "waiting", "busy"]) {
    const response = projection();
    response.workflow.status = status;
    response.dispatch.active = true;
    const result = await new OrchestratorClient(new FakeApplicationClient(response)).readWorkflow("owner", "flow:1");
    assert.equal(result.workflow.status, status);
    assert.equal(result.completion, null);
    assert.equal(result.dispatch.active, true);
  }
});

for (const [name, mutate] of [
  ["schema", (p) => { p.workflow.schema_version = 2; }],
  ["workflow identity", (p) => { p.workflow.workflow_id = "other"; }],
  ["workflow owner", (p) => { p.workflow.owner_capsule_id = "other"; }],
  ["workflow status", (p) => { p.workflow.status = "invented"; }],
  ["workflow control", (p) => { p.workflow.desired_control = "pause"; }],
  ["policy boolean integer", (p) => { p.workflow.policy.max_workers = true; }],
  ["policy extra field", (p) => { p.workflow.policy.extra = 1; }],
  ["round gap", (p) => { p.workflow.rounds[0].round_index = 1; }],
  ["operation status", (p) => { p.workflow.rounds[0].operation_status = "ready"; }],
  ["current operation", (p) => { p.workflow.current_operation_id = null; }],
  ["unrequested tasks", (p) => { p.workflow.task_list = []; }],
  ["outputs count", (p) => { p.workflow.outputs = Object.fromEntries(Array.from({ length: 65 }, (_, i) => [`w${i}`, {}])); }],
  ["suggestion count", (p) => { p.workflow.suggested_tasks = Array(65).fill("task"); }],
  ["completion schema", (p) => { p.completion.schema_version = 2; }],
  ["completion owner", (p) => { p.completion.owner_capsule_id = "other"; }],
  ["completion identity", (p) => { p.completion.workflow_id = "other"; }],
  ["completion status", (p) => { p.completion.status = "blocked"; }],
  ["completion operation", (p) => { p.completion.current_operation_id = null; }],
  ["completion count", (p) => { p.completion.round_count = 2; }],
  ["uncleared resources", (p) => { p.workflow.resource_status = "not_clear"; }],
  ["missing completion", (p) => { delete p.completion; }],
  ["dispatch activity", (p) => { p.dispatch.active = 1; }],
  ["workflow run intent", (p) => { p.workflow.has_run_request = 1; }],
  ["dispatch state", (p) => { p.dispatch.state = "x".repeat(65); }],
  ["invalid reason", (p) => { p.workflow.reason = 1; }],
  ["invalid completion reason", (p) => { p.completion.reason = {}; }],
  ["response bytes", (p) => { p.workflow.suggested_tasks = Array(32).fill("x".repeat(65536)); }]
]) {
  test(`workflow read rejects ${name}`, async () => {
    const response = terminalProjection();
    mutate(response);
    const fake = new FakeApplicationClient(response);
    await assert.rejects(new OrchestratorClient(fake).readWorkflow("owner", "flow:1"));
    assert.equal(fake.calls.length, 1);
  });
}

test("requested task list is preserved and deeply frozen", async () => {
  const response = projection();
  response.workflow.policy.task_list_requested = true;
  response.workflow.task_list = [{ workload_id: "wa", prompt: "Task text", role: "worker", depends_on: [], status: "pending" }];
  const result = await new OrchestratorClient(new FakeApplicationClient(response)).readWorkflow("owner", "flow:1");
  assert.deepEqual(result.workflow.task_list, response.workflow.task_list);
  assert.ok(Object.isFrozen(result.workflow.task_list[0].depends_on));
});

test("workflow mutations send exact bodies, signals, and ordinary request timeouts", async () => {
  const fake = new FakeApplicationClient({ accepted: true });
  const client = new GovernanceClient(fake);
  const signal = new AbortController().signal;
  const payloads = [
    { action: "run_workflow", workflow_id: "flow:1", run_id: "run:1" },
    ...["pause", "resume", "cancel"].map((control) => ({ action: "control_workflow", workflow_id: "flow:1", control, command_id: `command:${control}` }))
  ];
  for (const payload of payloads) {
    const before = structuredClone(payload);
    assert.deepEqual(await client.manageOrchestrator(payload, { signal }), { accepted: true });
    assert.deepEqual(payload, before);
  }
  assert.deepEqual(fake.calls, payloads.map((body) => ({ path: "/orchestrators/actions", options: { method: "POST", body, signal } })));
});

test("workflow IDs and foreign fields fail before POST", async () => {
  const fake = new FakeApplicationClient({});
  const client = new GovernanceClient(fake);
  for (const payload of [
    { action: "run_workflow", workflow_id: "flow/1", run_id: "run:1" },
    { action: "run_workflow", workflow_id: "flow:1", run_id: "run/1" },
    { action: "run_workflow", workflow_id: "flow:1", run_id: "x".repeat(129) },
    { action: "run_workflow", workflow_id: "flow:1", run_id: "run:1", max_workers: 4 },
    { action: "control_workflow", workflow_id: "flow:1", control: "steer", command_id: "command:1" },
    { action: "control_workflow", workflow_id: "flow:1", control: "pause", command_id: "command:1", instruction: "text" },
    { action: "create_workflow", workflow_id: "flow:1", owner_capsule_id: "owner", workloads: [], policy: {}, command_id: "command:1", run_id: "run:1" }
  ]) await assert.rejects(client.manageOrchestrator(payload));
  assert.equal(fake.calls.length, 0);
});

test("workflow run failure is returned without replay or retry", async () => {
  const fake = new FakeApplicationClient({});
  fake.failure = new Error("transport failed");
  await assert.rejects(new GovernanceClient(fake).manageOrchestrator({ action: "run_workflow", workflow_id: "flow:1", run_id: "run:1" }), (error) => error === fake.failure);
  assert.equal(fake.calls.length, 1);
  assert.equal(Object.hasOwn(fake.calls[0].options, "timeoutMs"), false);
});

test("legacy run_operation retains its identifier rules and timeout", async () => {
  const fake = new FakeApplicationClient({});
  const body = { action: "run_operation", operation_id: "operation/1", run_id: "run/1", max_workers: 4 };
  await new GovernanceClient(fake).manageOrchestrator(body);
  assert.deepEqual(fake.calls, [{ path: "/orchestrators/actions", options: { method: "POST", body, signal: null, timeoutMs: 15 * 60 * 1000 } }]);
});

test('Source305: a workflow with no round cap reads with rounds past the old five; a capped one still stops at its cap', async () => {
  const read = payload => new OrchestratorClient(new FakeApplicationClient(payload)).readWorkflow('owner', 'flow:1');
  const rounds = n => Array.from({ length: n }, (_, index) => ({ round_index: index, operation_id: `flow-r${index}`,
    operation_status: index === n - 1 ? 'active' : 'failed' }));
  const value = projection();
  value.workflow.policy.max_repair_rounds = null; value.workflow.rounds = rounds(7);
  value.workflow.current_operation_id = 'flow-r6';
  assert.equal((await read(value)).workflow.rounds.length, 7);
  value.workflow.rounds = rounds(18); value.workflow.current_operation_id = 'flow-r17';
  await assert.rejects(read(value)); // Past the host's storage guard (round index 16).
  const capped = projection();
  capped.workflow.rounds = rounds(4); capped.workflow.current_operation_id = 'flow-r3';
  await assert.rejects(read(capped)); // Cap 2 allows three rounds.
});
