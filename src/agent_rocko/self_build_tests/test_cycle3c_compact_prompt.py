import unittest

from agent_rocko.harness_routing import (
    HarnessPhaseRoute, HarnessRoleProfile, HarnessRoutingPolicy, HarnessSkill, compose_routed_model_prompt,
)
from agent_rocko.model_provider import ModelMessage, ModelRoute

DIR = 'Qualified skill directory metadata'


class CompactPrompt(unittest.TestCase):
    def setUp(self):
        role = HarnessRoleProfile('worker.fixture', '1.0.0', 'Answer.', ('repository.read',), ('fixture.inspect',))
        skill = HarnessSkill('fixture.inspect', '1.0.0', 'Inspect assigned evidence.',
                             'Read only the assigned repository.', ('worker.fixture',), ('repository.read',))
        self.policy = HarnessRoutingPolicy('fixture.policy', '1.0.0', (role,), (skill,), (
            HarnessPhaseRoute('bare', role.role_id),
            HarnessPhaseRoute('chat', role.role_id, (skill.skill_id,)),
        ))
        self.route = ModelRoute('fixture', 'http://127.0.0.1:1234', 'fixture')

    def compose(self, phase, **kw):
        binding = self.policy.bind(phase, self.route, core_system_prompt='Core.')
        return compose_routed_model_prompt(binding, (ModelMessage('system', 'Core.'),), **kw)

    def test_compact_drops_unselected_directory(self):
        full, small = self.compose('bare'), self.compose('bare', compact=True)
        self.assertIn(DIR, full.messages[0].content)
        self.assertNotIn(DIR, small.messages[0].content)
        self.assertIn('Role instructions:', small.messages[0].content)
        self.assertIn('Core.', small.messages[0].content)
        self.assertLess(small.encoded_bytes, full.encoded_bytes)

    def test_compact_keeps_selected_skills(self):
        text = self.compose('chat', compact=True).messages[0].content
        self.assertIn(DIR, text)
        self.assertIn('Read only the assigned repository.', text)
