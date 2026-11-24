"""Concrete provider-pool regressions; no model or process execution."""

import json
import tempfile
import unittest
from pathlib import Path

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute
from agent_rocko.resource_authority import ResourceAuthorityState, reserve
from agent_rocko.resource_contracts import (
    AdmissionClass,
    ReservationRequest,
    ResourceBudget,
    ResourceVector,
)
from agent_rocko.resource_governed_execution import HarnessResourceGovernor


def vector(*, providers=None, **host):
    values = dict(
        cpu_millicores=0,
        ram_bytes=0,
        process_slots=0,
        io_read_bytes_per_second=0,
        io_write_bytes_per_second=0,
        vram_bytes_by_device={},
        network_receive_bytes_per_second=0,
        network_send_bytes_per_second=0,
        provider_slots_by_provider={} if providers is None else providers,
    )
    values.update(host)
    return ResourceVector(**values)


def native_budget():
    return ResourceBudget(
        total=vector(providers={'codex': 2, 'grok': 1}),
        interactive_reserve=vector(providers={'codex': 1}),
        recovery_reserve=vector(),
    )


def joint_budget():
    return ResourceBudget(
        total=vector(providers={'grok': 12}),
        interactive_reserve=vector(providers={'grok': 4}),
        recovery_reserve=vector(providers={'grok': 4}),
    )


def request(request_id, admission_class, resources):
    return ReservationRequest(
        request_id=request_id,
        admission_class=AdmissionClass(admission_class),
        requested=resources,
    )


class _Executor:
    def __init__(self, route):
        self.route = route

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        raise AssertionError('resource_request must not execute the model')


def _governor(tmp, phase_vector):
    return HarnessResourceGovernor(
        GlobalResourceBroker(Path(tmp) / 'resource.sqlite3', native_budget()),
        owner_instance_id='instance-1',
        phase_resources={
            'chat': phase_vector,
            'worker': phase_vector,
            'reviewer': phase_vector,
        },
    )


class ProviderSlotPoolTests(unittest.TestCase):
    def test_joint_floor_regression(self):
        for occupied, protected in (
            ('interactive', 'recovery'),
            ('recovery', 'interactive'),
        ):
            with self.subTest(occupied=occupied):
                state = ResourceAuthorityState(joint_budget())
                for request_id, admission_class in (
                    ('occupied', occupied), ('batch', 'batch'),
                ):
                    decision, state = reserve(
                        state, request(request_id, admission_class, vector(providers={'grok': 4}))
                    )
                    self.assertTrue(decision.admitted)
                denied, unchanged = reserve(
                    state, request('extra', occupied, vector(providers={'grok': 4}))
                )
                self.assertFalse(denied.admitted)
                self.assertEqual(json.loads(denied.reason)['code'], 'insufficient_resources')
                self.assertEqual(unchanged.as_dict(), state.as_dict())
                admitted, _ = reserve(
                    unchanged, request('protected', protected, vector(providers={'grok': 4}))
                )
                self.assertTrue(admitted.admitted)

    def test_alternate_provider_admission(self):
        phase_vector = vector(providers={'codex': 1})
        with tempfile.TemporaryDirectory() as tmp:
            built = _governor(tmp, phase_vector).resource_request(
                _Executor(
                    ModelRoute(
                        'grok',
                        'https://example.com/grok',
                        'grok',
                        'remote_allowed',
                    )
                ),
                ModelRequest('chat-grok', (ModelMessage('user', 'hello'),)),
                phase='chat',
                operation_id='chat-operation',
                workload_id='chat-workload',
            )
        self.assertEqual(
            dict(built.requested.provider_slots_by_provider),
            {'grok': 1},
        )
        state = ResourceAuthorityState(native_budget())
        decision, state = reserve(
            state,
            ReservationRequest(
                request_id=built.request_id,
                admission_class=built.admission_class,
                requested=built.requested,
            ),
        )
        self.assertTrue(decision.admitted)
        self.assertEqual(
            dict(state.reservations[built.request_id].reserved.provider_slots_by_provider),
            {'grok': 1},
        )
        denied, _ = reserve(
            state, request('batch-grok', 'batch', vector(providers={'grok': 1}))
        )
        self.assertFalse(denied.admitted)

    def test_unknown_remote_provider_denied(self):
        phase_vector = vector(providers={'codex': 1})
        with tempfile.TemporaryDirectory() as tmp:
            built = _governor(tmp, phase_vector).resource_request(
                _Executor(
                    ModelRoute(
                        'unknown.remote',
                        'https://example.com/unknown',
                        'unknown',
                        'remote_allowed',
                    )
                ),
                ModelRequest('unknown-remote', (ModelMessage('user', 'hello'),)),
                phase='chat',
                operation_id='unknown-operation',
                workload_id='unknown-workload',
            )
        self.assertEqual(
            dict(built.requested.provider_slots_by_provider),
            {'unknown.remote': 1},
        )
        denied, _ = reserve(
            ResourceAuthorityState(native_budget()),
            ReservationRequest(
                request_id=built.request_id,
                admission_class=built.admission_class,
                requested=built.requested,
            ),
        )
        self.assertFalse(denied.admitted)
        self.assertEqual(json.loads(denied.reason)['code'], 'unknown_provider_slot')


if __name__ == '__main__':
    unittest.main()
