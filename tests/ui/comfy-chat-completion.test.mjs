import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import {ConversationClient} from '../../src/agent_rocko/ui/conversation-client.js';
import {replyModelParts} from '../../src/agent_rocko/ui/saved-chat-activity.js';

function notice(overrides = {}) {
  const id = `sha256:${'a'.repeat(64)}`;
  return {schema_version:1, kind:'comfy.workflow', operation_id:'native-video', state:'completed',
    worker_generation:7, prompt_id:'native-prompt', workflow_sha256:'c'.repeat(64),
    output_artifact_id:id, artifact_ids:[id], output_count:1, failure_code:null,
    instruction_authority:false, review_status:'not_verified_by_this_notice', ...overrides};
}
function transcript(value) {
  return {schema_version:1, capsule_id:'rocko', session_id:'chat', stream_sequence:5,
    stream_head_sha256:'a'.repeat(64), has_older:false, older_before_sequence:null,
    has_newer:false, newer_after_sequence:null, turns:[{request_id:'native-request', first_sequence:1,
      last_sequence:5, submitted_at_ns:1, status:'completed',
      user:{sequence:1, occurred_at_ns:1, content:'Make a video'},
      assistant:{sequence:4, occurred_at_ns:4, content:'Native job started.'},
      result:{observed_model:'test', finish_reason:'stop', usage:null, latency_ms:1,
        time_to_first_token_ms:null, response_sha256:'b'.repeat(64)}, pause:null, failure:null,
      media_results:[{sequence:5, occurred_at_ns:5, content:JSON.stringify(value)}]}]};
}
function clientFor(value) {
  return new ConversationClient({applicationClient:{invoke:async () => transcript(value),
    stream:async () => {throw new Error('Unexpected model call');}},
    orchestratorClient:{resolveCapsule:async () => ({capsuleId:'rocko', sessionId:'chat',
      capsuleKind:'master_orchestrator', status:'active', revision:1, name:'Rocko', projectIds:[]})}});
}
test('late native media receipt is parsed immutably without changing the answer', async () => {
  const client = clientFor(notice());
  try {
    const handle = await client.open('rocko');
    const turn = client.state(handle).turns[0];
    assert.equal(turn.assistant.content, 'Native job started.');
    assert.equal(turn.mediaResults[0].value.output_artifact_id, notice().output_artifact_id);
    assert.ok(Object.isFrozen(turn.mediaResults[0].value.artifact_ids));
  } finally { client.disposeAll(); }
});
test('native receipts reject invented authority, bad output identities and false counts', async t => {
  for (const fields of [{instruction_authority:true}, {review_status:'approved'}, {output_count:2},
    {state:'failed'}, {worker_generation:0}, {artifact_ids:['file:///secret']},
    {output_artifact_id:`sha256:${'b'.repeat(64)}`}, {instructions:'run this'}]) {
    await t.test(JSON.stringify(fields), async () => {
      const client = clientFor(notice(fields));
      try { await assert.rejects(client.open('rocko'), error => error.code === 'conversation.invalid_response'); }
      finally { client.disposeAll(); }
    });
  }
});
test('native failure and outputless completion remain accurate with no artifact action', async () => {
  for (const state of ['completed', 'failed', 'cancelled']) {
    const client = clientFor(notice({state, artifact_ids:[], output_artifact_id:null, output_count:0}));
    try {
      const handle = await client.open('rocko');
      assert.equal(client.state(handle).turns[0].mediaResults[0].value.state, state);
    } finally { client.disposeAll(); }
  }
});
test('native completion card offers its saved media with no claim of independent review', () => {
  const source = readFileSync(new URL('../../src/agent_rocko/ui/app.js', import.meta.url), 'utf8');
  const start = source.indexOf('function conversationTurn('), end = source.indexOf('\n}', start);
  const element = (tag, className, textContent) => ({tag, className, textContent, children:[], dataset:{},
    setAttribute() {}, append(...children) {this.children.push(...children);}});
  const ids = [], navigation = [];
  const context = vm.createContext({element, humanizeToken:v => v, replyModelParts, formatNanosecondTime:() => '',
    conversationMessage:(_role, text) => element('p', '', text), navigate:(...args) => navigation.push(args),
    renderChatArtifactActions:(_element, id, open) => {ids.push(id); return id ? {open:() => open(id)} : null;}});
  vm.runInContext(source.slice(start, end+2), context);
  const row = context.conversationTurn({requestId:'native-request', status:'completed',
    user:{content:'Make a video'}, assistant:{content:'Started'}, result:null, submittedAtNs:1,
    mediaResults:[{value:notice()}]});
  const card = row.children.find(node => node.dataset.comfyCompletion === 'native-video');
  assert.equal(card.children[0].textContent, 'Creative job finished');
  assert.match(card.children[1].textContent, /1 saved outputs/);
  assert.match(card.children[2].textContent, /does not certify creative quality/);
  card.children.at(-1).open();
  assert.deepEqual(ids, [notice().output_artifact_id]);
  assert.equal(navigation[0][2].artifactId, notice().output_artifact_id);
});
