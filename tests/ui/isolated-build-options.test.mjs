import assert from 'node:assert/strict';
import test from 'node:test';
import { parseReviewCandidateIds, validateReviewCandidateIds } from '../../src/agent_rocko/ui/isolated-build-options.js';

test('saved review permission preserves exact IDs with bounded input', () => {
  assert.deepEqual(parseReviewCandidateIds(' saved-one\r\n\n saved-two '), ['saved-one', 'saved-two']);
  assert.deepEqual(parseReviewCandidateIds(''), []);
  const ids = ['a'];
  assert.notEqual(validateReviewCandidateIds(ids), ids);
  for (const value of ['a\na', 'a b', 'a'.repeat(193), Array.from({length:9}, (_, n) => `c${n}`).join('\n'), ' '.repeat(2049)]) {
    assert.throws(() => parseReviewCandidateIds(value));
  }
  for (const value of [null, 'a', [1]]) assert.throws(() => validateReviewCandidateIds(value));
});
