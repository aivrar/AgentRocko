"""Source286: one table of orchestrators.read actions. The handler chain, the published enum and the capabilities
answer agree with it both ways; `examples` was handled but declared nowhere."""
import ast
import inspect

import pytest

from agent_rocko import orchestrator_application_services as services
from agent_rocko.api_contracts import _OPENAPI_QUERY_PARAMETER_SCHEMAS
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.orchestrator_read_actions import (
    ORCHESTRATOR_READ_ACTIONS, PEOPLE_ONLY_READ_ACTIONS, READ_ACTION_SUMMARIES, READ_ACTIONS, visible_read_actions,
)

from .test_orchestrator_chat_activity import _fabric

# The enum as published before Source286, in its order; the table keeps it and adds `examples`.
BEFORE_286 = (
    "capabilities", "skill_catalog", "skill_candidates", "skill_candidate", "capsule", "inbox", "operation",
    "operations", "workflow", "workflows", "workflow_directory", "output", "assignment", "output_evidence",
    "workflow_builds", "chat_work_activity", "overview", "routing", "model_selection", "snapshot", "transcript",
    "chat_activity", "saved_chat_activity", "campaign", "conversation", "profiles", "storage", "retention_preview",
    "workflow_draft", "workload_context", "projects", "project_agents", "workspace_tasks", "execution_grants",
)


def handled_actions(source: str) -> set[str]:
    """Every action name the read handler compares `action` with. Fails closed: a comparison it can't read (another
    operator, a variable, a call) raises, so a new dispatch form can't hide an action from the table."""
    tree = ast.parse(source)
    reads = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "read"
             and "Orchestrator read action is unsupported" in ast.unparse(node)]
    assert len(reads) == 1, "the orchestrators.read handler was not found exactly once"
    names: set[str] = set()
    for node in ast.walk(reads[0]):
        if isinstance(node, ast.Match):
            raise AssertionError("a match statement dispatches here; teach this test to read it")
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        if not any(isinstance(side, ast.Name) and side.id == "action" for side in sides):
            continue
        if len(node.ops) != 1 or not (isinstance(node.left, ast.Name) and node.left.id == "action"):
            raise AssertionError(f"unreadable action comparison: {ast.unparse(node)}")
        op, right = node.ops[0], node.comparators[0]
        if isinstance(op, ast.Eq) and isinstance(right, ast.Constant) and isinstance(right.value, str):
            names.add(right.value)
        elif (isinstance(op, ast.In) and isinstance(right, (ast.Set, ast.Tuple, ast.List))
              and all(isinstance(item, ast.Constant) and isinstance(item.value, str) for item in right.elts)):
            names.update(item.value for item in right.elts)
        else:
            raise AssertionError(f"unreadable action comparison: {ast.unparse(node)}")
    return names


def test_the_table_and_the_handler_chain_name_the_same_actions():
    handled = handled_actions(inspect.getsource(services))
    assert handled - set(ORCHESTRATOR_READ_ACTIONS) == set(), "handled but not in the table"
    assert set(ORCHESTRATOR_READ_ACTIONS) - handled == set(), "in the table but not handled"


@pytest.mark.parametrize("source", [
    "def read(action):\n    if action != 'x':\n        pass\n    raise ValueError('Orchestrator read action is unsupported')\n",
    "def read(action, name):\n    if action == name:\n        pass\n    raise ValueError('Orchestrator read action is unsupported')\n",
    "def read(action):\n    if action in WANTED:\n        pass\n    raise ValueError('Orchestrator read action is unsupported')\n",
    "def read(action):\n    if 'x' == action:\n        pass\n    raise ValueError('Orchestrator read action is unsupported')\n",
    "def read(action):\n    match action:\n        case 'x':\n            pass\n    raise ValueError('Orchestrator read action is unsupported')\n",
], ids=["not-equal", "variable", "named-set", "reversed", "match"])
def test_the_comparison_reader_fails_closed_on_forms_it_cannot_read(source):
    with pytest.raises(AssertionError):
        handled_actions(source)


def test_the_comparison_reader_reads_equality_and_literal_sets():
    source = ("def read(action):\n    if action == 'a':\n        pass\n    if action in {'b', 'c'}:\n        pass\n"
              "    if action in ('d',):\n        pass\n    raise ValueError('Orchestrator read action is unsupported')\n")
    assert handled_actions(source) == {"a", "b", "c", "d"}


def test_the_published_enum_is_the_table_and_keeps_its_old_order():
    enum = _OPENAPI_QUERY_PARAMETER_SCHEMAS[("orchestrators.read", "action")]["enum"]
    expected = (
        BEFORE_286[:4]
        + ("skill_suite_run", "skill_artifact_state")
        + BEFORE_286[4:]
        + ("failure_cases", "examples", "pending_approvals", "capsule_directory", "role_links", "ecosystem_packs_list")
    )
    assert tuple(enum) == ORCHESTRATOR_READ_ACTIONS == expected
    assert len(set(ORCHESTRATOR_READ_ACTIONS)) == len(READ_ACTIONS)


def test_every_action_has_a_short_summary_in_plain_words():
    for name, summary in READ_ACTION_SUMMARIES.items():
        assert summary and summary == summary.strip() and len(summary) <= 160, name
    assert PEOPLE_ONLY_READ_ACTIONS == {"workspace_tasks", "execution_grants", "failure_cases", "pending_approvals"}


@pytest.mark.parametrize("principal,expected", [
    ("user", ORCHESTRATOR_READ_ACTIONS),
    ("capsule/rocko", tuple(name for name in ORCHESTRATOR_READ_ACTIONS if name not in PEOPLE_ONLY_READ_ACTIONS)),
])
def test_the_capabilities_answer_is_the_table_by_caller(tmp_path, principal, expected):
    fabric, _worker = _fabric(tmp_path, enabled=False)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    answer = registry.invoke("orchestrators.read", ApplicationServiceContext(
        "read-capabilities", ApplicationPrincipal.internal(principal, ("orchestrators:read",))), {"action": "capabilities"})
    assert answer.ok
    assert tuple(answer.as_dict()["result"]["actions"]) == expected == tuple(visible_read_actions(principal))
    assert "examples" in expected and answer.as_dict()["result"]["planning_context"]["action"] == "workload_context"


def test_both_storage_answers_name_their_store(tmp_path):
    """The 15.18 GiB answer was the media library, read as harness storage: each answer now says which store it is."""
    from agent_rocko.product_application_services import build_core_product_application_services
    from agent_rocko.product_artifacts import ProductArtifactStore

    from .test_orchestrator_fabric import _fabric as _full_fabric
    from .test_product_application_services import _context

    fabric = _full_fabric(tmp_path / "graph")
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    harness = registry.invoke("orchestrators.read", ApplicationServiceContext(
        "storage-names", ApplicationPrincipal.internal("user", ("orchestrators:read",))), {"action": "storage"})
    assert harness.ok
    stores = harness.result["stores"]
    assert set(stores) == {"graph", "artifacts"}
    assert "harness evidence" in stores["artifacts"] and "artifacts.read storage_budget" in stores["artifacts"]
    media = build_core_product_application_services(
        lambda: {"status": "ready"}, artifact_store=ProductArtifactStore(tmp_path / "cas"),
    ).invoke("artifacts.read", _context("budget", "artifacts:read"), {"action": "storage_budget"})
    assert media.ok and media.result["scope"] == "saved_artifacts_and_imports"
    assert "media library" in media.result["store"] and "orchestrators.read storage" in media.result["store"]


def test_every_specialist_view_of_orchestrators_read_is_cut_from_the_table():
    """Role views (specialist read projections) narrow the read on purpose; they may never name an action the table
    doesn't have, or a people-only one (an agent always reads through them)."""
    from agent_rocko.mediated_application_services import specialist_read_projection_inventory

    views = [row for row in specialist_read_projection_inventory() if row["capability_id"] == "orchestrators.read"]
    assert views, "no specialist view of orchestrators.read was found"
    agent_visible = set(ORCHESTRATOR_READ_ACTIONS) - PEOPLE_ONLY_READ_ACTIONS
    for row in views:
        if row["tool_id"] == "application.orchestrators.read.review-observe":
            # LRN4: read-only reviewer observe projection defers action scoping to visible_read_actions / capability grants.
            assert row["allowed_actions"] is None and row["default_action"] is None
            assert row["effect"] == "read_only" and row["approval_required"] is False
            assert row["required_authorities"] == ["review.record", "tool.invoke"]
            assert row["required_skill_ids"] == ["evidence.review.workflow"]
            continue
        assert row["allowed_actions"] is not None and set(row["allowed_actions"]) <= agent_visible, row["tool_id"]
