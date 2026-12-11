import json
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent_rocko.endpoint_key_intake import import_chat_keys
from agent_rocko.javascript_runtime import javascript_test_command

EP = 'Endpoint: https://api.example.com/v1'
KEY = 'Zq7Lm2Xv9Rt4'
A, C = 'Aaaaaaaaaaa1', 'Ccccccccccc2'
NUL = chr(0)
POSITIVE = [EP + ' API key=' + KEY, EP + ' API key = ' + KEY, EP + ' API key is ' + KEY,
            EP + ' API key ' + KEY, EP + ' API key: ' + KEY, EP + '\nAPI key = ' + KEY + '.']
NEGATIVE = ['How do I get an API key?', 'My API key is broken',
            'An API key is required for https://example.com/v1',
            'Endpoint: https://example.com/v1 My API key configuration is broken']
REJECTED = [EP + ' API key = ' + v for v in
            ('Abcdefghijkl', '123456789012', 'Ab1', 'https://x.example.com/a1b2c3', KEY + '\x1fTail', KEY + NUL + 'Tail')]
REJECTED += [EP + ' API key is ' + 'Abcdefghijkl', EP + ' API key ' + '123456789012',
             EP + ' API key =https://x.example.com/a1b2c3', EP + ' API key is:https://x.example.com/a1b2c3']
NBSP = ['Endpoint:\u00a0https://api.example.com/v1\u00a0API\u00a0key\u00a0=\u00a0' + KEY + '\ufeff',
        'Endpoint:\ufeffhttps://api.example.com/v1 API key is ' + KEY]
AMBIGUOUS = [EP + ' API key = ' + KEY + ' API key is ' + C,
             'Groq key: ' + A + '\nGroq key: ' + C + '\n' + EP + ' API key = ' + A,
             'GROQ_API_KEY=' + A + '\nGROQ_API_KEY=' + C + '\n' + EP + ' API key = ' + A,
             'GROQ_API_KEY=' + A + '\nGroq key: ' + C + '\n' + EP + ' API key = ' + A]


class _Credentials:
    def __init__(self):
        self.saved = []

    def list(self):
        return []

    def get_for_endpoint(self, ref, provider=None, base_url=None):
        return None

    def save(self, provider, name, secret, base_url=None, expected_version=None, before_commit=None):
        self.saved.append((provider, name, secret, base_url))


def _context():
    principal = SimpleNamespace(authenticated=True, remote=False, transport='http',
                                principal_id='first-party-ui:test')
    return SimpleNamespace(principal=principal, mediated_workload_id=None,
                           cancelled=lambda: False, deadline_expired=lambda: False)


class EndpointKeySeparatorTests(unittest.TestCase):
    def run_intake(self, prompt):
        manager = SimpleNamespace(credentials=_Credentials())
        try:
            return import_chat_keys(manager, _context(), prompt), manager.credentials.saved, None
        except ValueError as error:
            return None, manager.credentials.saved, error
        except Exception as error:  # legacy failure must be an assertion, not an error
            self.fail('unexpected %r for %r' % (error, prompt))

    def accepted(self, prompt, secret):
        result, saved, error = self.run_intake(prompt)
        self.assertIsNone(error, (prompt, error))
        self.assertEqual([row[2] for row in saved], [secret], prompt)
        self.assertNotIn(secret, result['prompt'], prompt)
        return result

    def refused(self, prompt):
        result, saved, error = self.run_intake(prompt)
        self.assertIsNotNone(error, prompt)
        self.assertEqual(saved, [], prompt)

    def test_python_accepts_separators(self):
        for prompt in POSITIVE + NBSP:
            self.accepted(prompt, KEY)
        result = self.accepted(EP + ' API key is ' + KEY + '.', KEY)
        self.assertIn('Saved credential:', result['prompt'])

    def test_python_rejects(self):
        for prompt in NEGATIVE + REJECTED + AMBIGUOUS:
            self.refused(prompt)
        self.refused(EP + ' API key = ' + KEY + ' API key is ' + C)

    def test_python_env_only_keeps_prose(self):
        result = self.accepted('GROQ_API_KEY=' + A + '\nAPI key is ' + A, A)
        self.assertIn('API key is [saved API key]', result['prompt'])
        self.assertNotIn('Saved credential:', result['prompt'])

    def test_non_local_ui_principal_reports_endpoints_local_ui_required(self):
        from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceError

        saved = []
        manager = SimpleNamespace(
            store=SimpleNamespace(save=lambda **kw: saved.append(kw)),
            credentials=SimpleNamespace(save=lambda **kw: saved.append(kw)),
        )
        non_ui_ctx = SimpleNamespace(
            principal=ApplicationPrincipal('api-client', 'http', ('models:manage',), True, False),
            mediated_workload_id=None,
        )
        with self.assertRaises(ApplicationServiceError) as raised:
            import_chat_keys(manager, non_ui_ctx, EP + ' API key: ' + KEY)
        self.assertEqual(raised.exception.code, 'models.endpoints.local_ui_required')
        self.assertEqual(raised.exception.status, 403)
        self.assertNotIn('Hugging Face', raised.exception.message)
        self.assertEqual(saved, [])

    def test_javascript_behavior(self):
        ui = Path(__file__).resolve().parents[1] / 'ui'
        data = json.dumps({'positive': POSITIVE + NBSP, 'negative': NEGATIVE + REJECTED, 'key': KEY, 'a': A, 'c': C})
        script = r'''
import assert from 'node:assert/strict';
const mod = await import(new URL('endpoint-key-intake.js', UI_URL).href);
const {needsEndpointKeyIntake: needs, maskEndpointKeys: mask} = mod;
const d = DATA;
const ep = 'Endpoint: https://api.example.com/v1';
for (const p of d.positive) {
  assert.equal(needs(p), true, p);
  assert.equal(needs(p), true, 'repeatable ' + p);
  assert.ok(!mask(p).includes(d.key), mask(p));
}
for (const p of d.negative) assert.equal(needs(p), false, JSON.stringify(p));
assert.equal(mask('How do I get an API key?'), 'How do I get an API key?');
assert.equal(needs(ep + ' API key = ' + d.key + ' API key is ' + d.c), true);
assert.ok(!/Zq7Lm2Xv9Rt4|Ccccccccccc2/.test(mask(ep + ' API key = ' + d.key + ' API key is ' + d.c)));
for (const p of ['GROQ_API_KEY=' + d.a + '\nGROQ_API_KEY=' + d.c + '\nGroq key: ' + d.a + '\nGroq key: ' + d.c,
    'GROQ_API_KEY=' + d.a + '\nGroq key: ' + d.c + '\n' + ep + ' API key = ' + d.a,
    'Groq key: ' + d.a + ' repeated ' + d.a + '\n' + ep + ' API key = ' + d.c + ' and ' + d.c]) {
  assert.equal(needs(p), true, p);
  const masked = mask(p);
  assert.ok(!masked.includes(d.a) && !masked.includes(d.c), masked);
  assert.equal(needs(p), true, 'lastIndex must not stay advanced');
}
const colon = ep + ' API key: ' + d.key + ' again ' + d.key;
assert.ok(!mask(colon).includes(d.key));
assert.ok(mask(ep + ' API key = ' + d.key).includes('[saving API key]'));
const nul = ep + ' API key = ' + d.key + String.fromCharCode(0) + 'Tail';
assert.equal(needs(nul), false);
assert.equal(mask(nul), nul);
'''.replace('UI_URL', json.dumps(ui.as_uri() + '/')).replace('DATA', data)
        result = subprocess.run(javascript_test_command() + ['--input-type=module'],
                                input=script, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])
