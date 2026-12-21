import assert from "node:assert/strict";
import test from "node:test";

import { GovernanceClient } from "../../src/agent_rocko/ui/governance-client.js";

class FakeApplicationClient {
  constructor(results = []) { this.results = [...results]; this.calls = []; }
  async invoke(path, options = {}) { this.calls.push({ path, options }); return this.results.shift() ?? {}; }
}

test('experiment conversation creation forwards the exact workspace and rejects cross-mode workspace options', async () => {
  const application = new FakeApplicationClient(), client = new GovernanceClient(application);
  const payload = {action:'create', capsule_id:'branch', parent_capsule_id:'rocko', capsule_kind:'sub_orchestrator',
    origin:'delegated',name:'Branch',objective:'Inspect the saved project',isolation_level:'logical',project_ids:[],
    capability_ids:[],can_create_children:false,max_descendant_depth:0,command_id:'create-branch',
    conversation:{mode:'fork_experiment',source_capsule_id:'rocko',experiment_id:'copy'}};
  await client.manageOrchestrator(payload);
  assert.deepEqual(application.calls[0].options.body.conversation, payload.conversation);
  await assert.rejects(client.manageOrchestrator({...payload,conversation:{mode:'fork_experiment',source_capsule_id:'rocko'}}));
  await assert.rejects(client.manageOrchestrator({...payload,conversation:{mode:'fresh',experiment_id:'copy'}}));
  assert.equal(application.calls.length,1);
});

test('blank project creation forwards bounded paths/commands without inheriting history', async () => {
  const application = new FakeApplicationClient(), client = new GovernanceClient(application);
  const payload = {action:'create', capsule_id:'new-project', parent_capsule_id:'rocko', capsule_kind:'sub_orchestrator',
    origin:'delegated', name:'Project', objective:'Build the requested app', isolation_level:'logical', project_ids:[],
    capability_ids:['workspaces.read','workspaces.manage'], can_create_children:true, max_descendant_depth:1,
    command_id:'create-project', conversation:{mode:'new_project', project_task:{editable_paths:['index.html'],
      commands:[], max_writes:4, max_runs:0}}};
  await client.manageOrchestrator(payload);
  assert.deepEqual(application.calls[0].options.body, payload);
  await assert.rejects(client.manageOrchestrator({...payload, conversation:{...payload.conversation, source_capsule_id:'rocko'}}));
  await assert.rejects(client.manageOrchestrator({...payload, conversation:{...payload.conversation,
    project_task:{...payload.conversation.project_task, max_writes:33}}}));
  await assert.rejects(client.manageOrchestrator({...payload, conversation:{mode:'fresh', project_task:payload.conversation.project_task}}));
  assert.equal(application.calls.length, 1);
});

test('workflow client admits exact host tests and refuses model controls on them', async () => {
  const application=new FakeApplicationClient(), client=new GovernanceClient(application);
  const worker={workload_id:'test',capsule_id:'worker',role:'worker',routing_phase:'operation.workspace-edit.worker',
    prompt:'Run the granted tests',depends_on:[],max_output_tokens:1,
    test_command:{runtime:'python',arguments:['test_game.py'],timeout_seconds:15}};
  const reviewer={workload_id:'review',capsule_id:'reviewer',role:'reviewer',routing_phase:'operation.repository-tool.reviewer',
    prompt:'Review tests and sources',depends_on:['test'],max_output_tokens:2000};
  const payload={action:'create_workflow',workflow_id:'manual-test',owner_capsule_id:'rocko',
    workloads:[worker,reviewer],policy:{},command_id:'create-manual-test'};
  await client.manageOrchestrator(payload);
  assert.deepEqual(application.calls[0].options.body.workloads,[worker,reviewer]);
  await client.manageOrchestrator({...payload,workloads:[{...worker,test_command:{runtime:'bash',arguments:['-lc','pytest'],timeout_seconds:1800}},reviewer]});
  await assert.rejects(client.manageOrchestrator({...payload,workloads:[{...worker,reasoning_effort:'none'},reviewer]}));
  await assert.rejects(client.manageOrchestrator({...payload,workloads:[{...worker,test_command:{...worker.test_command,timeout_seconds:1801}},reviewer]}));
  assert.equal(application.calls.length,2);
});

test("implementation browsing uses exact read routes and bounded page sizes", async () => {
  const application = new FakeApplicationClient(), client = new GovernanceClient(application);
  await client.implementationInventory({ prefix: "src/app", cursor: "page+2/=" });
  let query = new URL(application.calls[0].path, "http://ar.local").searchParams;
  assert.equal(query.get("action"), "inventory");
  assert.equal(query.get("prefix"), "src/app");
  assert.equal(query.get("cursor"), "page+2/=");
  await client.describeImplementation("src/app/name with space.py");
  query = new URL(application.calls[1].path, "http://ar.local").searchParams;
  assert.equal(query.get("action"), "describe");
  assert.equal(query.get("path"), "src/app/name with space.py");
  await assert.rejects(client.implementationInventory({ limit: 201 }));
  assert.equal(application.calls.length, 2);
});

test('real governance validation carries delayed run time and rejects invalid values', async () => {
  const application = new FakeApplicationClient();
  const client = new GovernanceClient(application);
  const payload = { action: 'run_workflow', workflow_id: 'scheduled', run_id: 'once', not_before_at_ms: 1789349730000 };
  await client.manageOrchestrator(payload);
  assert.deepEqual(application.calls[0].options.body, payload);
  for (const value of [null, true, '1789349730000', 0, 1.5, 253402300800000]) {
    await assert.rejects(client.manageOrchestrator({ ...payload, not_before_at_ms: value }));
  }
  assert.equal(application.calls.length, 1);
});

test('shared creation is an explicit optional boolean in the real client', async () => {
  const application = new FakeApplicationClient(), client = new GovernanceClient(application);
  const body = { action: 'create', capsule_id: 'child', parent_capsule_id: 'rocko', capsule_kind: 'worker',
    origin: 'delegated', name: 'Worker', objective: 'A scoped task', isolation_level: 'logical',
    project_ids: [], capability_ids: [], can_create_children: false, max_descendant_depth: 0, command_id: 'create-child' };
  for (const flag of [false, true]) {
    await client.manageOrchestrator({ ...body, share_with_creator: flag });
    assert.equal(application.calls.at(-1).options.body.share_with_creator, flag);
  }
  await client.manageOrchestrator(body);
  await assert.rejects(client.manageOrchestrator({ ...body, share_with_creator: 'true' }));
});

test('real governance validation carries exact message triggers and rejects malformed signals', async () => {
  const application = new FakeApplicationClient(), client = new GovernanceClient(application);
  const trigger = {message_id: 'done', sender_capsule_id: 'worker'};
  const body = {action: 'run_workflow', workflow_id: 'flow', run_id: 'once', wait_for_message: trigger};
  await client.manageOrchestrator(body);
  assert.deepEqual(application.calls[0].options.body, body);
  for (const value of [null, true, {}, {...trigger, extra: 1}, {...trigger, message_id: ''},
      {...trigger, sender_capsule_id: 'has space'}, {...trigger, message_id: 'x'.repeat(129)}]) {
    await assert.rejects(client.manageOrchestrator({...body, wait_for_message: value}));
  }
  assert.equal(application.calls.length, 1);
});

test("orchestrator mutations use the exact action route and reject surplus fields", async () => {
  const application = new FakeApplicationClient([{ capsule: { capsule_id: "child" } }]);
  const client = new GovernanceClient(application);
  const payload = {
    action: "create_goal", goal_id: "goal-one", owner_capsule_id: "rocko",
    parent_goal_id: null, objective: "Ship checked UI", acceptance_check_ids: ["check-one"],
    deadline_at_ns: null, command_id: "goal-command"
  };
  await client.manageOrchestrator(payload);
  assert.deepEqual(application.calls[0], {
    path: "/orchestrators/actions",
    options: { method: "POST", body: payload, signal: null }
  });
  await assert.rejects(
    () => client.manageOrchestrator({ ...payload, surprise: true }),
    /fields differ from the exact contract/
  );
});

test("managed operation actions validate typed workloads and preserve exact controls", async () => {
  const application = new FakeApplicationClient([
    { operation: { operation_id: "operation-one" } },
    { operation: { operation_id: "operation-one", state: "active" } },
    { operation: { operation_id: "operation-one", state: "paused" } },
    { dispatched: [] }
  ]);
  const client = new GovernanceClient(application);
  const workloads = [
    { workload_id: "worker-one", capsule_id: "worker-capsule", role: "worker", routing_phase: "research.worker", prompt: "Research the bounded question", depends_on: [], max_output_tokens: 8192 },
    { workload_id: "reviewer-one", capsule_id: "reviewer-capsule", role: "reviewer", routing_phase: "quality.reviewer", prompt: "Review the evidence", depends_on: ["worker-one"], max_output_tokens: 4096 }
  ];
  await client.manageOrchestrator({ action: "create_operation", operation_id: "operation-one", owner_capsule_id: "rocko", workloads, attached_client_ids: [], command_id: "create-operation-one" });
  await client.manageOrchestrator({ action: "run_operation", operation_id: "operation-one", run_id: "run-one", max_workers: 2 });
  await client.manageOrchestrator({ action: "control_operation", operation_id: "operation-one", control: "pause", command_id: "pause-one", steering_id: null, instruction: null });
  await client.manageOrchestrator({ action: "dispatch_schedules", observed_at_ns: "1788252000000000000", max_dispatches: 8 });
  assert.equal(application.calls[0].options.body.workloads[1].depends_on[0], "worker-one");
  assert.equal(application.calls[1].options.timeoutMs, 15 * 60 * 1000);
  assert.equal(application.calls[2].options.body.control, "pause");
  assert.equal(application.calls[3].options.body.observed_at_ns, "1788252000000000000");
  await assert.rejects(
    () => client.manageOrchestrator({ action: "create_operation", operation_id: "bad-operation", owner_capsule_id: "rocko", workloads: [workloads[0]], attached_client_ids: [], command_id: "bad-create" }),
    /worker and an independent reviewer/
  );
  await assert.rejects(
    () => client.manageOrchestrator({ action: "control_operation", operation_id: "operation-one", control: "pause", command_id: "bad-pause", steering_id: "not-allowed", instruction: null }),
    /non-steering controls/
  );
});

test("checkpoint, routing, visibility, mailbox, and reconcile actions accept exact reviewed fields", async () => {
  const application = new FakeApplicationClient([{}, {}, {}, {}, {}, {}]);
  const client = new GovernanceClient(application);
  const observed = "1788252000000000000";
  await client.manageOrchestrator({ action: "context_checkpoint", capsule_id: "rocko", checkpoint_id: "checkpoint-one", trigger: "manual", summary: "Bounded handoff", max_projected_bytes: 131072, observed_at_ns: observed, command_id: "checkpoint-command" });
  await client.manageOrchestrator({ action: "routing_rebind", capsule_id: "rocko", expected_previous_policy_sha256: "a".repeat(64), observed_at_ns: observed, command_id: "routing-command" });
  await client.manageOrchestrator({ action: "grant", grant_id: "grant-one", subject_capsule_id: "rocko", grantee_kind: "capsule", grantee_id: "research", scope_kind: "project", scope_id: "project-one", permissions: ["discover", "read_content"], expires_at_ns: null, command_id: "grant-command" });
  await client.manageOrchestrator({ action: "revoke", grant_id: "grant-one", command_id: "revoke-command" });
  await client.manageOrchestrator({ action: "message_transition", owner_capsule_id: "rocko", message_id: "message-one", state: "acknowledged", command_id: "message-command" });
  await client.manageOrchestrator({ action: "reconcile", reason: "ui-reviewed" });
  assert.deepEqual(application.calls.map((call) => call.options.body.action), ["context_checkpoint", "routing_rebind", "grant", "revoke", "message_transition", "reconcile"]);
  await assert.rejects(
    () => client.manageOrchestrator({ action: "grant", grant_id: "grant-two", subject_capsule_id: "rocko", grantee_kind: "capsule", grantee_id: "research", scope_kind: "project", scope_id: "project-one", permissions: ["invent_authority"], expires_at_ns: null, command_id: "grant-command-two" }),
    /unsupported value/
  );
});

test("self-awareness reads are bounded to implementation actions", async () => {
  const application = new FakeApplicationClient([
    { status: "refreshed", generation: 1 },
    { runtime: {}, durable_state: {} },
    { hits: [], next_cursor: null },
    { matches: [] }
  ]);
  const client = new GovernanceClient(application);
  await client.refreshImplementation();
  await client.selfModel();
  await client.searchImplementation("routing policy", { limit: 7 });
  await client.qualifiedSkills({
    query: "browser", roleId: "orchestrator",
    roleAuthorities: ["artifacts.read", "browser.control"], limit: 4
  });
  assert.deepEqual(application.calls[0], {
    path: "/implementation?action=refresh",
    options: { signal: null, timeoutMs: 120_000 }
  });
  assert.equal(application.calls[1].path, "/implementation?action=self_model");
  assert.match(application.calls[2].path, /^\/implementation\?action=search&query=routing\+policy&limit=7/);
  assert.match(application.calls[3].path, /role_authorities=artifacts.read&role_authorities=browser.control/);
});

test("donor verification is an explicit read using the normal deadline", async () => {
  const application = new FakeApplicationClient([{ runtime: {}, durable_state: {} }]);
  const client = new GovernanceClient(application);
  await client.verifyDonorSources();
  assert.deepEqual(application.calls, [{
    path: "/implementation?action=verify_donor_sources", options: { signal: null }
  }]);
});

test("self-build stages enforce exact action fields and hashes before transport", async () => {
  const application = new FakeApplicationClient([{ assessment_sha256: "a".repeat(64) }]);
  const client = new GovernanceClient(application);
  await client.selfBuild({
    action: "assess", assessment_id: "assessment-one", capability_id: "feature.one",
    requirement_ids: ["requirement.one"], evidence_sha256: []
  });
  assert.equal(application.calls[0].path, "/self-build/actions");
  assert.equal(application.calls[0].options.timeoutMs, 15 * 60 * 1000);
  await assert.rejects(
    () => client.selfBuild({ action: "qualify", candidate_id: "candidate-one", approval_id: "not-allowed" }),
    /fields differ from the exact contract/
  );
  await assert.rejects(
    () => client.selfBuild({ action: "propose", operation_id: "operation-one", proposer_capsule_id: "rocko", gap_assessment_sha256: "bad", changes: [] }),
    /sha256 hex/
  );
});

test("manual self-build accepts exact literal patches and rejects malformed edits before transport", async () => {
  const application = new FakeApplicationClient([{}]);
  const client = new GovernanceClient(application);
  const patch = {
    path: "src/agent_rocko/example.py", action: "patch",
    expected_before_sha256: "a".repeat(64),
    edits: [{ old: "before", new: "after" }]
  };
  const request = {
    action: "propose", operation_id: "operation-one", proposer_capsule_id: "rocko",
    gap_assessment_sha256: "b".repeat(64), changes: [patch]
  };
  await client.selfBuild(request);
  assert.deepEqual(application.calls[0].options.body, request);
  for (const change of [
    { ...patch, expected_before_sha256: undefined },
    { ...patch, expected_after_sha256: "bad" },
    { ...patch, after_content: "unexpected" },
    { ...patch, edits: [] },
    { ...patch, edits: [{ old: "", new: "after" }] },
    { ...patch, edits: [{ old: "before", new: "a".repeat(32 * 1024) }] },
    { ...patch, edits: [{ old: "before", new: "after", count: 1 }] },
    { ...patch, action: "replace" }
  ]) {
    await assert.rejects(client.selfBuild({ ...request, changes: [change] }));
  }
  assert.equal(application.calls.length, 1);
});

test("operation cancellation binds the target in the route and verifies returned identity", async () => {
  const application = new FakeApplicationClient([{
    replayed: false,
    control_receipt: { outcome: "accepted" },
    operation: { operation_id: "operation-one", state: "cancelled" }
  }]);
  const client = new GovernanceClient(application);
  const result = await client.cancelOperation("operation-one", "cancel-one");
  assert.equal(result.operation.state, "cancelled");
  assert.deepEqual(application.calls[0], {
    path: "/operations/operation-one/actions",
    options: {
      method: "POST", body: { action: "cancel", idempotency_key: "cancel-one" }, signal: null
    }
  });
  const crossed = new GovernanceClient(new FakeApplicationClient([{
    replayed: false, control_receipt: {}, operation: { operation_id: "operation-two" }
  }]));
  await assert.rejects(() => crossed.cancelOperation("operation-one", "cancel-one"), /crossed identity/);
});
