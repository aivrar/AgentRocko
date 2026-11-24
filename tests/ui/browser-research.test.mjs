import assert from 'node:assert/strict';
import test from 'node:test';
import {browserToolsDraft, browserResearchRequest} from '../../src/agent_rocko/ui/canvas-browser-tools.js';

test('research has explicit fallback and bounded drafts, independent of browser session', () => {
  const draft = browserToolsDraft();
  assert.throws(() => browserResearchRequest(draft), /query/);
  Object.assign(draft,{researchQuery:'science',researchProvider:'google',researchFallback:'bing',researchMode:'news',researchFreshness:'week',researchDomains:'one.example, two.example'});
  const request = browserResearchRequest(draft);
  assert.deepEqual(request.fallback_providers,['bing']);
  assert.deepEqual(request.domains,['one.example','two.example']);
  assert.equal(request.mode,'news'); assert.equal(request.freshness,'week');
  assert.equal(request.session_id,undefined);
  draft.researchFallback = 'google'; assert.throws(() => browserResearchRequest(draft),/different/);
  draft.researchFallback = ''; draft.researchQuery = 'x'.repeat(501);
  assert.throws(() => browserResearchRequest(draft),/500/);
});
