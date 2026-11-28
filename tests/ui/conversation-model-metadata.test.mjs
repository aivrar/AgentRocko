import assert from 'node:assert/strict';
import test from 'node:test';
import {conversationModelMetadata as modelIdentity, reasoningLabel, replyModelParts} from '../../src/agent_rocko/ui/saved-chat-activity.js';

const entry = (model, effort = 'medium') => ({kind:'model', detail:JSON.stringify({model,
  reasoning_effort:effort, reasoning_source:effort ? 'configured' : 'cli_default'})});
const conversationModelMetadata = snapshot => replyModelParts(modelIdentity(snapshot)).join(' · ');

test('the executing request shows model and configured effort before its first token', () => {
  const snapshot = {activeTurn:{requestId:'current',observedModel:null}, activityTurns:[
    {requestId:'previous', current:entry('old','xhigh')},
    {requestId:'current', current:entry('grok-4.7')}]};
  assert.equal(conversationModelMetadata(snapshot), 'grok-4.7 · Reasoning: Medium');
  snapshot.activityTurns[1].entries = [snapshot.activityTurns[1].current];
  snapshot.activityTurns[1].current = {kind:'tool',detail:'not model identity'};
  assert.equal(conversationModelMetadata(snapshot), 'grok-4.7 · Reasoning: Medium');
  snapshot.activeTurn.requestId = 'fresh';
  assert.equal(conversationModelMetadata(snapshot), '');
});

test('defaults, legacy details and backup replies do not invent reasoning settings', () => {
  const snapshot = {activeTurn:{requestId:'one',observedModel:null},activityTurns:[
    {requestId:'one',current:entry('grok-4.7', null)}]};
  assert.equal(conversationModelMetadata(snapshot), 'grok-4.7');
  snapshot.activeTurn.observedModel = 'backup';
  assert.equal(conversationModelMetadata(snapshot), 'backup');
  snapshot.activityTurns[0].current.detail = 'legacy plain text';
  assert.equal(conversationModelMetadata(snapshot), 'backup');
});

test('Source297: a running reply names its CLI, the model it reported, or its account default', () => {
  const step = (model, provider_id) => ({kind:'model', detail:JSON.stringify({model, reasoning_effort:null,
    reasoning_source:'cli_default', provider_id})});
  const snapshot = {activeTurn:{requestId:'one',observedModel:null},activityTurns:[
    {requestId:'one',current:step('configured-default','xai.grok-cli')}]};
  assert.equal(conversationModelMetadata(snapshot), 'Grok · Account default');
  snapshot.activityTurns[0].current = step('grok-4.7-build','xai.grok-cli');
  assert.equal(conversationModelMetadata(snapshot), 'Grok · grok-4.7-build');
  snapshot.activityTurns[0].current = step('configured-default','openai.codex-cli');
  assert.equal(conversationModelMetadata(snapshot), 'Codex · Account default');
  snapshot.activityTurns[0].current = step('deepseek-v4-flash','deepseek');
  assert.equal(conversationModelMetadata(snapshot), 'deepseek-v4-flash');
});

test('a reported Claude version keeps the latest dispatch effort even when it matches an earlier step', () => {
  const step = (model, effort) => ({ kind: 'model', detail: JSON.stringify({
    model, reasoning_effort: effort, provider_id: 'anthropic.claude-sdk'
  }) });
  const latest = step('sonnet', 'high');
  const snapshot = {activeTurn:{requestId:'one',observedModel:'claude-sonnet-5-5', modelActivity: latest},
    activityTurns:[{requestId:'one',current:latest,entries:[step('claude-sonnet-5-5', 'low'), latest]}]};
  assert.equal(conversationModelMetadata(snapshot), 'Claude · Sonnet 5.5 · Reasoning: High');
});

test('a saved reply names its model and the level its call ran with, on every route kind', () => {
  const reply = (observedModel, reasoningEffort, reasoningSource) => replyModelParts({observedModel,
    reasoningEffort, reasoningSource}).join(' · ');
  assert.equal(reply('gpt-6.1-terra', 'medium', 'configured'), 'gpt-6.1-terra · Reasoning: Medium');
  assert.equal(reply('claude-sonnet-5-5', 'high', 'configured'), 'Sonnet 5.5 · Reasoning: High');
  assert.equal(reply('grok-4.7', null, 'cli_default'), 'grok-4.7');
  assert.equal(reply('configured-default', null, 'cli_default'), 'Account default',
    'Source297: the raw "configured-default" is never shown');
  assert.equal(replyModelParts({observedModel:'configured-default', reasoningEffort:null, reasoningSource:'cli_default',
    providerId:'openai.codex-cli'}).join(' · '), 'Codex · Account default',
    'Source297: a saved reply names the CLI that answered');
  assert.equal(reply('deepseek-v4-flash', 'high', 'configured'), 'deepseek-v4-flash · Reasoning: High');
  assert.equal(reply('qwen-local', 'low', 'configured'), 'qwen-local · Reasoning: Low');
  assert.equal(reply('deepseek-v4-flash', null, 'default'), 'deepseek-v4-flash');
  assert.equal(reply('qwen-local', null, 'default'), 'qwen-local');
  assert.equal(reply('other', null, 'not_reported'), 'other');
  assert.equal(reply('gpt-6.1-terra', null, null), 'gpt-6.1-terra', 'An older reply has no level, and none is guessed');
  assert.deepEqual(replyModelParts(null), []);
  assert.equal(reasoningLabel('turbo', 'configured'), '', 'An unknown level is not shown');
});
