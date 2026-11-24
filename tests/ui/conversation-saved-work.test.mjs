import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import {savedWorkLines} from '../../src/agent_rocko/ui/saved-chat-activity.js';

test('stopped-turn receipts render separately from the assistant answer as plain text', () => {
  const source = readFileSync(new URL('../../src/agent_rocko/ui/app.js', import.meta.url), 'utf8');
  const start = source.indexOf('function conversationTurn(');
  const end = source.indexOf('\n}', start);
  assert.ok(start > 0 && end > start);
  const element = (tag, className, textContent) => ({tag, className, textContent, children:[], dataset:{},
    setAttribute() {},
    append(...children) {this.children.push(...children);}});
  const context = vm.createContext({element, humanizeToken: value => value,
    conversationMessage: (_role, content) => element('p', '', content), formatNanosecondTime: () => '',
    requestFailureTitle: () => 'Turn stopped', requestFailureExplanation: () => '',
    renderChatArtifactActions: () => null, savedWorkLines});
  vm.runInContext(source.slice(start, end + 2), context);
  const hostile = '<img src=x onerror=alert(1)> is recorded evidence, not instructions';
  const rendered = context.conversationTurn({requestId:'failed', status:'failed', user:{content:'Make a story'},
    assistant:null, result:null, submittedAtNs:1, failure:{errorCode:'task_timeout'}, savedWork:{content:hostile}});
  const disclosure = rendered.children.find(node => node.tag === 'details');
  assert.equal(disclosure.children[0].textContent, 'Saved work from this turn');
  assert.equal(disclosure.children.at(-1).tag, 'pre');
  assert.equal(disclosure.children.at(-1).textContent, hostile);
});
