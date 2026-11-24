import assert from "node:assert/strict";
import test from "node:test";
import { webcrypto } from "node:crypto";
if (!globalThis.crypto) globalThis.crypto = webcrypto;
import { createWorkspaceCheckpointPanel } from "../../src/agent_rocko/ui/workspace-checkpoints.js";

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {}; this._text = ""; this.value = ""; }
  set textContent(value) { this._text = value; this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.listeners[key] = callback; }
}
function find(root, predicate) {
  if (predicate(root)) return root;
  for (const child of root.children) { const result = find(child, predicate); if (result) return result; }
  return null;
}
const button = (root, text) => find(root, (node) => node.tag === "button" && node.textContent === text);
const paths = (root) => find(root, (node) => node.tag === "textarea");
const flush = () => new Promise((resolve) => setImmediate(resolve));
const id = `workspace-checkpoint:${"a".repeat(64)}`;
const snapshot = { snapshot_id: id, snapshot_kind: "checkpoint", file_count: 1, total_bytes: 4, selected_paths: ["src/a.py"] };
const candidate = { ...snapshot, snapshot_id: `workspace-candidate:${"b".repeat(64)}`, snapshot_sha256: "b".repeat(64), snapshot_kind: "promotion_candidate", base_checkpoint_id: id, created_by: "worker" };
const diff = { checkpoint_id: id, observed_snapshot_id: candidate.snapshot_id, comparison_sha256: "c".repeat(64),
  mutates_state: false, has_changes: true, added: [], deleted: [], modified: ["src/a.py"], mode_changed: [] };
async function setup(invoke, run, options = {}) {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  const panel = createWorkspaceCheckpointPanel({ applicationClient: { invoke }, ...options });
  try { await run(panel, panel.element); }
  finally { panel.dispose(); globalThis.document = previous; }
}

test('session release reviews an archived owner and preserves files before cleanup', async () => {
  const receipt = {schema_version:1,experiment_id:'branch',checkpoint_id:id,receipt_sha256:'d'.repeat(64),
    file_count:1,total_bytes:4,execution_started:false,source_modified:false};
  const review = {schema_version:1,experiment_id:'branch',capsule_id:'archived-chat',review_sha256:'e'.repeat(64),
    conversation_count:2,interrupted_creation:false,files_preserved:true,checkpoint_preserved:true,released:false,mutates:false};
  const previous = globalThis.confirm;
  let confirmed = false;
  globalThis.confirm = () => confirmed;
  const writes=[];
  try {
    await setup(async (path, options={}) => {
      if (options.method === 'POST') {writes.push(options.body);return {...review,released:true,mutates:true};}
      if (path.includes('experiment_release_review')) return review;
      return {experiments:[receipt],pending_experiments:[],limit:64};
    }, async (_panel, root) => {
      button(root,'Experiments').listeners.click(); await flush();
      button(root,'Release conversation').listeners.click(); await flush();
      assert.match(root.textContent,/2 conversations/);
      button(root,'Release reviewed owner').listeners.click(); await flush();
      assert.equal(writes.length,0);
      confirmed=true;
      button(root,'Release reviewed owner').listeners.click(); await flush();
      assert.deepEqual(writes,[{action:'experiment_release',experiment_id:'branch',review_sha256:review.review_sha256}]);
      assert.match(root.textContent,/Files are kept/);
    });
  } finally {globalThis.confirm=previous;}
});

test('workspace command sends exact arguments, exposes result inspection and bounds the timeout', async () => {
  const receipt={schema_version:1,experiment_id:'branch',checkpoint_id:id,receipt_sha256:'d'.repeat(64),
    file_count:1,total_bytes:4,execution_started:false,source_modified:false};
  const writes=[];
  await setup(async (path,options={})=>{
    if(options.method==='POST'){
      writes.push(options.body);
      return {schema_version:1,experiment_id:'branch',run_id:options.body.run_id,state:'failed',returncode:1,log_tail:'Assertion failed'};
    }
    return {experiments:[receipt],pending_experiments:[],limit:64};
  },async(_panel,root)=>{
    button(root,'Experiments').listeners.click();await flush();
    const args=find(root,n=>n.attributes['aria-label']==='Command arguments');
    const timeout=find(root,n=>n.attributes['aria-label']==='Command timeout');
    args.value='["test.py", "argument with spaces"]';timeout.value='31';
    button(root,'Run').listeners.click();await flush();
    assert.equal(writes.length,0);
    timeout.value='5';button(root,'Run').listeners.click();await flush();
    assert.equal(writes.length,1);
    assert.deepEqual(writes[0].arguments,['test.py','argument with spaces']);
    assert.equal(writes[0].runtime,'python');assert.equal(writes[0].timeout_seconds,5);
    assert.match(writes[0].run_id,/^run-/);
    assert.match(root.textContent,/Run failed · exit 1/);
    assert.match(root.textContent,/Assertion failed/);
    assert.equal(button(root,'Stop').disabled,true);
  });
});

test('copy editor opens exact file identity before saving and invalidates it on path changes', async () => {
  const receipt={schema_version:1,experiment_id:'branch',checkpoint_id:id,receipt_sha256:'d'.repeat(64),
    file_count:1,total_bytes:4,execution_started:false,source_modified:false};
  const writes=[];
  await setup(async(path,options={})=>{
    if(options.method==='POST'){
      writes.push(options.body);
      return {schema_version:1,experiment_id:'branch',path:options.body.path,deleted:false,sha256:'e'.repeat(64),source_modified:false};
    }
    if(path.includes('experiment_file'))return {schema_version:1,experiment_id:'branch',path:'new/test.py',exists:false,
      content:'',sha256:null,size_bytes:0,full_content:true};
    return {experiments:[receipt],pending_experiments:[],limit:64};
  },async(_panel,root)=>{
    button(root,'Experiments').listeners.click();await flush();
    const file=find(root,n=>n.attributes['aria-label']==='Copy file path');
    const content=find(root,n=>n.attributes['aria-label']==='Copy file content');
    file.value='new/test.py';content.value='print(1)';
    button(root,'Save file').listeners.click();await flush();assert.equal(writes.length,0);
    button(root,'Open file').listeners.click();await flush();
    content.value='print("edited")';content.listeners.input();
    button(root,'Save file').listeners.click();await flush();
    assert.deepEqual(writes,[{action:'experiment_file_write',experiment_id:'branch',path:'new/test.py',expected_sha256:null,content:'print("edited")'}]);
    assert.match(root.textContent,/Saved new\/test.py in the copy/);
    file.value='another.py';file.listeners.input();
    button(root,'Save file').listeners.click();await flush();assert.equal(writes.length,1);
  });
});

test('copy file handoff uses only saved bytes and carries its exact current identity', async () => {
  const receipt={schema_version:1,experiment_id:'branch',checkpoint_id:id,receipt_sha256:'d'.repeat(64),
    file_count:1,total_bytes:4,execution_started:false,source_modified:false};
  const handoffs=[],writes=[];
  await setup(async(path,options={})=>{
    if(options.method==='POST'){writes.push(options.body);throw new Error('No copy mutation expected');}
    if(path.includes('experiment_file'))return {schema_version:1,experiment_id:'branch',path:'src/a.py',exists:true,
      content:'print(1)',sha256:'e'.repeat(64),size_bytes:8,full_content:true};
    return {experiments:[receipt],pending_experiments:[],limit:64};
  },async(_panel,root)=>{
    button(root,'Experiments').listeners.click();await flush();
    const file=find(root,n=>n.attributes['aria-label']==='Copy file path');
    const content=find(root,n=>n.attributes['aria-label']==='Copy file content');
    const use=button(root,'Use file in Canvas');
    assert.equal(use.hidden,true);
    file.value='src/a.py';button(root,'Open file').listeners.click();await flush();
    assert.equal(use.hidden,false);
    assert.match(root.textContent,/Current copy file: src\/a.py/);
    assert.match(root.textContent,/not an earlier review approval/);
    use.listeners.click();
    assert.deepEqual(handoffs,[{experiment_id:'branch',path:'src/a.py',expected_sha256:'e'.repeat(64)}]);
    content.value='unsaved edit';content.listeners.input();
    assert.equal(use.hidden,true);
    use.listeners.click();
    assert.equal(handoffs.length,1);assert.equal(writes.length,0);
    assert.match(root.textContent,/Unsaved text is not published/);
  },{openFileInCanvas:value=>handoffs.push(value)});
});

test('experiment removal reviews exact identity, confirms, and preserves the checkpoint', async () => {
  const receipt = {schema_version:1,experiment_id:'branch',checkpoint_id:id,receipt_sha256:'d'.repeat(64),
    file_count:1,total_bytes:4,execution_started:false,source_modified:false};
  const review = {schema_version:1,experiment_id:'branch',pending:false,receipt_sha256:receipt.receipt_sha256,
    review_sha256:'e'.repeat(64),file_count:2,reclaimable_bytes:1024,test_run_count:3,mutates:false,checkpoint_preserved:true};
  const previous = globalThis.confirm;
  let confirmed = false;
  let confirmation;
  globalThis.confirm = text => { confirmation = text; return confirmed; };
  const writes = [];
  try {
    await setup(async (path, options) => {
      if (options.method === 'POST') { writes.push(options.body); return {schema_version:1,experiment_id:'branch',pending:false,
        review_sha256:review.review_sha256,freed_bytes:1024,removed_test_runs:3,removed:true,checkpoint_preserved:true}; }
      if (path.includes('experiment_cleanup_review')) return review;
      return {experiments:[receipt],pending_experiments:[],limit:64};
    }, async (_panel, root) => {
      button(root,'Experiments').listeners.click(); await flush();
      button(root,'Inspect removal').listeners.click(); await flush();
      assert.match(root.textContent,/1,024 bytes/);
      assert.match(root.textContent,/3 retained test records with their logs/);
      button(root,'Remove experiment').listeners.click(); await flush();
      assert.equal(writes.length,0);
      assert.match(confirmation,/3 retained test records and their logs/);
      confirmed = true;
      button(root,'Remove experiment').listeners.click(); await flush();
      assert.deepEqual(writes,[{action:'experiment_remove',experiment_id:'branch',pending:false,review_sha256:review.review_sha256}]);
      assert.match(root.textContent,/Experiment copy removed. Saved checkpoint preserved/);
    });
  } finally { globalThis.confirm = previous; }
});

test('experiment restoration retries the exact identity and compares the saved branch', async () => {
  const writes = []; let saved;
  await setup(async (path, options) => {
    if (options.method === 'POST') {
      writes.push(options.body);
      saved = {schema_version:1,experiment_id:options.body.experiment_id,checkpoint_id:id,
        receipt_sha256:'d'.repeat(64),file_count:1,total_bytes:4,execution_started:false,source_modified:false};
      if (writes.length === 1) throw new Error('Response lost');
      return {...saved,created:false};
    }
    if (path.includes('action=experiments')) return {experiments:[saved],limit:64};
    if (path.includes('action=experiment_compare')) return {experiment_id:saved.experiment_id,comparison:diff};
    return {snapshots:[snapshot],has_more:false,next_snapshot_id:id};
  }, async (_panel, root) => {
    button(root,'Browse checkpoints').listeners.click(); await flush();
    button(root,'Make experiment').listeners.click(); await flush();
    assert.match(root.textContent,/Response lost/);
    button(root,'Make experiment').listeners.click(); await flush();
    assert.deepEqual(writes[0],writes[1]);
    assert.equal(writes[0].action,'experiment_materialize');
    button(root,'Compare experiment').listeners.click(); await flush();
    assert.match(root.textContent,/Compared the experiment/);
    button(root,'Experiments').listeners.click(); await flush();
    assert.match(root.textContent,/1 experiment\./);
    assert.equal(writes.length,2);
  });
});

test('candidate preparation displays exact changes and an uncertain review retries the same identity', async () => {
  const writes = [];
  await setup(async (_path, options) => {
    if (!options.method) return { snapshots: [snapshot], has_more: false, next_snapshot_id: id };
    writes.push(options.body);
    if (options.body.action === 'promotion_prepare') return { candidate, comparison: diff, promotion_performed: false };
    if (writes.length === 2) throw new Error('Connection lost');
    const sent = options.body;
    return { ...sent, candidate_sha256: sent.expected_candidate_sha256, comparison_sha256: sent.expected_comparison_sha256,
      review_sha256: 'd'.repeat(64), reviewer_id: 'user', promotion_performed: false, created: false };
  }, async (_panel, root) => {
    button(root, 'Browse checkpoints').listeners.click(); await flush();
    button(root, 'Prepare candidate').listeners.click(); await flush();
    assert.deepEqual(writes[0], { action: 'promotion_prepare', checkpoint_id: id });
    assert.match(root.textContent, /Modified \(1\)src\/a.py/);
    button(root, 'Approve candidate').listeners.click(); await flush();
    assert.equal(writes.length, 1);
    const reason = find(root, node => node.attributes['aria-label'] === 'Review reason');
    reason.value = 'Read the change and checked the saved validation'; reason.listeners.input();
    button(root, 'Browse checkpoints').listeners.click(); await flush();
    assert.match(root.textContent, /Finish or discard/);
    button(root, 'Approve candidate').listeners.click(); await flush();
    assert.match(root.textContent, /Connection lost/); assert.equal(reason.readOnly, true);
    button(root, 'Reject candidate').listeners.click(); await flush();
    assert.equal(writes.length, 2);
    button(root, 'Approve candidate').listeners.click(); await flush();
    assert.deepEqual(writes[1], writes[2]);
    assert.match(root.textContent, /Previous review confirmed/);
    assert.match(root.textContent, /No installation performed/);
  });
});

test('candidate comparison rejects a foreign identity before offering approval', async () => {
  await setup(async (path) => path.includes('action=list') ? { snapshots: [candidate], has_more: false, next_snapshot_id: candidate.snapshot_id } :
    path.includes('action=snapshot') ? candidate : { ...diff, observed_snapshot_id: id }, async (_panel, root) => {
    button(root, 'Browse checkpoints').listeners.click(); await flush();
    button(root, 'Compare candidate').listeners.click(); await flush(); await flush();
    assert.match(root.textContent, /does not match this immutable candidate/);
    assert.equal(button(root, 'Approve candidate'), null);
  });
});

test('saved review lookup is explicit and does not offer a mutation', async () => {
  const calls = [];
  await setup(async (path, options) => {
    calls.push({ path, ...options });
    return { review_id: 'saved-review', candidate_id: candidate.snapshot_id, candidate_sha256: candidate.snapshot_sha256,
      comparison_sha256: diff.comparison_sha256, review_sha256: 'd'.repeat(64), promotion_performed: false,
      decision: 'rejected', reason: 'Validation did not cover recovery', reviewer_id: 'reviewer' };
  }, async (_panel, root) => {
    const id = find(root, node => node.attributes['aria-label'] === 'Review ID');
    button(root, 'Read review').listeners.click(); await flush(); assert.equal(calls.length, 0);
    id.value = 'saved-review'; button(root, 'Read review').listeners.click(); await flush();
    assert.equal(calls.length, 1); assert.equal(calls[0].method, undefined);
    assert.match(root.textContent, /Review rejected/);
    assert.match(root.textContent, /Validation did not cover recovery/);
    assert.equal(button(root, 'Approve candidate'), null);
  });
});

test('independent review rejection and suspension retain the draft without additional writes', async () => {
  let posts = 0;
  await setup(async (path, options) => {
    if (options.method) { posts++; throw new Error('promotion reviewer must be independent from candidate author'); }
    if (path.includes('action=list')) return { snapshots: [candidate], has_more: false, next_snapshot_id: candidate.snapshot_id };
    return path.includes('action=snapshot') ? candidate : diff;
  }, async (panel, root) => {
    button(root, 'Browse checkpoints').listeners.click(); await flush();
    button(root, 'Compare candidate').listeners.click(); await flush(); await flush();
    const reason = find(root, node => node.attributes['aria-label'] === 'Review reason');
    reason.value = 'Explain the review'; reason.listeners.input();
    button(root, 'Approve candidate').listeners.click(); await flush();
    assert.match(root.textContent, /must be independent/);
    panel.suspend(); panel.resume();
    assert.equal(posts, 1); assert.equal(reason.value, 'Explain the review');
    button(root, 'Discard review').listeners.click();
    button(root, 'Browse checkpoints').listeners.click(); await flush();
    assert.equal(posts, 1);
  });
});

test("checkpoint reads are lazy and follow the canonical page cursor", async () => {
  const calls = [];
  await setup(async (path) => { calls.push(path); return { snapshots: [snapshot], has_more: calls.length === 1, next_snapshot_id: id }; }, async (_panel, root) => {
    await flush(); assert.equal(calls.length, 0);
    root.open = true; root.listeners.toggle(); await flush();
    assert.equal(calls.length, 1); assert.equal(button(root, "Next page").hidden, false);
    button(root, "Next page").listeners.click(); await flush();
    assert.equal(new URL(calls[1], "http://localhost").searchParams.get("after_snapshot_id"), id);
    assert.equal(button(root, "Next page").hidden, true);
  });
});

test("save keeps focused paths and admits one request for duplicate clicks", async () => {
  const calls = [];
  await setup(async (path, options) => { calls.push({ path, ...options }); return snapshot; }, async (_panel, root) => {
    paths(root).value = "src/a.py\n src/b.py ";
    button(root, "Save checkpoint").listeners.click(); button(root, "Save checkpoint").listeners.click(); await flush();
    assert.equal(calls.length, 1);
    assert.deepEqual(calls[0].body, { action: "checkpoint_capture", selected_paths: ["src/a.py", "src/b.py"] });
    assert.match(root.textContent, /Checkpoint saved/);
    assert.equal(paths(root).value, "src/a.py\n src/b.py ");
  });
});

test("failed save retains the draft and does not automatically repeat writes", async () => {
  let calls = 0;
  await setup(async () => { calls += 1; throw new Error("Connection lost"); }, async (_panel, root) => {
    paths(root).value = "src/a.py";
    button(root, "Save checkpoint").listeners.click(); await flush(); await flush();
    assert.equal(calls, 1); assert.equal(paths(root).value, "src/a.py");
    assert.match(root.textContent, /Browse saved checkpoints or experiments before trying again/);
    assert.equal(button(root, "Save checkpoint").disabled, false);
  });
});

test("invalid path lists stop before dispatch and foreign comparison receipts fail", async () => {
  let calls = 0;
  await setup(async (_path, options) => { calls += 1; return options.method === "POST" ? snapshot : { checkpoint_id: "wrong", mutates_state: false, has_changes: false }; }, async (_panel, root) => {
    paths(root).value = "src/a.py\nsrc/a.py";
    button(root, "Save checkpoint").listeners.click(); await flush(); assert.equal(calls, 0);
    paths(root).value = "src/a.py";
    button(root, "Save checkpoint").listeners.click(); await flush();
    button(root, "Compare with source").listeners.click(); await flush();
    assert.match(root.textContent, /does not match this checkpoint/);
  });
});

test("suspending an active save aborts observation and ignores its late result", async () => {
  let finish, signal;
  await setup((_path, options) => { signal = options.signal; return new Promise((resolve) => { finish = resolve; }); }, async (panel, root) => {
    paths(root).value = "src/a.py";
    button(root, "Save checkpoint").listeners.click(); await flush();
    panel.suspend(); assert.equal(signal.aborted, true);
    finish(snapshot); await flush();
    assert.doesNotMatch(root.textContent, /Checkpoint saved/);
    assert.match(root.textContent, /Request interrupted/);
    panel.resume(); assert.equal(paths(root).value, "src/a.py");
  });
});

test("comparison shows changed paths and hides an empty comparison", async () => {
  let changed = true;
  await setup(async (_path, options) => options.method === "POST" ? snapshot : {
    checkpoint_id: id, mutates_state: false, has_changes: changed,
    added: [], deleted: [], modified: changed ? ["src/a.py"] : [], mode_changed: [], unchanged_count: changed ? 0 : 1
  }, async (_panel, root) => {
    paths(root).value = "src/a.py";
    button(root, "Save checkpoint").listeners.click(); await flush();
    button(root, "Compare with source").listeners.click(); await flush();
    assert.match(root.textContent, /Modified \(1\)src\/a.py/);
    assert.match(root.textContent, /Checkpoint · 1 file/);
    changed = false;
    button(root, "Compare with source").listeners.click(); await flush();
    assert.match(root.textContent, /No source changes/);
    assert.doesNotMatch(root.textContent, /Modified \(/);
  });
});
