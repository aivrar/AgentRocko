import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

function fixture() {
  const source = readFileSync(new URL('../../src/agent_rocko/ui/app.js', import.meta.url), 'utf8');
  const start = source.indexOf('function conversationTurn(');
  const end = source.indexOf('\nfunction sameConversationTurns(', start);
  assert.ok(start > 0 && end > start);
  const element = (tag, className, textContent) => ({tag, className, textContent, children:[], dataset:{}, listeners:{},
    append(...children) {this.children.push(...children);},
    addEventListener(event, handler) {this.listeners[event]=handler;}});
  const context = vm.createContext({element, humanizeToken: value => value,
    conversationMessage: () => {throw Error('must not invent an assistant answer');},
    requestFailureTitle: () => 'Model run failed', requestFailureExplanation: () => 'Provider failed',
    renderChatArtifactActions: () => null});
  vm.runInContext(source.slice(start, end), context);
  return context.conversationTurn;
}
const turn = {requestId:'delivery-failed',status:'failed',assistant:null,
  failure:{errorCode:'provider_failed'}, notification:{workflowId:'owned-workflow',status:'accepted',
  content:'<script>evil()</script> "workflow_id":"wrong-workflow"'}};

test('failed summary exposes saved accepted work without inventing completion or trusting content IDs', () => {
  const routes=[];
  const row=fixture()(turn, null, id => routes.push(id));
  const state=row.children.find(node => node.className.includes('conversation-turn-state'));
  assert.equal(state.children[0].textContent, 'Model run failed');
  assert.match(state.children[1].textContent, /accepted result is saved/);
  assert.match(state.children[1].textContent, /without running the work again/);
  const button=state.children.find(node => node.tag === 'button');
  assert.equal(button.textContent,'View saved result');
  button.listeners.click();
  assert.deepEqual(routes,['owned-workflow']);
  assert.equal(turn.status,'failed');
  assert.equal(row.children[0].children.find(node => node.tag==='pre').textContent, turn.notification.content);
});

test('blocked, cancelled and production outcomes are never labelled accepted by the failure UI', () => {
  for (const notification of [{...turn.notification,status:'blocked'}, {...turn.notification,status:'cancelled'},
    {...turn.notification,productionId:'production-one'}]) {
    const row=fixture()({...turn,notification}, null, assert.fail);
    const state=row.children.find(node=>node.className.includes('conversation-turn-state'));
    assert.equal(state.children[1].textContent,'Provider failed');
    assert.equal(state.children.some(node=>node.textContent==='View saved result'),false);
  }
});

test('without a workflow navigation callback no unusable saved-result button is offered', () => {
  const row=fixture()(turn);
  const state=row.children.find(node=>node.className.includes('conversation-turn-state'));
  assert.match(state.children[1].textContent,/accepted result is saved/);
  assert.equal(state.children.some(node=>node.tag==='button'),false);
});
