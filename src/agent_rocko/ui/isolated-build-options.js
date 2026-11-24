// Shared validation for explicit saved-candidate review permission.
export function validateReviewCandidateIds(value) {
  if (!Array.isArray(value) || value.length > 8
      || value.some((id) => typeof id !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/.test(id))
      || new Set(value).size !== value.length) {
    throw new TypeError('Enter up to 8 unique candidate IDs, one per line.');
  }
  return [...value];
}

export function parseReviewCandidateIds(text) {
  if (typeof text !== 'string' || text.length > 2048) {
    throw new TypeError('Saved candidate IDs exceed the 2 KB input limit.');
  }
  return validateReviewCandidateIds(text.split(/\r?\n/).map((id) => id.trim()).filter(Boolean));
}
