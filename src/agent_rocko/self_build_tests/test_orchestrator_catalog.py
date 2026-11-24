"""Qualify typed orchestration through the real catalog and tool validator."""

from __future__ import annotations

import time
import unittest
from dataclasses import replace

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
)
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry


class OrchestratorCatalogTest(unittest.TestCase):
    def test_typed_catalog_route_choices_preserve_authority(self):
        capability_id = 'orchestrators.manage'
        status = ApplicationCapabilityStatus(
            capability_id, 'available', 'ready', 'verified', True,
            observed_at_unix_ns=time.time_ns(),
        )
        services = ApplicationServiceRegistry()
        services.declare(ApplicationServiceDefinition(
            capability_id, 'Catalog qualification fixture.',
            required_scopes=('fixture:read',),
        ))
        calls = []

        def handler(context, payload):
            calls.append(context.principal.principal_id)
            return dict(payload)

        services.bind(capability_id, handler, lambda: status)
        services.freeze()
        catalog = application_service_tool_catalog(services, principal_id='capsule/rocko')
        registry = default_mediated_tool_registry(application_tool_catalog=catalog)
        self.assertEqual(catalog.summary()['approval_required_tool_count'], 4)
        coordination = {
            'application.orchestrators.create', 'application.orchestrators.create_workflow',
            'application.orchestrators.run_workflow', 'application.orchestrators.control_workflow',
        }
        for tool_id in (
            'application.orchestrators.create',
            'application.orchestrators.create_operation',
            'application.orchestrators.run_operation',
            'application.orchestrators.create_workflow',
            'application.orchestrators.run_workflow',
            'application.orchestrators.control_workflow',
            'application.orchestrators.memory_save',
        ):
            with self.subTest(tool_id=tool_id):
                definition = registry.resolve(tool_id, '1.0.0').definition
                self.assertEqual(definition.approval_required, tool_id not in coordination)
                self.assertEqual(definition.effect,
                                 'coordination' if tool_id in coordination else 'external_effect')

        generic = registry.resolve('application.orchestrators.manage', '1.0.0').definition
        self.assertTrue(generic.approval_required)
        with self.assertRaises(ValueError):
            replace(generic, argument_schema=generic.as_dict()['argument_schema'],
                    effect='coordination', approval_required=False)
        external = default_mediated_tool_registry(application_tool_catalog=
            application_service_tool_catalog(services, principal_id='user'))
        for tool_id in coordination:
            self.assertTrue(external.resolve(tool_id, '1.0.0').definition.approval_required)

        create = registry.resolve('application.orchestrators.create', '1.0.0').definition
        schema = create.argument_schema
        self.assertNotIn('model_route_ref', schema['required'])
        self.assertEqual(schema['properties']['model_route_ref']['type'], 'string')
        self.assertNotIn('enum', schema['properties']['model_route_ref'])
        self.assertEqual(schema['properties']['model_route_ref']['minLength'], 1)
        self.assertEqual(schema['properties']['model_route_ref']['maxLength'], 256)
        self.assertEqual(
            tuple(schema['properties']['capability_ids']['items']['enum']),
            ('orchestrators.manage',),
        )
        arguments = {
            'capsule_id': 'scout', 'capsule_kind': 'sub_orchestrator',
            'name': 'Scout', 'objective': 'Inspect supplied evidence.',
            'capability_ids': [], 'command_id': 'create-scout',
        }
        create.validate_arguments(arguments)
        for route in ('model-route:worker', 'model-route:reviewer', 'endpoint:mini', 'model-route:lmstudio/ar-lms-one'):
            with self.subTest(route=route):
                selected = {**arguments, 'model_route_ref': route}
                validated = create.validate_arguments(selected)
                self.assertEqual(validated['model_route_ref'], route)
                with self.assertRaises(ValueError):
                    create.validate_arguments({**selected, 'parent_capsule_id': 'rocko'})
                with self.assertRaises(ValueError):
                    create.validate_arguments({**selected, 'parent_capsule_id': 'someone-else'})
                with self.assertRaises(ValueError):
                    create.validate_arguments({**selected, 'capability_ids': ['tool.invoke']})
        # Catalog membership belongs to the service's configured resolver; the
        # typed tool boundary bounds syntax and never expands caller authority.
        for route in (None, '', 'x' * 257, False):
            with self.subTest(invalid_route=route):
                with self.assertRaises(ValueError):
                    create.validate_arguments({**arguments, 'model_route_ref': route})
        workloads = [
            dict(workload_id='worker', capsule_id='worker-capsule', role='worker',
                 routing_phase='operation.application-service.worker',
                 prompt='Inspect supplied evidence.', depends_on=[], max_output_tokens=100),
            dict(workload_id='reviewer', capsule_id='reviewer-capsule', role='reviewer',
                 routing_phase='operation.repository-analysis.reviewer',
                 prompt='Review the assigned worker.', depends_on=['worker'], max_output_tokens=100),
        ]
        workflow_cases = (
            ('create_workflow', {
                'workflow_id': 'qualification-workflow',
                'workloads': workloads,
                'command_id': 'create-qualification-workflow',
            }, (('workflow_id', 128), ('command_id', 192))),
            ('run_workflow', {
                'workflow_id': 'qualification-workflow',
                'run_id': 'qualification-run',
            }, (('workflow_id', 128), ('run_id', 128))),
            ('control_workflow', {
                'workflow_id': 'qualification-workflow',
                'control': 'pause',
                'command_id': 'pause-qualification-workflow',
            }, (('workflow_id', 128), ('command_id', 128))),
        )
        for action, arguments, id_bounds in workflow_cases:
            with self.subTest(workflow_tool=action):
                definition = registry.resolve(
                    'application.orchestrators.' + action, '1.0.0',
                ).definition
                properties = definition.argument_schema['properties']
                definition.validate_arguments(arguments)
                with self.assertRaises(ValueError):
                    definition.validate_arguments({**arguments, 'unknown_field': True})
                self.assertNotIn('owner_capsule_id', properties)
                self.assertNotIn('owner_capsule_id', definition.argument_schema['required'])
                for owner in ('rocko', 'someone-else'):
                    with self.assertRaises(ValueError):
                        definition.validate_arguments({**arguments, 'owner_capsule_id': owner})
                for field, maximum in id_bounds:
                    boundary = {**arguments, field: 'w' * maximum}
                    self.assertEqual(
                        definition.validate_arguments(boundary)[field], 'w' * maximum,
                    )
                    for invalid in ('w' * (maximum + 1), '', True, 128, None):
                        with self.subTest(field=field, invalid=invalid):
                            with self.assertRaises(ValueError):
                                definition.validate_arguments({**arguments, field: invalid})
                if action == 'create_workflow':
                    self.assertEqual(definition.validate_arguments(
                        {**arguments, 'command_id': 'w' * 129},
                    )['command_id'], 'w' * 129)
                    definition.validate_arguments({**arguments, 'policy': {}})
                    for requested in (False, True):
                        policy = dict(max_repair_rounds=2, max_workers=4,
                                      deadline_seconds=1800, task_list_requested=requested)
                        validated = definition.validate_arguments({**arguments, 'policy': policy})
                        self.assertIs(validated['policy']['task_list_requested'], requested)
                    for policy in (
                        {'task_list_requested': 0}, {'task_list_requested': 1},
                        {'task_list_requested': 'false'}, {'task_list_requested': None},
                        {'max_repair_rounds': True}, {'max_workers': False},
                        {'deadline_seconds': True}, {'unknown_field': True},
                    ):
                        with self.subTest(policy=policy), self.assertRaises(ValueError):
                            definition.validate_arguments({**arguments, 'policy': policy})
                if action == 'control_workflow':
                    for control in ('pause', 'resume', 'cancel'):
                        self.assertEqual(definition.validate_arguments(
                            {**arguments, 'control': control},
                        )['control'], control)
                    for control in ('restart', '', True, None):
                        with self.subTest(control=control), self.assertRaises(ValueError):
                            definition.validate_arguments({**arguments, 'control': control})
        self.assertEqual(calls, [])
