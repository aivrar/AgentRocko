"""Validate real startup call boundaries, not a fake standalone policy reader."""
import ast
import inspect
from pathlib import Path

from agent_rocko.orchestrator_fabric import OrchestratorFabric


def calls():
    import agent_rocko.cli as cli
    source = ast.parse(Path(cli.__file__).read_text(encoding='utf-8'))
    return [node for node in ast.walk(source) if isinstance(node, ast.Call)]


def test_main_startup_binds_account_snapshot_only_to_real_fabric_constructor():
    startup_calls = calls()
    configured = [node for node in startup_calls if any(
        keyword.arg == 'connection_setup_snapshot' for keyword in node.keywords)]
    assert len(configured) == 1
    call = configured[0]
    assert isinstance(call.func, ast.Name) and call.func.id == 'OrchestratorFabric'
    inspect.signature(OrchestratorFabric).bind_partial(**{
        keyword.arg: None for keyword in call.keywords if keyword.arg is not None})
    reader = next(k.value for k in call.keywords if k.arg == 'connection_setup_snapshot')
    assert isinstance(reader, ast.IfExp)
    assert isinstance(reader.body, ast.Constant) and reader.body.value is None
    assert isinstance(reader.orelse, ast.Attribute) and reader.orelse.attr == 'setup_authority_snapshot'
