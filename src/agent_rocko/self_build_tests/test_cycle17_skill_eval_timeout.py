from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


class SkillEvalTimeoutTests(unittest.TestCase):
    def test_evaluate_skill_candidate_gets_long_timeout(self):
        """Only run_operation and evaluate_skill_candidate get the 15 minute timeout."""
        module = (Path(__file__).resolve().parents[1] / 'ui' / 'governance-client.js').as_uri()
        script = r'''
import assert from 'node:assert/strict';
const { GovernanceClient } = await import(MODULE_URL);
const calls = [];
const client = new GovernanceClient({ async invoke(path, options) { calls.push([path, options]); return {}; } });
const last = () => calls[calls.length - 1];
const artifact = 'skill.strict-json-reply.01b01ccf11bcce21';
await client.manageOrchestrator({ action: 'evaluate_skill_candidate', capsule_id: 'rocko', artifact_id: artifact, model_route_ref: 'model-route:lfm3-1p7b-3060', run_id: 'run-1' });
assert.equal(last()[0], '/orchestrators/actions');
assert.equal(last()[1].timeoutMs, 15 * 60 * 1000);
await client.manageOrchestrator({ action: 'admit_failure_case', capsule_id: 'rocko', workflow_id: 'c11-c1-skill-suite-evaluator', expected_revision: 1, split: 'held_out' });
assert.equal(Object.hasOwn(last()[1], 'timeoutMs'), false);
await client.manageOrchestrator({ action: 'qualify_skill_candidate', capsule_id: 'rocko', artifact_id: artifact, run_id: 'run-1', failure_case_ids: ['case-1'] });
assert.equal(Object.hasOwn(last()[1], 'timeoutMs'), false);
await client.manageOrchestrator({ action: 'run_operation', operation_id: 'operation-1', run_id: 'run-1', max_workers: 2 });
assert.equal(last()[1].timeoutMs, 15 * 60 * 1000);
'''.replace('MODULE_URL', repr(module))
        result = subprocess.run(
            javascript_test_command() + ['--input-type=module'],
            input=script, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-2000:])


if __name__ == '__main__':
    unittest.main()
