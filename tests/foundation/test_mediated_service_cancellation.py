"""The application bridge must retain the host's composed cancellation signal."""
import threading
import time

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceDefinition, ApplicationServiceRegistry,
)
from agent_rocko.model_cancellation import CombinedCancellationSignal
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from .test_mediated_application_services import _status


def test_application_bridge_preserves_live_composed_cancellation(tmp_path):
    event = threading.Event()
    class Signal:
        def is_set(self):
            return event.is_set()
    signal = Signal()
    observed = []
    services = ApplicationServiceRegistry()
    services.declare(ApplicationServiceDefinition('system.health', 'Read current state.',
        required_scopes=('system:read',), supports_cancellation=True))
    def read(context, _payload):
        assert not context.cancelled()
        event.set()
        observed.append(context.cancelled())
        return {'cancelled': context.cancelled()}
    services.bind('system.health', read, lambda: _status('system.health'))
    services.freeze()
    tools = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/rocko'))
    context = MediatedToolContext(workspace_root=tmp_path, operation_id='cancel-op', workload_id='cancel-work',
        invocation_id='cancel-call', lease_id='cancel-lease', fencing_token=1,
        started_at_ns=time.time_ns(), cancellation=signal)
    tools.resolve('application.system.health', '1.0.0').handler(context, {'payload_json': '{}'})
    assert observed == [True], 'Bridge discarded the host cancellation signal during service execution'


def test_context_keeps_transport_event_and_combines_read_only_host_signal():
    transport, source = threading.Event(), threading.Event()
    signal = CombinedCancellationSignal(source)
    context = ApplicationServiceContext('context-cancel', ApplicationPrincipal.internal('user', ('system:read',)),
        cancel_event=transport, cancel_signal=signal)
    assert context.cancel_event is transport and context.cancel_signal is signal
    assert not context.cancelled()
    source.set()
    assert context.cancelled() and not transport.is_set()
    source.clear()
    transport.set()
    assert context.cancelled() and not source.is_set()


@pytest.mark.parametrize('invalid', [True, 1, 'cancel', object()])
def test_context_rejects_non_signal_objects(invalid):
    with pytest.raises(TypeError, match='cancel_signal'):
        ApplicationServiceContext('bad-signal', ApplicationPrincipal.internal('user', ('system:read',)),
            cancel_signal=invalid)
