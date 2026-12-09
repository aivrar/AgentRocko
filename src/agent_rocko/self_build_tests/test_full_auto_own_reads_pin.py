"""fullread1 pin: what Full auto grants (policy 82) newly cover is each effect tool's own read set, exactly as below.

A change to any .observe read set, or to the mapping, changes what Full auto runs without a card: this fails until
the change is reviewed and this table is updated with it.
"""
import unittest

from agent_rocko import mediated_application_services as services
from agent_rocko import task_execution_authorization as authorization
from agent_rocko.mediated_tool_contracts import TOOL_DISCOVERY_SCHEMA_VERSIONS

NEWLY_COVERED = {
    'application.comfy.manage': {'discover', 'model_assets', 'model_search', 'node_search', 'start_options'},
    'application.comfy.workflows': {'analyze', 'catalog_events', 'catalog_get', 'catalog_list', 'catalog_materialize',
                                    'catalog_search', 'events'},
    'application.omni.manage': {'analyze', 'asset_list', 'catalog', 'engine', 'placement_families', 'runtime_status',
                                'schema', 'worker_list', 'worker_lora_list', 'worker_status', 'workers'},
    'application.tts.manage': {'about', 'cache_preview', 'capabilities', 'catalog', 'devices', 'diagnostics', 'disk',
                               'environment', 'gateway_logs', 'job', 'job_manifest', 'job_output_info',
                               'job_verification', 'jobs', 'model_capabilities', 'model_voices', 'project', 'projects',
                               'setup_status', 'status', 'version', 'voice_info', 'voices', 'worker_logs',
                               'worker_review', 'workers'},
}


def _own_reads():
    reads = {}
    for item in services._read_projections(max(TOOL_DISCOVERY_SCHEMA_VERSIONS)):
        if item.allowed_actions:
            tool = 'application.' + item.capability_id
            reads[tool] = reads.get(tool, frozenset()) | item.allowed_actions
    return reads


class FullAutoOwnReadsPin(unittest.TestCase):
    def test_new_grants_cover_exactly_these_reads_beyond_policy_81(self):
        old, new = authorization._ACTIONS_V81, authorization._ACTIONS_V82
        self.assertEqual(set(new), set(old))
        added = {tool: set(new[tool] - old[tool]) for tool in new if new[tool] - old[tool]}
        self.assertEqual(added, NEWLY_COVERED)
        for tool in new:
            self.assertTrue(old[tool] <= new[tool], tool)

    def test_every_added_action_is_in_that_tools_own_read_set(self):
        reads = _own_reads()
        for tool, actions in NEWLY_COVERED.items():
            self.assertTrue(actions <= reads[tool], tool)

    def test_no_read_set_holds_a_runtime_wide_stop_or_unload(self):
        for tool, actions in _own_reads().items():
            self.assertEqual(actions & authorization._LIFECYCLE_ACTIONS.get(tool, frozenset()), frozenset(), tool)
        for tool, actions in authorization._LIFECYCLE_ACTIONS.items():
            self.assertFalse(actions & (authorization._ACTIONS_V82.get(tool, frozenset())
                                        - authorization._ACTIONS_V81.get(tool, frozenset())), tool)

    def test_new_grants_record_policy_83_and_folder_allow_stays_a_stop(self):
        self.assertGreaterEqual(authorization._POLICY_VERSION, 83)  # Wave 9: 83 recover_workflow; Wave 15: 84.
        self.assertNotIn('folder_allow', authorization._ACTIONS_V82['application.workspaces.manage'])
        self.assertNotIn('folder_allow', authorization._ACTIONS_V83['application.workspaces.manage'])
        self.assertEqual(authorization._lifting_switch('application.workspaces.manage', {'action': 'folder_allow'}),
                         'folder_access')


if __name__ == '__main__':
    unittest.main()
