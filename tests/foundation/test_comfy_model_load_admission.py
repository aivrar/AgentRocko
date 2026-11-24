from pathlib import Path

import pytest

from agent_rocko.comfy_api import ComfyApiRequestError, ComfyPrivateApiClient
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict, ComfyWorkflowRuntime
from agent_rocko.creative_resource_leases import CreativeResourceLeaseAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget
from tests.foundation.test_comfy_api import PNG, WORKFLOW, _server
from tests.foundation.test_comfy_workflow_resources import _Instances, _vector


def setup(tmp_path: Path, port, client_factory=ComfyPrivateApiClient):
    broker = GlobalResourceBroker(tmp_path / 'broker.sqlite3',
                                  ResourceBudget(_vector(4000), _vector(100), _vector(100)))
    authority = CreativeResourceLeaseAuthority(tmp_path / 'creative.sqlite3', broker,
                                               owner_instance_id='test-owner')
    store = DurableJobDocumentStore(tmp_path / 'operations.sqlite3')
    runtime = ComfyWorkflowRuntime(store, ProductArtifactStore(tmp_path / 'artifacts'), _Instances(port),
                                  resource_authority=authority, resource_vector=_vector(1000),
                                  client_factory=client_factory)
    return runtime, broker, authority, store


def submit(runtime, name='first'):
    return runtime.submit(WORKFLOW, operation_id=name, owner_id='owner', idempotency_key=name)


def test_graph_holds_load_phase_until_terminal_history_and_queue_absence(tmp_path):
    with _server() as (state, port):
        runtime, broker, authority, store = setup(tmp_path, port)
        submit(runtime)
        receipt = authority.get('first').receipt
        assert broker.model_load_phase(receipt)
        with pytest.raises(ComfyWorkflowConflict, match='host_pressure_loading'):
            submit(runtime, 'second')
        assert state.prompt_count == 1
        state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {
            '2': {'images': [{'filename': 'result.png', 'subfolder': '', 'type': 'output'}]},
        }}
        state.view_content = PNG
        with pytest.raises(ComfyWorkflowConflict, match='execution queue'):
            runtime.refresh('first')
        assert broker.model_load_phase(receipt)
        assert store.load('first').document['state'] == 'completed'
        state.running = []
        assert runtime.refresh('first').state == 'completed'
        assert broker.model_load_phase(receipt) is None
        submit(runtime, 'second')  # Pre-reservation refusal did not poison its identity.
        assert state.prompt_count == 2
        assert broker.model_load_phase(authority.get('second').receipt)


@pytest.mark.parametrize('status', [400, None])
def test_known_rejection_settles_but_lost_response_retains_across_restart(tmp_path, status):
    class Client(ComfyPrivateApiClient):
        def submit(self, *args, **kwargs):
            raise ComfyApiRequestError('submission outcome', status=status)

    with _server() as (_, port):
        runtime, broker, authority, store = setup(tmp_path, port, Client)
        with pytest.raises(ComfyApiRequestError):
            submit(runtime)
        receipt = authority.get('first').receipt
        assert (broker.model_load_phase(receipt) is not None) is (status is None)
        restarted, reopened, _, _ = setup(tmp_path, port, Client)
        assert (reopened.model_load_phase(receipt) is not None) is (status is None)
        assert restarted.operation('first').jobs[0].state == ('indeterminate' if status is None else 'failed')


def test_pressure_at_last_preflight_prevents_submit_and_releases_own_phase(tmp_path):
    with _server() as (state, port):
        runtime, broker, authority, _ = setup(tmp_path, port)
        observations = []

        def pressure(request):
            observations.append(request)
            return None if len(observations) == 1 else 'host_pressure_ram: wait'

        broker.pressure_guard = pressure
        with pytest.raises(ComfyWorkflowConflict, match='host_pressure_ram'):
            submit(runtime)
        assert state.prompt_count == 0
        receipt = authority.get('first').receipt
        assert broker.model_load_phase(receipt) is None
        assert authority.get('first').status == 'released'
