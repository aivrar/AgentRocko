"""Behavioral admission and budget regressions for assembled authority context."""
import hashlib
import json
import unittest
from unittest.mock import patch

from agent_rocko.harness_routing import (
    HarnessPhaseRoute, HarnessRoleProfile, HarnessRoutingError,
    HarnessRoutingPolicy, HarnessSkill, compose_routed_model_prompt,
)
from agent_rocko.model_provider import (
    ModelMessage, ModelProviderError, ModelRequest, ModelRoute,
    OpenAICompatibleModelAdapter,
)


class AssembledAuthorizationContextTests(unittest.TestCase):
    def setUp(self):
        self.route = ModelRoute('fixture', 'http://127.0.0.1:1234', 'fixture')
        self.role = HarnessRoleProfile(
            'worker.fixture', '1.0.0', 'Preserve the admitted task pins.',
            ('repository.read',), ('fixture.inspect',),
        )
        self.skill = HarnessSkill(
            'fixture.inspect', '1.0.0', 'Inspect assigned evidence.',
            'Read only the assigned repository.', ('worker.fixture',),
            ('repository.read',),
        )
        self.policy = HarnessRoutingPolicy(
            'fixture.policy', '1.0.0', (self.role,), (self.skill,),
            (HarnessPhaseRoute('chat', self.role.role_id, (self.skill.skill_id,)),),
        )

    def bind(self, text):
        return self.policy.bind('chat', self.route, core_system_prompt=text)

    def compose(self, text, *messages):
        return compose_routed_model_prompt(
            self.bind(text), (ModelMessage('system', text), *messages),
        )

    def test_assembled_admitted_context_retains_every_authority_section(self):
        sections = (
            'Core instructions: ' + 'Keep user control. ' * 350,
            'Capsule authorization: ' + 'Read assigned evidence only. ' * 300,
            'Task authorization: ' + 'One isolated candidate; preserve pins. ' * 250,
        )
        self.assertTrue(all(len(section) < 16 * 1024 for section in sections))
        text = '\n\n'.join(sections)
        self.assertGreater(len(text), 16 * 1024)
        routed = self.compose(text, ModelMessage('user', 'Inspect this task.'))
        self.assertTrue(routed.messages[0].content.startswith(text + '\n\n'))
        for section in sections:
            self.assertIn(section, routed.messages[0].content)
        self.assertIn(self.role.instructions, routed.messages[0].content)
        self.assertIn(self.skill.instructions, routed.messages[0].content)
        self.assertEqual(routed.messages[-1], ModelMessage('user', 'Inspect this task.'))
        self.assertEqual(routed.binding.role.authorities, ('repository.read',))
        self.assertEqual(routed.binding.selected_skills, (self.skill,))
        self.assertEqual(routed.binding.route, self.route)
        self.assertEqual(routed.binding.core_system_sha256,
                         hashlib.sha256(text.encode('utf-8')).hexdigest())

    def test_ordinary_context_and_exact_receipt_hashes_are_stable(self):
        text = 'Core instructions.\n\nTask pin: task-17; read only.'
        first = self.compose(text, ModelMessage('user', 'Hello'))
        second = self.compose(text, ModelMessage('user', 'Hello'))
        self.assertEqual(first, second)
        encoded = json.dumps(
            [message.as_dict() for message in first.messages],
            ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'),
        ).encode('utf-8')
        self.assertEqual(first.encoded_bytes, len(encoded))
        self.assertEqual(first.message_sha256, hashlib.sha256(encoded).hexdigest())
        self.assertEqual(first.binding.core_system_sha256,
                         hashlib.sha256(text.encode('utf-8')).hexdigest())
        self.assertTrue(first.messages[0].content.startswith(text + '\n\n'))

    def test_individual_role_and_skill_instruction_limits_remain_strict(self):
        for kind, limit in (('role', 32 * 1024), ('skill', 32 * 1024)):
            for length in (limit, limit + 1):
                with self.subTest(length=length, kind=kind):
                    def construct():
                        if kind == 'role':
                            return HarnessRoleProfile('worker.limit', '1.0.0', 'x' * length, ())
                        return HarnessSkill('limit.skill', '1.0.0', 'Description',
                                            'x' * length, ('worker.limit',))
                    if length == limit:
                        self.assertEqual(len(construct().instructions), length)
                    else:
                        with self.assertRaises(ValueError):
                            construct()

    def test_empty_invalid_and_oversized_core_inputs_are_rejected(self):
        for text in ('', ' \n\t', None, 17, 'x' * (768 * 1024 + 1)):
            with self.subTest(kind=type(text).__name__):
                with self.assertRaises(ValueError):
                    self.bind(text)
        # Fewer characters than the request ceiling still exceed it in UTF-8.
        with self.assertRaises(ValueError):
            self.bind('\U0001f512' * 200_000)

    def test_complete_request_rejects_utf8_and_escaped_json_overflow(self):
        for core, user in (
            ('\U0001f512' * 190_000, 'u' * 32_000),
            ('Admitted core', '\x01' * 140_000),
            ('c' * 250_000, 'u' * 200_000),
        ):
            with self.subTest(core_length=len(core), user_length=len(user)):
                binding = self.bind(core)
                messages = (ModelMessage('system', core), ModelMessage('user', user))
                if len(core) == 250_000:
                    messages += (ModelMessage('user', user), ModelMessage('user', user))
                with self.assertRaises(HarnessRoutingError):
                    compose_routed_model_prompt(binding, messages)

    def test_small_context_and_existing_routing_guards_still_reject(self):
        routed = self.compose('Ordinary instructions', ModelMessage('user', 'Hello'))
        adapter = OpenAICompatibleModelAdapter(self.route, context_tokens=512)
        request = ModelRequest('small-context', routed.messages, max_output_tokens=512)
        with patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected network')) as network:
            with self.assertRaises(ModelProviderError) as rejected:
                adapter.execute(request)
            self.assertEqual(rejected.exception.code, 'context_budget_exhausted')
            network.assert_not_called()
        with self.assertRaises(HarnessRoutingError):
            self.policy.bind('missing', self.route, core_system_prompt='Core')
        with self.assertRaises(HarnessRoutingError):
            self.policy.bind('chat', self.route, core_system_prompt='Core',
                             review_contract='orchestration.v2')
        message = ModelMessage('user', 'u')
        accepted = self.compose('Core', *((message,) * 1023))
        self.assertEqual(len(ModelRequest('message-cap', accepted.messages).messages), 1024)
        with self.assertRaises(HarnessRoutingError):
            self.compose('Core', *((message,) * 1024))
        with self.assertRaisesRegex(ValueError, 'between 1 and 1024 entries'):
            ModelRequest('over-message-cap', (*accepted.messages, message))


if __name__ == '__main__':
    unittest.main()
