"""Public request documentation for the existing harness services.

Generated only when rebuilding the contract package. These schemas describe
requests; the owning services still validate state, identity and authorization.
"""
from copy import deepcopy


def _text(maximum=256, **extra):
    return {"type": "string", "minLength": 1, "maxLength": maximum, **extra}


def _object(properties, required=None):
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": list(properties) if required is None else required}


def _action(action, properties=None, required=None):
    fields = {"action": {"const": action}, **(properties or {})}
    return _object(fields, None if required is None else ["action", *required])


def _document(name, title, variants):
    return {"$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": f"https://agent-rocko.local/contracts/product/{name}.schema.json",
            "title": title, "oneOf": variants}


def harness_request_schemas():
    from .mediated_orchestrator_tools import ORCHESTRATOR_TYPED_REQUESTS, MEMORY_READ_TYPED_REQUESTS, extend_memory_request
    from .mediated_self_build import mediated_self_build_plan_definition

    # Reuse the candidate plan's actual shape and bounds. Add cross-field
    # conditions enforced by its parser but not expressible in model schemas.
    plan = deepcopy(mediated_self_build_plan_definition().as_dict()["argument_schema"])
    change = plan["properties"]["changes"]["items"]
    for key in ("expected_before_sha256", "expected_after_sha256"):
        change["properties"][key]["pattern"] = "^[0-9a-f]{64}$"
    change["allOf"] = [
        {"if": {"properties": {"action": {"const": "add"}}},
         "then": {"required": ["after_content", "expected_after_sha256"],
                  "not": {"anyOf": [{"required": ["expected_before_sha256"]}, {"required": ["edits"]}]}}},
        {"if": {"properties": {"action": {"const": "replace"}}},
         "then": {"required": ["after_content", "expected_before_sha256", "expected_after_sha256"],
                  "not": {"required": ["edits"]}}},
        {"if": {"properties": {"action": {"const": "delete"}}},
         "then": {"required": ["expected_before_sha256"],
                  "not": {"anyOf": [{"required": [key]} for key in ("after_content", "expected_after_sha256", "edits")]}}},
        {"if": {"properties": {"action": {"const": "patch"}}},
         "then": {"required": ["expected_before_sha256", "edits"],
                  "not": {"required": ["after_content"]}}},
    ]
    digest = _text(64, pattern="^[0-9a-f]{64}$")
    identifiers = {"type": "array", "items": _text(), "maxItems": 512}
    proposal = _object({
        "schema_version": {"const": 1}, "operation_id": _text(),
        "proposer_capsule_id": _text(), "gap_assessment_sha256": digest,
        "arguments": plan,
        "proposed_at_ns": _text(20, pattern="^[1-9][0-9]*$", description="Copy the exact decimal string returned by propose; never convert it to a JSON number."),
        "candidate_only": {"const": True}, "qualification_required": {"const": True},
        "review_required": {"const": True}, "promotion_performed": {"const": False},
    })
    proposal_changes = deepcopy(plan["properties"]["changes"])
    proposal_change = proposal_changes["items"]
    proposal_change["properties"]["expected_after_sha256"]["description"] = (
        "Optional for add or replace: the host computes the exact UTF-8 digest "
        "before approval. If supplied, it must match. Copy the returned complete "
        "proposal unchanged when preparing a candidate."
    )
    for condition in proposal_change["allOf"]:
        if condition["if"]["properties"]["action"]["const"] in {"add", "replace"}:
            condition["then"]["required"].remove("expected_after_sha256")
    self_build = [
        _action("status"), _action("capabilities"),
        _action("assess", {"assessment_id": _text(), "capability_id": _text(),
                           "requirement_ids": {**identifiers, "minItems": 1},
                           "evidence_sha256": {"type": "array", "items": digest, "maxItems": 512}},
                ["assessment_id", "capability_id", "requirement_ids"]),
        _action("propose", {"operation_id": _text(), "proposer_capsule_id": _text(),
                            "gap_assessment_sha256": digest, "changes": proposal_changes}),
        _action("prepare", {"proposal": proposal, "expected_request_sha256": digest, "approval_id": _text()}),
        _action("prepare_saved", {"proposal_ref": digest, "approval_id": _text()}),
        *[_action(action, {"candidate_id": _text()}) for action in ("candidate", "qualify", "promotion_readiness", "baseline", "review_summary")],
        _action("candidate_file", {"candidate_id": _text(), "path": _text(4096),
            "side": {"enum": ["before", "after"]},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 16384}}, ["candidate_id", "path"]),
        _action("candidate_search", {"candidate_id": _text(), "path": _text(4096),
            "query": _text(256), "side": {"enum": ["before", "after"]},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20}},
            ["candidate_id", "path", "query"]),
        _action("candidate_diff", {"candidate_id": _text(), "path": _text(4096),
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 16384}}, ["candidate_id", "path"]),
        _action("candidate_provenance", {"candidate_id": _text(),
            "document": {"enum": ["assessment", "proposal", "preparation", "source"]},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 16384}}, ["candidate_id", "document"]),
        _action("qualification_log", {"candidate_id": _text(), "log_sha256": digest,
            "offset": {"type": ["integer", "null"], "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 4096}}, ["candidate_id", "log_sha256"]),
        _action("review", {"candidate_id": _text(), "review_id": _text(),
                           "verdict": {"enum": ["approved", "rejected"]}, "evidence_ids": identifiers}),
        _action("promotion_handoff", {"candidate_id": _text(), "checkpoint_id": _text()}),
    ]
    workflows = []
    for name in ("create", "create_workflow", "run_workflow", "control_workflow"):
        typed = deepcopy(ORCHESTRATOR_TYPED_REQUESTS["application.orchestrators." + name])
        # Publish the existing service's campaign controls using the same field
        # definitions as current model tools; older tool catalogs stay unchanged.
        from .workflow_campaign_tools import extend_campaign_request, extend_suggestion_decisions
        typed = deepcopy(extend_campaign_request("application.orchestrators." + name, typed))
        typed = deepcopy(extend_suggestion_decisions("application.orchestrators." + name, typed))  # Source302
        from .workflow_campaign_tools import extend_brief
        typed = deepcopy(extend_brief("application.orchestrators." + name, typed))  # Source311a
        schema = typed["schema"]
        schema["properties"]["action"] = {"const": name}
        schema["required"].append("action")
        if name == 'create':
            from .conversation_branches import CONVERSATION_CREATE_SCHEMA_V143
            schema['properties'].update({
                'conversation': deepcopy(CONVERSATION_CREATE_SCHEMA_V143),
                'share_with_creator': {'type': 'boolean'},
                'origin': {'type': 'string', 'enum': ['delegated']},
                'isolation_level': {'type': 'string', 'enum': ['logical']},
            })
            # Unlike the mediated tool, the public API does not fill defaults.
            schema['required'] += ['origin', 'can_create_children']
        if name == 'run_workflow':
            from .mediated_orchestrator_tools import WORKFLOW_START_TIME, WORKFLOW_MESSAGE_TRIGGER
            schema['properties']['not_before_at_ms'] = dict(WORKFLOW_START_TIME)
            schema['properties']['wait_for_message'] = deepcopy(WORKFLOW_MESSAGE_TRIGGER)
        if name == 'control_workflow':
            finish_fields = ['expected_version', 'decisions', 'rationale']
            decision_fields = schema['properties']['decisions']['items']['properties']
            decision_fields['disposition']['enum'] = ['reject']
            del decision_fields['workload_id']
            schema['if'] = {'properties': {'control': {'const': 'finish_campaign'}}, 'required': ['control']}
            schema['then'] = {'required': finish_fields}
            schema['else'] = {'not': {'anyOf': [{'required': [field]} for field in finish_fields]}}
            schema['allOf'] = [{  # Source302
                'if': {'properties': {'control': {'const': 'decide_suggestions'}}, 'required': ['control']},
                'then': {'required': ['suggestion_decisions']},
                'else': {'not': {'required': ['suggestion_decisions']}}}, {  # Source311a
                'if': {'properties': {'control': {'const': 'brief'}}, 'required': ['control']},
                'then': {'anyOf': [{'required': ['brief']}, {'required': ['wrap_up']}]},
                'else': {'not': {'anyOf': [{'required': ['brief']}, {'required': ['wrap_up']}]}}}]
        if name == "create_workflow":
            from .mediated_orchestrator_tools import (
                workflow_repeat_request, workflow_revision_request,
            )
            from .mediated_application_services import _typed_request
            # Reuse the already supported native-project evidence selector;
            # this documents the public request without changing saved tools.
            schema['properties']['project_evidence'] = deepcopy(_typed_request(
                'application.orchestrators.create_workflow', discovery_version=61,
            )['schema']['properties']['project_evidence'])
            schema['properties']['workloads']['items']['properties']['reasoning_effort'] = deepcopy(_typed_request(
                'application.orchestrators.create_workflow', discovery_version=78,
            )['schema']['properties']['workloads']['items']['properties']['reasoning_effort'])
            schema['properties']['workloads']['items']['properties']['test_command'] = deepcopy(_typed_request(
                'application.orchestrators.create_workflow', discovery_version=78,
            )['schema']['properties']['workloads']['items']['properties']['test_command'])
            schema['properties']['workloads']['items']['properties']['task_budget_seconds'] = deepcopy(_typed_request(
                'application.orchestrators.create_workflow', discovery_version=96,
            )['schema']['properties']['workloads']['items']['properties']['task_budget_seconds'])
            workload_item = schema['properties']['workloads']['items']
            workload_item['properties']['stage_kind'] = deepcopy(_typed_request(
                'application.orchestrators.create_workflow', discovery_version=145,
            )['schema']['properties']['workloads']['items']['properties']['stage_kind'])
            if 'routing_phase' in workload_item['required']:
                workload_item['required'] = [
                    field for field in workload_item['required'] if field != 'routing_phase'
                ]
            workload_item['if'] = {
                'properties': {'stage_kind': {'const': 'creative_effect'}},
                'required': ['stage_kind'],
            }
            workload_item['else'] = {'required': ['routing_phase']}
            schema['properties']['repeat'] = workflow_repeat_request(inbox=True)
            schema['properties']['revision_source'] = workflow_revision_request(source_outputs=True)
            schema['properties']['policy']['properties']['failure_recovery'] = {'anyOf': [deepcopy(_typed_request(
                'application.orchestrators.create_workflow', discovery_version=97,
            )['schema']['properties']['policy']['properties']['failure_recovery']), {'type': 'null'}]}
            schema['properties']['policy']['properties']['file_scopes'] = deepcopy(_typed_request(
                'application.orchestrators.create_workflow', discovery_version=96,
            )['schema']['properties']['policy']['properties']['file_scopes'])
            schema["properties"]["notify_owner"] = {
                "type": "boolean",
                "description": "Public API option. Model coordination always retains owner completion and its original task lineage.",
            }
        schema["description"] = ("Public API payload. Model tools bind owner/parent IDs to the caller; "
                                 "use tool.schema for the scoped tool projection. " + typed["description"])
        workflows.append(schema)
    workflows.append(_action('recover_workflow', {'workflow_id': _text(128)}))
    workflows.append(_action('authorize_workflow_builds', {
        'workflow_id': _text(128),
        'isolated_builds': {'type': 'object', 'additionalProperties': False,
            'properties': {'max_candidates': {'type': 'integer', 'minimum': 0, 'maximum': 8},
                'review_candidate_ids': {'type': 'array', 'maxItems': 8, 'uniqueItems': True,
                    'items': _text(192, pattern='^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$')},
                'qualify_candidate_ids': {'type': 'array', 'maxItems': 8, 'uniqueItems': True,
                    'description': 'Explicit permission to run fixed qualification and baseline checks on these saved candidates. No rebuild or installation.',
                    'items': _text(192, pattern='^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$')}},
            'required': ['max_candidates']},
    }))
    contracts = [*[_action(action) for action in ("capabilities", "manifest", "openapi")],
                 _action("examples", {"capability_id": _text(128)}, []),
                 _action("schema", {"schema_id": _text(128, pattern="^[a-z][a-z0-9-]*\\.schema\\.json$")}),
                 _action("guide", {"guide_id": {"enum": ["creative-recipes", "public-research",  # Source189, 213,
                                                          "project-recipes"]}},  # Source217.
                         ["guide_id"])]
    memory = []
    for typed in [*MEMORY_READ_TYPED_REQUESTS.values(), *(ORCHESTRATOR_TYPED_REQUESTS[key]
                  for key in ("application.orchestrators.memory_save", "application.orchestrators.memory_archive", "application.orchestrators.memory_cleanup", "application.orchestrators.memory_cleanup_configure"))]:
        typed = extend_memory_request(typed, public=True, recall=True, inheritance=True, cleanup=True, episodes=True)
        schema = deepcopy(typed["schema"])
        schema["properties"]["action"] = {"const": typed["action"]}
        schema["required"].append("action")
        schema["description"] = typed["description"]
        memory.append(schema)
    return {
        "capsule-memory-request.schema.json": _document("capsule-memory-request", "Permission-scoped reusable memory requests", memory),
        "self-build-request.schema.json": _document("self-build-request", "Isolated self-build service requests", self_build),
        "orchestration-workflow-request.schema.json": _document("orchestration-workflow-request", "Bounded workflow service requests", workflows),
        "contract-read-request.schema.json": _document("contract-read-request", "Public contract discovery requests", contracts),
    }
