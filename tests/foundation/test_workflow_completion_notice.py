"""Completion notice data and ordinary-chat notification lifecycle contracts."""

from dataclasses import FrozenInstanceError
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, operation_stream_id
from agent_rocko.workflow_completion_notice import WorkflowCompletionNotice
from agent_rocko.conversation_authority import (
    ConversationAction, ConversationAuthorityState, TRANSITION_SUCCESSOR,
    apply_session_event, assistant_message, cancel_turn, fail_turn,
    notification_message, user_message,
)


def payload(**changes):
    return dict(dict(schema_version=1, workflow_id='workflow-test', owner_capsule_id='rocko',
                     status='accepted', reason='Completed with clear resources.',
                     current_operation_id='operation-test', round_count=1), **changes)


class WorkflowCompletionNoticeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / 'events'
        self.store = HarnessEventStore(self.database)
        self.session = SessionIdentity(
            schema_version=SESSION_IDENTITY_SCHEMA_VERSION, service_id='agent_rocko',
            build_id='build-test', instance_id='instance-test', session_id='session-test')
        self.sequence = 0

    def event(self, value=None, event_type='workflow.completion'):
        self.sequence += 1
        operation = 'completion-fixture-' + str(self.sequence)
        value = payload() if value is None else value
        return self.store.append_command(
            command_id='command-' + str(self.sequence),
            command={'event_type': event_type, 'payload': value},
            stream_id=operation_stream_id(self.session, operation), stream_kind='operation',
            session=self.session, operation_id=operation, correlation_id=operation,
            events=(HarnessEventSpec(event_type, value),),
        )[0]

    def notice(self, event, **changes):
        arguments = dict(owner_capsule_id='rocko', workflow_id='workflow-test')
        arguments.update(changes)
        return WorkflowCompletionNotice.from_event(event, **arguments)

    def test_exact_data_and_immutable_storage(self):
        event = self.event()
        notice = self.notice(event)
        expected = dict(schema_version=1, origin='workflow.completion', instruction_authority=False,
                        source=dict(stream_id=event.stream_id, event_id=event.event_id,
                                    event_hash=event.event_hash), completion=payload())
        self.assertEqual(notice.as_dict(), expected)
        self.assertIs(notice.as_dict()['instruction_authority'], False)
        self.assertEqual(notice.content, json.dumps(expected, sort_keys=True,
                         separators=(',', ':'), ensure_ascii=False, allow_nan=False))
        self.assertLessEqual(len(notice.content.encode('utf-8')), 16384)
        changed = notice.as_dict()
        changed['source']['event_hash'] = '0' * 64
        changed['completion']['reason'] = 'changed'
        changed['instruction_authority'] = True
        self.assertEqual(notice.as_dict(), expected)
        with self.assertRaises(FrozenInstanceError):
            notice.content = '{}'
        for status in ('accepted', 'blocked', 'cancelled'):
            value = payload(status=status, current_operation_id=None, round_count=0)
            self.assertEqual(self.notice(self.event(value)).as_dict()['completion'], value)

    def test_reconstruction_and_identity_binding(self):
        event = self.event()
        notice = self.notice(event)
        reconstructed = HarnessEventStore(self.database).read_stream(event.stream_id)[0]
        self.assertEqual(self.notice(reconstructed), notice)
        material = json.dumps([event.stream_id, event.event_id, event.event_hash],
                              sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        self.assertEqual(notice.request_id, 'workflow-completion-' +
                         hashlib.sha256(material.encode('utf-8')).hexdigest())
        self.assertLessEqual(len(notice.request_id), 128)
        other = self.event()
        self.assertNotEqual(other.event_hash, event.event_hash)
        self.assertNotEqual(self.notice(other).request_id, notice.request_id)
        revised = self.event(payload(reason='Blocked by authorization.', status='blocked'))
        self.assertNotEqual(self.notice(revised).request_id, notice.request_id)

    def test_provenance_shape_and_constructor_guards(self):
        event = self.event()
        for changes in ({'owner_capsule_id': 'other'}, {'workflow_id': 'other'},
                        {'owner_capsule_id': True}, {'workflow_id': 'bad/id'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.notice(event, **changes)
        invalid = payload(extra=True)
        missing = payload(); del missing['reason']
        for value in (invalid, missing, payload(schema_version=True), payload(round_count=True),
                      payload(schema_version=1.0), payload(round_count=1.0),
                      payload(status='running')):
            event = self.event(value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.notice(event)
            with self.assertRaises(ValueError):
                WorkflowCompletionNotice(event=event, owner_capsule_id='rocko',
                                         workflow_id='workflow-test')
        with self.assertRaises(ValueError):
            self.notice(self.event(event_type='workflow.updated'))
        with self.assertRaises(ValueError):
            WorkflowCompletionNotice(event={}, owner_capsule_id='rocko', workflow_id='workflow-test')
        with self.assertRaises(TypeError):
            WorkflowCompletionNotice(content='{}', request_id='forged')

    def test_text_and_numeric_bounds(self):
        value = payload(workflow_id='w' * 128, owner_capsule_id='o' * 128,
                        reason='é' * 256, current_operation_id='x' * 256, round_count=5)
        notice = self.notice(self.event(value), workflow_id=value['workflow_id'],
                             owner_capsule_id=value['owner_capsule_id'])
        self.assertEqual(notice.as_dict()['completion'], value)
        for changes in ({'workflow_id': 'w' * 129}, {'owner_capsule_id': 'é'},
                        {'workflow_id': '_bad'}, {'reason': 'é' * 257}, {'reason': ' '},
                        {'reason': None}, {'current_operation_id': 'x' * 257},
                        {'current_operation_id': 'bad\noperation'},
                        {'current_operation_id': 'bad\u0085operation'},
                        {'current_operation_id': ''}, {'round_count': -1}, {'round_count': 18}):  # Source305: 0..17.
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.notice(self.event(payload(**changes)))

    def test_distinct_notification_lifecycle_and_existing_aliases(self):
        active = ConversationAuthorityState(self.session, status='active')
        self.assertIn('notification_message', ConversationAction)
        self.assertEqual(TRANSITION_SUCCESSOR['notification_message'], {'active': 'awaiting_reply'})
        self.assertIsNot(TRANSITION_SUCCESSOR['notification_message'],
                         TRANSITION_SUCCESSOR['user_message'])
        waiting, rejection = notification_message(active)
        self.assertIsNone(rejection)
        self.assertEqual(waiting.status, 'awaiting_reply')
        self.assertEqual(apply_session_event(active, 'notification_message'), (waiting, None))
        for finish in (assistant_message, cancel_turn, fail_turn):
            resumed, rejection = finish(waiting)
            self.assertIsNone(rejection)
            self.assertEqual(resumed.status, 'active')
        for status in ('idle', 'awaiting_reply', 'ended', 'failed'):
            result, rejection = notification_message(ConversationAuthorityState(self.session, status=status))
            self.assertIsNone(result)
            self.assertIsNotNone(rejection)
        for alias in ('user_message', 'user', 'message', 'user_turn'):
            self.assertEqual(apply_session_event(active, alias), user_message(active))
        result, rejection = apply_session_event(active, 'notification')
        self.assertIsNone(result)
        self.assertIsNotNone(rejection)
