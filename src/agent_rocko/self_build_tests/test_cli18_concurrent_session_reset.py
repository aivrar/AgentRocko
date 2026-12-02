"""CLI18: compare-and-clear resetSession must not clobber a newer session.

Runs the real FirstPartyApplicationClient in Node against a mocked fetch. Two
overlapping stale-auth invokes that shared session1 must leave session2 intact
once Request A has re-bootstrapped. A no-arg reset still clears unconditionally.
A non-CSRF stream 403 must neither retry nor reset.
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

function deferred() {
  let resolve;
  const promise = new Promise((res) => { resolve = res; });
  return { promise, resolve };
}

const CSRF_403 = { ok: false, error: { code: 'ui.csrf_required', message: 'CSRF required' } };
const DENIED_403 = { ok: false, error: { code: 'permission_denied', message: 'denied' } };
const UNAUTH_401 = { ok: false, error: { code: 'unauthorized', message: 'expired' } };

function sessionJson(index) {
  return json(200, {
    schema_version: 1,
    session_id: sessionIds[index],
    csrf_token: tokens[index],
    api_prefix: '/api/ui/v1',
    expires_at_ms: 4102444800000,
    idle_timeout_seconds: 1800
  });
}

function harness(handler) {
  const calls = [];
  let sessions = 0;
  const fetchImpl = async (url, init) => {
    const headers = init.headers || {};
    calls.push({ url, method: init.method, csrf: headers[CSRF] ?? null });
    if (url === '/api/ui/session') {
      const index = sessions++;
      return sessionJson(index);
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

async function overlappingStaleInvokes(staleStatus, stalePayload) {
  const firstGates = new Map();
  const bothParked = deferred();
  let sessions = 0;
  const fetchImpl = async (url, init) => {
    const headers = init.headers || {};
    if (url === '/api/ui/session') {
      const index = sessions++;
      return sessionJson(index);
    }
    if ((url === '/api/ui/v1/status-a' || url === '/api/ui/v1/status-b') && !firstGates.has(url)) {
      const gate = deferred();
      firstGates.set(url, gate);
      if (firstGates.size === 2) bothParked.resolve();
      await gate.promise;
      return json(staleStatus, stalePayload);
    }
    return json(200, { ok: true, result: { csrf: headers[CSRF] ?? null } });
  };
  const client = new FirstPartyApplicationClient({ fetchImpl });
  const promiseA = client.invoke('/status-a');
  const promiseB = client.invoke('/status-b');
  await bothParked.promise;
  firstGates.get('/api/ui/v1/status-a').resolve();
  const resultA = await promiseA;
  assert.deepEqual(resultA, { csrf: tokens[1] });
  assert.equal(sessions, 2, 'Request A must finish re-bootstrap to session2 before Request B resolves');
  firstGates.get('/api/ui/v1/status-b').resolve();
  const resultB = await promiseB;
  assert.deepEqual(resultB, { csrf: tokens[1] }, 'Request B retry must use session2 directly');
  assert.equal(sessions, 2, 'session2 must not be clobbered');
  const later = await client.invoke('/status-c');
  assert.deepEqual(later, { csrf: tokens[1] });
  assert.equal(sessions, 2, 'a later invoke must still use session2');
}
'''


def run_node(test, body):
    script = (PRELUDE + body).replace("MODULE_URL", repr(MODULE))
    result = subprocess.run(
        javascript_test_command() + ["--input-type=module"],
        input=script, text=True, capture_output=True, timeout=30,
    )
    test.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-3000:])


class Cli18ConcurrentSessionResetTests(unittest.TestCase):
    def test_overlapping_invoke_stale_auth_does_not_clobber_fresh_session(self):
        run_node(self, r'''
await overlappingStaleInvokes(403, CSRF_403);
await overlappingStaleInvokes(401, UNAUTH_401);
''')

    def test_reset_session_without_argument_clears_unconditionally(self):
        run_node(self, r'''
for (const reset of [
  (client) => client.resetSession(),
  (client) => client.resetSession(null),
]) {
  const h = harness((n, call) => json(200, { ok: true, result: { csrf: call.csrf } }));
  const first = await h.client.invoke('/status');
  assert.deepEqual(first, { csrf: tokens[0] });
  assert.equal(h.sessionCount(), 1);
  reset(h.client);
  const second = await h.client.invoke('/status');
  assert.deepEqual(second, { csrf: tokens[1] });
  assert.equal(h.sessionCount(), 2, 'no-arg and explicit null resetSession must re-bootstrap');
}

const disposed = harness((n, call) => json(200, { ok: true, result: { csrf: call.csrf } }));
const beforeDispose = await disposed.client.invoke('/status');
assert.deepEqual(beforeDispose, { csrf: tokens[0] });
assert.equal(disposed.sessionCount(), 1);
assert.equal(disposed.client.dispose(), true);
assert.equal(disposed.client.disposed, true);
await assert.rejects(
  disposed.client.invoke('/status'),
  (error) => error instanceof ApplicationClientError && error.code === 'ui.client_disposed'
);
''')

    def test_stream_non_csrf_403_does_not_retry_or_reset(self):
        run_node(self, r'''
for (const options of [{}, { method: 'POST', body: { ping: true } }]) {
  let mode = 'deny';
  const h = harness((n, call) => mode === 'deny' ? json(403, DENIED_403) : json(200, { ok: true, result: { csrf: call.csrf } }));
  await assert.rejects(
    h.client.stream('/events', options),
    (error) => error instanceof ApplicationClientError && error.status === 403 && error.code === 'permission_denied'
  );
  assert.equal(h.apiCalls().length, 1, 'non-CSRF stream 403 must not retry');
  mode = 'ok';
  const next = await h.client.invoke('/status');
  assert.equal(h.sessionCount(), 1, 'non-CSRF stream 403 must not reset the session');
  assert.deepEqual(next, { csrf: tokens[0] });
}
''')


def test_cli18_concurrent_session_reset():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Cli18ConcurrentSessionResetTests)
    result = unittest.TestResult()
    suite.run(result)
    if result.testsRun < 1:
        raise AssertionError("CLI18 concurrent session reset tests did not run")
    if not result.wasSuccessful():
        details = []
        for case, traceback_text in list(result.failures) + list(result.errors):
            details.append(f"{case}\n{traceback_text}")
        raise AssertionError("\n".join(details))


if __name__ == "__main__":
    unittest.main()
