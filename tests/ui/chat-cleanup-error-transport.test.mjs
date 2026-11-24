import assert from 'node:assert/strict';
import test from 'node:test';
import { ApplicationClientError, FirstPartyApplicationClient } from '../../src/agent_rocko/ui/application-client.js';

test('unconfirmed Stop cleanup preserves the safe typed error without retrying', async () => {
  let posts = 0;
  const json = (value, status = 200) => {
    const body = JSON.stringify(value);
    return new Response(body, { status, headers: { 'Content-Type': 'application/json',
      'Content-Length': String(new TextEncoder().encode(body).length) } });
  };
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path, options) => {
    if (path === '/api/ui/session') return json({schema_version:1, session_id:`ui-${'a'.repeat(32)}`,
      csrf_token:'b'.repeat(43), api_prefix:'/api/ui/v1', expires_at_ms:9_000_000_000_000, idle_timeout_seconds:900});
    assert.equal(options.method, 'POST'); posts++;
    return json({ok:false, error:{code:'orchestrators.chat.cleanup_pending',
      message:'Resource cleanup could not be verified. Review request status before trying Stop again.'}}, 503);
  } });
  try {
    await assert.rejects(client.invoke('/orchestrators/chat', {method:'POST',
      body:{action:'cancel', capsule_id:'rocko', request_id:'request-1'}}),
      error => error instanceof ApplicationClientError && error.status === 503 &&
        error.code === 'orchestrators.chat.cleanup_pending' && /could not be verified/.test(error.message));
    assert.equal(posts, 1);
  } finally { client.dispose(); }
});
