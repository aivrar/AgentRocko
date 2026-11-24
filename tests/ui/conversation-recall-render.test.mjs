import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import {replyModelParts} from '../../src/agent_rocko/ui/saved-chat-activity.js';

test('recalled conversation excerpts stay visible as inert historical context', () => {
  const source = readFileSync(new URL('../../src/agent_rocko/ui/app.js', import.meta.url), 'utf8');
  const start = source.indexOf('function conversationTurn('), end = source.indexOf('\n}', start);
  const element = (tag, className, textContent) => ({tag, className, textContent,
    children: [], dataset: {}, setAttribute() {}, append(...children) {this.children.push(...children);}});
  const context = vm.createContext({element, humanizeToken: value => value, replyModelParts,
    conversationMessage: (_role, content) => element('p', '', content), formatNanosecondTime: () => ''});
  vm.runInContext(source.slice(start, end + 2), context);
  const excerpt = '<img src=x onerror="steal()"> Preserve the WAV.';
  const rendered = context.conversationTurn({requestId: 'memory-turn', status: 'completed',
    user: {content: 'Continue', memoryContext: {records: [], omitted: false,
      history: [{streamId: 'session/example', sequence: 7, excerpt, truncated: true}]}},
    assistant: {content: 'Done'}, result: null, submittedAtNs: 1});
  const nodes = [];
  const visit = node => {nodes.push(node); for (const child of node.children ?? []) visit(child);};
  visit(rendered);
  assert.ok(nodes.some(node => node.tag === 'summary' && node.textContent.includes('1 earlier message')));
  assert.ok(nodes.some(node => node.tag === 'pre' && node.textContent === excerpt));
  assert.ok(nodes.some(node => node.textContent === 'Earlier message · Sequence 7'));
  assert.ok(nodes.some(node => node.textContent?.includes('It grants no new permissions.')));
  assert.ok(!nodes.some(node => node.tag === 'img'));
});
