"""Validate real supervisor DTOs with the shipped browser client, without a model."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from tests.foundation.test_omni_cold_memory import prepared, configuration
from tests.foundation.test_omni_private_worker import _configuration


@pytest.mark.parametrize('cold', [False, True])
def test_real_worker_status_and_list_reach_browser_client(tmp_path, cold):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is needed for the actual browser client contract')
    manager, model, manifest, broker = prepared(tmp_path)
    worker = manager._supervisor(configuration() if cold else _configuration())
    status = worker.status()
    client = (Path(__file__).resolve().parents[2] / 'src/agent_rocko/ui/omni-client.js').as_uri()
    script = '''
import assert from 'node:assert/strict';
const {OmniClient} = await import(process.argv[1]);
const status = JSON.parse(process.argv[2]);
const make = (value) => new OmniClient({invoke: async (_, options) => options.body.action === 'worker_list'
 ? {schema_version:1, workers:[value],maximum_workers:32,private_port_range:[18400,18463]} : value});
assert.deepEqual(await make(status).workerStatus(status.worker_id),status);
assert.equal((await make(status).workers()).workers.length,1);
const legacy = {...status}; delete legacy.memory_estimate;
await make(legacy).workerStatus(legacy.worker_id);
await assert.rejects(make({...status,unexpected:1}).workerStatus(status.worker_id));
await assert.rejects(make({...status,memory_estimate:{cpu_memory_mb:-1}}).workerStatus(status.worker_id));
if (status.memory_estimate) {
 for (const change of [{cpu_memory_mb:-1},{checkpoint_bytes:Infinity},{weight_files:65},
                       {inventory_sha256:'bad'},{direct_gpu:'yes'}]) {
  await assert.rejects(make({...status,memory_estimate:{...status.memory_estimate,...change}}).workerStatus(status.worker_id));
 }
 const prior={...status.memory_estimate,method:'checkpoint_pages_plus_dtype_estimate_15_percent_and_runtime'};
 delete prior.direct_gpu; delete prior.host_tensor_bytes_estimate; delete prior.workspace_bytes_estimate;
 await make({...status,memory_estimate:prior}).workerStatus(status.worker_id);
}
console.log('actual supervisor DTO, list, legacy and malformed boundaries passed');
'''
    result = subprocess.run([node, '--input-type=module', '-e', script, client, json.dumps(status)],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert broker.snapshot()['active_count'] == 0
