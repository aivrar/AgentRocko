"""CLI16: a stale CSRF token (403 ui.csrf_required) resets the first-party UI session.

Runs the real FirstPartyApplicationClient in Node against a mocked fetch. A tab whose
in-memory CSRF token no longer matches the server must drop its session, re-bootstrap
once for idempotent reads, never replay mutations, and leave ordinary 403s alone.
"""

from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


MODULE = (Path(__file__).resolve().parents[1] / "ui" / "application-client.js").as_uri()

PRELUDE = r'''
import assert from 'node:assert/strict';
const { FirstPartyApplicationClient, ApplicationClientError } = await import(MODULE_URL);

const CSRF = 'X-Agent-Rocko-CSRF';
const tokens = ['A'.repeat(43), 'B'.repeat(43), 'C'.repeat(43), 'D'.repeat(43)];
const sessionIds = ['ui-' + '1'.repeat(32), 'ui-' + '2'.repeat(32), 'ui-' + '3'.repeat(32), 'ui-' + '4'.repeat(32)];
const encoder = new TextEncoder();

function json(status, payload) {
  const text = JSON.stringify(payload);
  return new Response(text, {
    status,
    headers: { 'Content-Type': 'application/json', 'Content-Length': String(encoder.encode(text).byteLength) }
  });
}

function emptyJson(status) {
  return new Response('', { status, headers: { 'Content-Type': 'application/json', 'Content-Length': '0' } });
}

function sse(result) {
  const text = 'event: response.completed\ndata: ' + JSON.stringify({ ok: true, status: 200, result }) + '\n\n';
  return new Response(text, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}

const CSRF_403 = { ok: false, error: { code: 'ui.csrf_required', message: 'CSRF required' } };
const DENIED_403 = { ok: false, error: { code: 'permission_denied', message: 'Denied' } };

function harness(handler) {
  const calls = [];
  let sessions = 0;
  const fetchImpl = async (url, init) => {
    const headers = init.headers || {};
    calls.push({ url, method: init.method, csrf: headers[CSRF] ?? null });
    if (url === '/api/ui/session') {
      const index = sessions++;
      return json(200, {
        schema_version: 1,
        session_id: sessionIds[index],
        csrf_token: tokens[index],
        api_prefix: '/api/ui/v1',
        expires_at_ms: 4102444800000,
        idle_timeout_seconds: 1800
      });
    }
    const apiCalls = calls.filter((call) => call.url !== '/api/ui/session');
    return handler(apiCalls.length, { url, method: init.method, csrf: headers[CSRF] ?? null });
  };
  const client = new FirstPartyApplicationClient({ fetchImpl });
  return {
    client,
    calls,
    sessionCount: () => sessions,
    apiCalls: () => calls.filter((call) => call.url !== '/api/ui/session')
  };
}
'''


def run_node(test, body):
    script = (PRELUDE + body).replace("MODULE_URL", repr(MODULE))
    result = subprocess.run(
        javascript_test_command() + ["--input-type=module"],
        input=script, text=True, capture_output=True, timeout=30,
    )
    test.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-3000:])


class Cli16CsrfSessionResetTests(unittest.TestCase):
    def test_invoke_get_csrf_403_resets_session_and_retries_once(self):
        run_node(self, r'''
const h = harness((n, call) => n === 1 ? json(403, CSRF_403) : json(200, { ok: true, result: { csrf: call.csrf } }));
const result = await h.client.invoke('/status');
assert.deepEqual(result, { csrf: tokens[1] });
assert.equal(h.sessionCount(), 2, 'a fresh session must be bootstrapped');
assert.deepEqual(h.apiCalls().map((c) => c.csrf), [tokens[0], tokens[1]]);

// Retry cap: a GET that keeps hitting 403 ui.csrf_required is retried exactly once.
const capped = harness(() => json(403, CSRF_403));
await assert.rejects(capped.client.invoke('/status'), (error) => {
  assert.ok(error instanceof ApplicationClientError);
  assert.equal(error.status, 403);
  assert.equal(error.code, 'ui.csrf_required');
  return true;
});
assert.equal(capped.apiCalls().length, 2, 'retry at most once');
assert.equal(capped.sessionCount(), 2);
''')

    def test_invoke_post_csrf_403_resets_session_without_replay(self):
        run_node(self, r'''
let mode = 'csrf';
const h = harness((n, call) => {
  if (mode === 'csrf') return json(403, CSRF_403);
  return json(200, { ok: true, result: { csrf: call.csrf } });
});
await assert.rejects(h.client.invoke('/settings', { method: 'POST', body: { value: 1 } }), (error) => {
  assert.ok(error instanceof ApplicationClientError);
  assert.equal(error.status, 403);
  assert.equal(error.code, 'ui.csrf_required');
  return true;
});
assert.equal(h.apiCalls().filter((c) => c.method === 'POST').length, 1, 'POST must never be replayed');
assert.equal(h.sessionCount(), 1);
mode = 'ok';
const result = await h.client.invoke('/settings', { method: 'POST', body: { value: 2 } });
assert.equal(h.sessionCount(), 2, 'next explicit call re-bootstraps the session');
assert.deepEqual(result, { csrf: tokens[1] });
''')

    def test_invoke_get_non_csrf_403_keeps_session_and_does_not_retry(self):
        run_node(self, r'''
for (const make of [() => json(403, DENIED_403), () => emptyJson(403), () => json(403, { ok: false, error: 'ui.csrf_required' })]) {
  let mode = 'deny';
  const h = harness((n, call) => mode === 'deny' ? make() : json(200, { ok: true, result: { csrf: call.csrf } }));
  await assert.rejects(h.client.invoke('/status'), (error) => {
    assert.ok(error instanceof ApplicationClientError);
    assert.equal(error.status, 403);
    return true;
  });
  assert.equal(h.apiCalls().length, 1, 'ordinary 403 must not be retried');
  mode = 'ok';
  const result = await h.client.invoke('/status');
  assert.equal(h.sessionCount(), 1, 'ordinary 403 must not reset the session');
  assert.deepEqual(result, { csrf: tokens[0] });
}
''')

    def test_stream_get_csrf_403_resets_session_and_retries_once(self):
        run_node(self, r'''
const h = harness((n, call) => n === 1 ? json(403, CSRF_403) : sse({ csrf: call.csrf }));
const streamed = await h.client.stream('/events');
assert.deepEqual(streamed.result, { csrf: tokens[1] });
assert.equal(h.sessionCount(), 2);
assert.deepEqual(h.apiCalls().map((c) => c.csrf), [tokens[0], tokens[1]]);

// Non-GET stream: reset the session but never replay.
let mode = 'csrf';
const p = harness((n, call) => mode === 'csrf' ? json(403, CSRF_403) : sse({ csrf: call.csrf }));
await assert.rejects(
  p.client.stream('/orchestrators/chat', { method: 'POST', body: { action: 'send' } }),
  (error) => error instanceof ApplicationClientError && error.status === 403 && error.code === 'ui.csrf_required'
);
assert.equal(p.apiCalls().length, 1, 'non-GET stream must never be replayed');
mode = 'ok';
const next = await p.client.stream('/events');
assert.equal(p.sessionCount(), 2, 'non-GET stream 403 ui.csrf_required resets the session');
assert.deepEqual(next.result, { csrf: tokens[1] });

// Non-CSRF 403 on a GET stream: no reset, no retry.
const d = harness(() => json(403, DENIED_403));
await assert.rejects(d.client.stream('/events'), (error) => error.status === 403 && error.code === 'permission_denied');
assert.equal(d.apiCalls().length, 1);
assert.equal(d.sessionCount(), 1);
''')

    def test_cancel_request_csrf_403_resets_session_without_replay(self):
        run_node(self, r'''
for (const [payload, expectReset] of [[CSRF_403, true], [DENIED_403, false]]) {
  let mode = 'ok';
  const h = harness((n, call) => {
    if (call.url === '/api/ui/session/cancel') return json(403, payload);
    return json(200, { ok: true, result: { csrf: call.csrf } });
  });
  await h.client.invoke('/status');
  assert.equal(h.sessionCount(), 1);
  await assert.rejects(
    h.client.cancelRequest({ requestId: 'ui-request-abc', sessionId: sessionIds[0] }),
    (error) => error instanceof ApplicationClientError && error.status === 403 && error.code === payload.error.code
  );
  assert.equal(h.apiCalls().filter((c) => c.url === '/api/ui/session/cancel').length, 1, 'cancel is never replayed');
  const result = await h.client.invoke('/status-again');
  assert.equal(h.sessionCount(), expectReset ? 2 : 1, `cancel reset for ${payload.error.code}`);
  assert.deepEqual(result, { csrf: expectReset ? tokens[1] : tokens[0] });
}
''')


if __name__ == "__main__":
    unittest.main()
