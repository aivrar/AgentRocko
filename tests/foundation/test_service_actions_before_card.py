"""A call its service would refuse is refused before any approval card (2026-11-16: four cards asked the person to
approve tts calls AR then rejected as tts.action_unsupported). Services state their actions beside their dispatcher;
the dispatcher's first refusal and the tool check before the card read that one set, and the drift test keeps the set
equal to what the dispatcher handles."""
import ast
from dataclasses import replace
import importlib
from pathlib import Path
import time

import pytest

import agent_rocko
from agent_rocko.application_services import (ApplicationServiceBinding, ApplicationServiceError,
                                              build_application_service_registry)
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (MediatedToolApproval, MediatedToolApprovalRequired,
                                                 MediatedToolExecutionError)
from agent_rocko.tts_application_services import TTS_MANAGE_ACTIONS, TTS_SYNTHESIZE_ACTIONS, TTS_TRANSCRIBE_ACTIONS
from .test_mediated_application_services import _status
from .test_mediated_tool_execution import _environment, _executor

SOURCE = Path(agent_rocko.__file__).resolve().parent
DISCOVERY = 123
UNSTATED = "models.manage"  # A bound service that states no actions.


def _services(calls, *, stated=True):
    def handler(context, payload):
        calls.append(dict(payload))
        return {"done": True}

    lists = {"tts.manage": TTS_MANAGE_ACTIONS, "tts.synthesize": TTS_SYNTHESIZE_ACTIONS,
             "tts.transcribe": TTS_TRANSCRIBE_ACTIONS, UNSTATED: None}
    return build_application_service_registry(tuple(
        ApplicationServiceBinding(capability, handler, lambda c=capability: _status(c),
                                  actions=actions if stated else None)
        for capability, actions in lists.items()))


def _tools(calls, *, stated=True, discovery=DISCOVERY):
    catalog = application_service_tool_catalog(_services(calls, stated=stated), principal_id="capsule/rocko",
                                                discovery_version=discovery)
    return default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=discovery)


def _entries(registry):
    return list(registry._entries.values())


def _effect_tool(prefix):
    return next(entry.definition.tool_id for entry in _entries(_tools([]))
                if entry.definition.tool_id.startswith(prefix) and entry.definition.approval_required)


def _chat_environment(tmp_path):
    env = _environment(tmp_path)
    return replace(env, binding=default_harness_routing_policy().bind("chat", env.binding.route,
                                                                      core_system_prompt="Agent Rocko test"))


def _call(tmp_path, tool_id, payload, *, stated=True, discovery=DISCOVERY, arguments=None):
    calls = []
    tools = _tools(calls, stated=stated, discovery=discovery)
    env = _chat_environment(tmp_path)
    invocation = env.invocation("card-" + tool_id, tool_id=tool_id,
                                arguments=arguments if arguments is not None else {"payload": payload},
                                tool_version=tools._entries[tool_id].definition.version)
    executor = _executor(env, tools)
    try:
        executor.execute(invocation, env.binding)
    except (MediatedToolExecutionError, MediatedToolApprovalRequired) as error:
        outcome = error
    else:
        pytest.fail("an effect call ran without a card")
    return outcome, [event.event_type for event in executor._events(invocation.invocation_id)], calls


# The four calls approved and then rejected on 2026-11-16, with the right tool the refusal must name, if any.
TODAY = [
    ("application.tts.synthesize", {"action": "synthesize", "model": "kokoro",
                                    "text": "The new Python environment is working."}, None),
    ("application.tts.manage", {"action": "disconnect"}, None),
    ("application.tts.manage", {"action": "shutdown"}, None),
    ("application.tts.manage", {"action": "submit", "idempotency_key": "kokoro-gpu-sentence-1", "model": "kokoro",
                                "operation_id": "kokoro-gpu-sentence-1", "text": "This sentence comes from the GPU.",
                                "worker_id": "kokoro-1cafb36dec78469786c91f72f211ca0f"}, "application.tts.synthesize"),
]


@pytest.mark.parametrize("tool_id,payload,named", TODAY)
def test_todays_four_calls_are_refused_before_any_approval_row(tmp_path, tool_id, payload, named):
    error, events, calls = _call(tmp_path, tool_id, payload)
    assert isinstance(error, MediatedToolExecutionError) and error.code == "invalid_arguments"
    detail = error.failure_detail
    assert "application-service action is not permitted by this mediated tool projection" in detail
    assert "Nothing was approved or executed" in detail
    assert events == ["mediated_tool.failed"]  # no mediated_tool.approval_required: no card
    assert calls == []
    if named is None:
        assert "Inspect tool.schema" not in detail
    else:
        assert f"Inspect tool.schema for {named}" in detail


@pytest.mark.parametrize("tool_id,payload", [
    ("application.tts.manage", {"action": "worker_unload", "worker_id": "kokoro-1", "dry_run": False,
                                "confirmation": "worker_unload:kokoro-1"}),
    ("application.tts.synthesize", {"action": "submit", "model": "kokoro", "text": "Hello."}),
    ("application.tts.transcribe", {"action": "transcribe", "input_artifact_id": "sha256:" + "a" * 64}),
])
def test_a_supported_action_still_reaches_the_card(tmp_path, tool_id, payload):
    error, events, calls = _call(tmp_path, tool_id, payload)
    assert isinstance(error, MediatedToolApprovalRequired)
    assert events == ["mediated_tool.approval_required"]
    assert calls == []


def test_a_service_that_states_no_actions_is_unchanged(tmp_path):
    error, events, calls = _call(tmp_path, _effect_tool("application.models.manage"),
                                 {"action": "no-such-action-anywhere"})
    assert isinstance(error, MediatedToolApprovalRequired) and events == ["mediated_tool.approval_required"]
    # Stating actions changes no tool definition, description or hash: the tool page stays as it was.
    stated = {entry.definition.tool_id: entry.definition.as_dict() for entry in _entries(_tools([]))}
    unstated = {entry.definition.tool_id: entry.definition.as_dict() for entry in _entries(_tools([], stated=False))}
    assert stated == unstated
    assert _tools([]).catalog_sha256 == _tools([], stated=False).catalog_sha256


def test_an_older_saved_catalog_keeps_its_card_and_validators(tmp_path):
    error, events, calls = _call(tmp_path, "application.tts.manage", {"action": "disconnect"}, discovery=DISCOVERY - 1)
    assert isinstance(error, MediatedToolApprovalRequired) and events == ["mediated_tool.approval_required"]
    older = _tools([], discovery=DISCOVERY - 1)._entries["application.tts.manage"].argument_validator
    older({"payload": {"action": "disconnect"}})  # it only normalizes the payload, as before


def test_the_validator_refuses_only_an_unsupported_action(tmp_path):
    validator = _tools([])._entries["application.tts.manage"].argument_validator
    validator({"payload": {"action": "worker_unload"}})  # supported: no refusal
    with pytest.raises(ValueError, match="not permitted"):
        validator({"payload": {"action": "shutdown"}})


@pytest.mark.parametrize("action", [1, None, [], {"x": 1}])
def test_a_named_action_that_is_not_text_is_refused_before_the_card(tmp_path, action):
    error, events, calls = _call(tmp_path, "application.tts.manage", {"action": action})
    assert isinstance(error, MediatedToolExecutionError) and error.code == "invalid_arguments"
    assert "application-service action is not permitted" in error.failure_detail
    assert events == ["mediated_tool.failed"] and calls == []


def test_a_missing_action_is_refused_before_the_card_where_the_service_states_its_actions(tmp_path):
    # sw27b: every service that states its actions refuses an action-less call first, so it is refused here too.
    validator = _tools([])._entries["application.tts.manage"].argument_validator
    with pytest.raises(ValueError, match="not permitted"):
        validator({"payload": {"worker_id": "kokoro-1"}})
    (tmp_path / "stated").mkdir(), (tmp_path / "unstated").mkdir()
    error, events, calls = _call(tmp_path / "stated", "application.tts.manage", {"worker_id": "kokoro-1"})
    assert isinstance(error, MediatedToolExecutionError) and events == ["mediated_tool.failed"] and calls == []
    # A service that states none keeps today's behaviour: the call goes to its card.
    error, events, calls = _call(tmp_path / "unstated", _effect_tool("application.models.manage"),
                                 {"worker_id": "kokoro-1"})
    assert isinstance(error, MediatedToolApprovalRequired) and events == ["mediated_tool.approval_required"]


@pytest.mark.parametrize("prefix", ["application.tts.manage", "application.models.manage"])
@pytest.mark.parametrize("arguments", [{"payload": "not json"}, {"payload": [1, 2]}, {"payload": None},
                                       {"payload_json": "{\"action\": \"start\"}"}])
def test_a_payload_that_is_not_one_json_object_is_refused_before_the_card(tmp_path, prefix, arguments):
    # On 123 the tool takes one payload object; anything else is refused before the card by the existing argument
    # checks, for services that state actions and for those that do not.
    error, events, calls = _call(tmp_path, _effect_tool(prefix), None, arguments=arguments)
    assert isinstance(error, MediatedToolExecutionError) and error.code == "invalid_arguments"
    assert "Nothing was approved or executed" in error.failure_detail
    assert events == ["mediated_tool.failed"] and calls == []


def test_an_approval_pending_from_before_is_answered_with_the_clean_refusal(tmp_path):
    """A card raised on 123 before this fix, for an action the service does not take, gets the refusal now."""
    env = _chat_environment(tmp_path)
    before_calls, after_calls = [], []
    before, after = _tools(before_calls, stated=False), _tools(after_calls)
    tool_id = "application.tts.manage"
    invocation = env.invocation("pending-" + tool_id, tool_id=tool_id, arguments={"payload": {"action": "shutdown"}},
                                tool_version=before._entries[tool_id].definition.version)
    with pytest.raises(MediatedToolApprovalRequired):
        _executor(env, before).execute(invocation, env.binding)
    executor = _executor(env, after)
    now = time.time_ns()
    approval = MediatedToolApproval("approval-pending-shutdown", invocation.invocation_sha256, "operator-test",
                                    now - 1_000_000, now + 10_000_000_000)
    # Pressing approve is refused with the projection's words; no approval is saved.
    with pytest.raises(ValueError, match="application-service action is not permitted"):
        executor.approve(invocation, env.binding, approval)
    events = [event.event_type for event in executor._events(invocation.invocation_id)]
    assert "mediated_tool.approved" not in events
    # The call itself, when its turn runs again, ends with the clean refusal, before anything runs.
    with pytest.raises(MediatedToolExecutionError) as refused:
        executor.execute(invocation, env.binding)
    assert refused.value.code == "invalid_arguments"
    assert "application-service action is not permitted" in refused.value.failure_detail
    assert "Nothing was approved or executed" in refused.value.failure_detail
    assert before_calls == [] and after_calls == []


def test_a_binding_states_a_nonempty_set_of_names():
    def handler(context, payload):
        return {}
    for bad in (frozenset(), {"start"}, frozenset({""}), frozenset({1}), ("start",)):
        with pytest.raises(TypeError):
            ApplicationServiceBinding("tts.manage", handler, lambda: _status("tts.manage"), actions=bad)
    services = _services([])
    assert services.supported_actions("tts.manage") == TTS_MANAGE_ACTIONS
    assert services.supported_actions(UNSTATED) is None
    assert services.supported_actions("not.a.service") is None


# --- Drift: each stated set equals what its dispatcher handles; every use of the action is one the reader can
# place; the dispatcher refuses a non-text action or one outside the set first. ---

def _literal(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
        return {e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    if isinstance(node, ast.Dict):
        return {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in {"frozenset", "set", "tuple"} and len(node.args) == 1):
        return _literal(node.args[0])
    return None


def _module_value(tree, name):
    """The value node of a module-level `NAME = ...` or `NAME: type = ...`, or None."""
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name
                                                     for t in statement.targets):
            return statement.value
        if (isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
                and statement.target.id == name):
            return statement.value
    return None


def _module_constant(tree, name):
    """A module-level literal set, also as a `|` union of such sets or of other module-level literal sets."""
    def read(node):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            left, right = read(node.left), read(node.right)
            return None if left is None or right is None else left | right
        if isinstance(node, ast.Name):
            return _module_constant(tree, node.id)
        return _literal(node)
    value = _module_value(tree, name)
    return None if value is None else read(value)


def _text_argument(tree, node):
    """A string literal, or a module-level string constant named in its place."""
    if isinstance(node, ast.Name):
        node = _module_value(tree, node.id)
    assert isinstance(node, ast.Constant) and isinstance(node.value, str),         f"capability must be a string literal or module-level string constant: {ast.dump(node) if node else None}"
    return node.value


def _subject(node):
    """`action` (read), or a read of the payload's "action" field such as payload.get("action")."""
    if isinstance(node, ast.Name):
        return node.id == "action" and isinstance(node.ctx, ast.Load)
    return isinstance(node, ast.Call) and any(isinstance(a, ast.Constant) and a.value == "action" for a in node.args)


def _read_actions(tree, dispatcher, stated_name):
    """(actions the dispatcher handles, its uses of the action the reader cannot place, as 'line: code').

    Placed: a comparison it reads (==, !=, in, not in against literals or constants; `is None`); isinstance(action,
    str); the defining read `action = <read of the payload's "action">`; a subscript into a literal table; the action's
    text in a direct f-string argument to a raised exception call; and any use inside the body
    of a branch whose test has already matched the action (== or in). Anything else is unplaced."""
    local = {}
    for node in ast.walk(dispatcher):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            found = _literal(node.value)
            if found is not None:
                local[node.targets[0].id] = found

    def resolve(node):
        if isinstance(node, ast.Name):
            return local.get(node.id, _module_constant(tree, node.id))
        return _literal(node)

    parents = {}
    for node in ast.walk(dispatcher):
        for child in ast.iter_child_nodes(node):
            parents[child] = node

    def matched(test):
        if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
            return any(matched(value) for value in test.values)
        if not (isinstance(test, ast.Compare) and _subject(test.left) and len(test.ops) == 1
                and isinstance(test.ops[0], (ast.Eq, ast.In))):
            return False
        right = test.comparators[0]
        return (isinstance(right, ast.Name) and right.id == stated_name) or resolve(right) is not None

    def in_matched_branch(node):
        child, parent = node, parents.get(node)
        while parent is not None:
            if isinstance(parent, ast.If) and child in parent.body and matched(parent.test):
                return True
            child, parent = parent, parents.get(parent)
        return False

    handled, unplaced = set(), []
    for node in ast.walk(dispatcher):
        if not _subject(node):
            continue
        parent = parents.get(node)
        where = f"{getattr(node, 'lineno', '?')}: {ast.unparse(parent if parent is not None else node)[:120]}"
        if isinstance(parent, ast.Compare) and parent.left is node:
            for op, right in zip(parent.ops, parent.comparators):
                if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(right, ast.Constant) and right.value is None:
                    continue
                if isinstance(right, ast.Name) and right.id == stated_name:
                    continue
                found = resolve(right) if isinstance(op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)) else None
                if found is None:
                    unplaced.append(where)
                handled |= found or set()
            continue
        if (isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.func.id == "isinstance"
                and parent.args and parent.args[0] is node):
            continue
        if isinstance(node, ast.Call):  # the defining read, e.g. action = payload.get("action")
            holder = parent
            while holder is not None and not isinstance(holder, ast.stmt):
                holder = parents.get(holder)
            if (isinstance(holder, ast.Assign) and len(holder.targets) == 1
                    and isinstance(holder.targets[0], ast.Name) and holder.targets[0].id == "action"):
                continue
        if isinstance(parent, ast.Subscript) and parent.slice is node:
            found = resolve(parent.value)
            if found is not None:
                handled |= found
                continue
        if isinstance(parent, ast.FormattedValue) and parent.value is node:
            message = parents.get(parent)
            argument = parents.get(message)
            call = parents.get(argument) if isinstance(argument, ast.keyword) else argument
            raised = parents.get(call)
            if (isinstance(message, ast.JoinedStr) and isinstance(call, ast.Call)
                    and isinstance(raised, ast.Raise) and raised.exc is call
                    and (message in call.args or (isinstance(argument, ast.keyword) and argument.arg == "message"))):
                continue
        if in_matched_branch(node):
            continue
        unplaced.append(where)
    return handled, unplaced


@pytest.mark.parametrize(("statement", "accepted"), [
    ('raise ApplicationServiceError("storage.error", f"Unexpected {action}")', True),
    ('raise ApplicationServiceError("storage.error", message=f"Unexpected {action}")', True),
    ('raise errors[f"{action}"]', False),
    ('raise errors[f"{action}"].error', False),
    ('raise RuntimeError(errors[f"{action}"])', False),
    ('raise RuntimeError() from ValueError(f"{action}")', False),
])
def test_the_action_reader_only_exempts_direct_exception_message_f_strings(statement, accepted):
    tree = ast.parse(f"def dispatch(action):\n    {statement}\n")
    handled, unplaced = _read_actions(tree, tree.body[0], "ACTIONS")
    assert not handled
    assert len(unplaced) == (0 if accepted else 1)


def _stated_bindings():
    """(module path, tree, capability, handler name, constant name, enclosing function) for every stating binding."""
    found = []
    for path in sorted(SOURCE.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "actions=" not in text:
            continue
        tree = ast.parse(text)
        for scope in [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]:
            for call in ast.walk(scope):
                if not (isinstance(call, ast.Call) and getattr(call.func, "id", None) == "ApplicationServiceBinding"):
                    continue
                stated = [k.value for k in call.keywords if k.arg == "actions"]
                if not stated or (isinstance(stated[0], ast.Constant) and stated[0].value is None):
                    continue
                assert isinstance(stated[0], ast.Name), f"{path.name}: actions must name a module constant"
                found.append((path, tree, _text_argument(tree, call.args[0]), call.args[1].id, stated[0].id, scope))
    return found


def _dispatcher(scope, handler):
    return next(node for node in ast.walk(scope) if isinstance(node, ast.FunctionDef) and node.name == handler)


def _first_refusal(dispatcher, constant):
    """The dispatcher's `if not isinstance(<action>, str) or <action> not in CONSTANT: raise ...`."""
    for node in ast.walk(dispatcher):
        if not (isinstance(node, ast.If) and isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.Or)
                and len(node.test.values) == 2):
            continue
        guard, check = node.test.values
        if (isinstance(guard, ast.UnaryOp) and isinstance(guard.op, ast.Not) and isinstance(guard.operand, ast.Call)
                and getattr(guard.operand.func, "id", None) == "isinstance" and _subject(guard.operand.args[0])
                and isinstance(check, ast.Compare) and _subject(check.left) and isinstance(check.ops[0], ast.NotIn)
                and isinstance(check.comparators[0], ast.Name) and check.comparators[0].id == constant):
            return node
    return None


def test_every_stated_set_equals_what_its_dispatcher_handles_and_is_refused_against_first():
    bindings = _stated_bindings()
    capabilities = {capability for _path, _tree, capability, *_rest in bindings}
    assert {"tts.manage", "tts.synthesize", "tts.transcribe"} <= capabilities
    for path, tree, capability, handler, constant, scope in bindings:
        stated = _module_constant(tree, constant)
        assert stated, f"{path.name}: {constant} must be a module-level literal frozenset"
        dispatcher = _dispatcher(scope, handler)
        handled, unplaced = _read_actions(tree, dispatcher, constant)
        assert not unplaced, f"{path.name} {capability}: uses of the action the reader cannot place: {unplaced}"
        assert handled - stated == set(), f"{capability} handles actions {constant} does not state"
        assert stated - handled == set(), f"{constant} states actions {capability}'s dispatcher does not handle"
        refusal = _first_refusal(dispatcher, constant)
        assert refusal is not None, f"{capability}: must refuse a non-text action or one outside {constant} first"
        assert isinstance(refusal.body[0], ast.Raise) and "action_unsupported" in ast.unparse(refusal.body[0])
        # It comes before the first branch that handles an action.
        branches = [node.lineno for node in ast.walk(dispatcher) if isinstance(node, ast.Compare)
                    and _subject(node.left) and not refusal.lineno <= node.lineno <= refusal.test.end_lineno]
        assert refusal.lineno < min(branches), capability


@pytest.mark.parametrize("action", [[], {}, 1, None, True])
def test_a_non_text_action_meets_each_dispatchers_own_refusal_not_a_type_error(action):
    """Each dispatcher's own first-refusal test, evaluated in its real module: a non-text action is refused there (or
    by the dispatcher's own reading of the field, as before this change), never a TypeError at the set test."""
    for path, tree, capability, handler, constant, scope in _stated_bindings():
        refusal = _first_refusal(_dispatcher(scope, handler), constant)
        module = importlib.import_module("agent_rocko." + path.stem)
        test = compile(ast.Expression(refusal.test), str(path), "eval")
        try:
            refused = eval(test, dict(vars(module), action=action, payload={"action": action}))
        except ApplicationServiceError:
            continue  # the dispatcher's own reading of the field refuses it, as before this change
        assert refused is True, capability
        supported = sorted(_module_constant(tree, constant))[0]
        assert eval(test, dict(vars(module), action=supported, payload={"action": supported})) is False, capability
