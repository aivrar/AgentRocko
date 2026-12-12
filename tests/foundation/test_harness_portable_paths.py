"""Relocated owned state and explicit host-path overrides keep their authority."""
import json
from pathlib import Path
import shutil
import sys

import pytest

from agent_rocko.harness_bootstrap import _adapter, _api_key, _write_grok_project_mcp
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute
from agent_rocko.model_tool_contracts import ModelToolDefinition
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.provider_credentials import ProviderCredentialAuthority
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority, WorkspaceExperimentConflict
from agent_rocko.workspace_materialization import materialize_checkpoint
from agent_rocko.workspace_session_bindings import bind_session, bound_workspace_root, validate_session_binding
from .test_workspace_materialization import captured


@pytest.mark.parametrize('override', ['', '~/keys'])
def test_harness_uses_same_credential_directory_as_settings(tmp_path, monkeypatch, override):
    state = tmp_path / 'state'
    home = tmp_path / 'user-home'
    home.mkdir()
    monkeypatch.setenv('USERPROFILE', str(home))
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('AR_PROVIDER_CREDENTIAL_ROOT', override)
    monkeypatch.setenv('AR_HARNESS_WORKER_CREDENTIAL_REF', 'openrouter:portable')
    monkeypatch.delenv('AR_HARNESS_WORKER_API_KEY_ENV', raising=False)
    expected = state / 'credentials' if not override else home / 'keys'
    secret = 'synthetic-portability-secret'
    ProviderCredentialAuthority(expected).save('openrouter', 'portable', secret,
        base_url='https://openrouter.ai/api/v1')
    route = ModelRoute('openrouter', 'https://openrouter.ai/api/v1', 'fixture', 'remote_allowed')
    assert _api_key('AR_HARNESS_WORKER', state, route) == secret
    assert not (tmp_path / 'provider-vault.key').exists()
    with pytest.raises(ValueError, match='base URL'):
        _api_key('AR_HARNESS_WORKER', state,
            ModelRoute('openrouter', 'https://other.example/v1', 'fixture', 'remote_allowed'))


def _cli(monkeypatch, state, transport, *, mcp=None):
    prefix = 'AR_HARNESS_WORKER'
    for suffix in ('CREDENTIAL_ENV', 'MODEL', 'REASONING_EFFORT', 'SERVICE_TIER', 'MAX_TURNS', 'TIMEOUT_SECONDS'):
        monkeypatch.delenv(prefix + '_' + suffix, raising=False)
    monkeypatch.setenv(prefix + '_TRANSPORT', transport)
    monkeypatch.setenv(prefix + '_EXECUTABLE', sys.executable)
    monkeypatch.setattr('agent_rocko.harness_bootstrap._native_mcp_executable', lambda: mcp)
    return _adapter(prefix, timeout_seconds=30, state_root=state)


@pytest.mark.parametrize('transport', ['codex_cli', 'grok_cli', 'claude_agent_sdk'])
@pytest.mark.parametrize('override', ['', '~/owned-cli'])
def test_cli_root_overrides_do_not_create_homes_in_caller_workspace(tmp_path, monkeypatch, transport, override):
    home = tmp_path / 'user-home'
    home.mkdir()
    monkeypatch.setenv('USERPROFILE', str(home))
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('AR_HARNESS_WORKER_CLI_ROOT', override)
    state = tmp_path / 'state'
    expected = state / 'harness/native-cli/worker' if not override else home / 'owned-cli'
    adapter = _cli(monkeypatch, state, transport)
    assert Path(adapter.environment['HOME']) == expected / 'home'
    assert adapter.workspace_root == expected / 'workspace'
    assert not (tmp_path / 'home').exists() and not (tmp_path / '~').exists()


@pytest.mark.parametrize('transport,login_dir', [
    ('codex_cli', '.codex'), ('grok_cli', '.grok'), ('claude_agent_sdk', '.claude'),
])
def test_relocated_cli_home_retains_only_owned_login_state(tmp_path, monkeypatch, transport, login_dir):
    monkeypatch.delenv('AR_HARNESS_WORKER_CLI_ROOT', raising=False)
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'ambient-codex'))
    monkeypatch.setenv('GROK_HOME', str(tmp_path / 'ambient-grok'))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'ambient-claude'))
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'unrelated-ambient-api-key')
    old = tmp_path / 'original'
    before = _cli(monkeypatch, old, transport)
    login = Path(before.environment['HOME']) / login_dir / 'synthetic-login-marker'
    login.parent.mkdir(exist_ok=True)
    login.write_bytes(b'synthetic-account-state-not-a-real-login')
    moved = tmp_path / 'relocated'
    shutil.copytree(old, moved)
    old.rename(tmp_path / 'original-offline')
    after = _cli(monkeypatch, moved, transport)
    assert Path(after.environment['HOME']).is_relative_to(moved)
    assert (Path(after.environment['HOME']) / login_dir / login.name).read_bytes() == b'synthetic-account-state-not-a-real-login'
    key = {'codex_cli':'CODEX_HOME', 'grok_cli':'GROK_HOME', 'claude_agent_sdk':'CLAUDE_CONFIG_DIR'}[transport]
    assert Path(after.environment[key]) == Path(after.environment['HOME']) / login_dir
    assert 'ANTHROPIC_API_KEY' not in after.environment


def _relocated_copy(tmp_path):
    original = tmp_path / 'original'
    original.mkdir()
    authority, checkpoint = captured(original)
    materialize_checkpoint(authority, checkpoint['snapshot_id'], experiment_id='owned-copy', created_by='user')
    request = dict(capsule_id='session', experiment_id='owned-copy', request_sha256='a'*64, created_by='user')
    binding = bind_session(authority, **request)
    copied = tmp_path / 'relocated'
    shutil.copytree(original, copied)
    original.rename(tmp_path / 'original-offline')
    reopened = WorkspaceExperimentAuthority(copied/'state/workspace-experiments.sqlite3',
        workspace_root=copied/'workspace', artifact_store=ProductArtifactStore(copied/'artifacts'))
    return reopened, request, binding


def test_exact_workspace_reservation_recovers_after_relocation(tmp_path):
    authority, request, binding = _relocated_copy(tmp_path)
    root = bound_workspace_root(authority, binding)
    assert root.is_relative_to(tmp_path/'relocated')
    assert (root/'main.py').read_text() == 'print("historical")\n'
    assert validate_session_binding(authority, **request) == binding
    assert bind_session(authority, **request) == binding
    assert (authority.workspace_root/'main.py').read_text() == 'print("current")\n'
    for changed in ({'request_sha256':'b'*64}, {'created_by':'another'}, {'capsule_id':'another'}):
        with pytest.raises(WorkspaceExperimentConflict):
            bind_session(authority, **{**request, **changed})


def test_relocation_does_not_authorize_new_bindings_to_old_source(tmp_path):
    authority, request, binding = _relocated_copy(tmp_path)
    receipt = json.loads((bound_workspace_root(authority, binding).parent/'receipt.json').read_bytes())
    materialize_checkpoint(authority, receipt['checkpoint_id'], experiment_id='unbound-copy', created_by='user')
    with pytest.raises(WorkspaceExperimentConflict, match='another source workspace'):
        bind_session(authority, **{**request, 'capsule_id':'new', 'experiment_id':'unbound-copy'})


def test_a_seeded_project_opens_only_its_own_host_assigned_copy(tmp_path):
    # Source180: seeded_project lets a project made from a listed folder's capture bind, and nothing else.
    authority, request, binding = _relocated_copy(tmp_path)
    receipt = json.loads((bound_workspace_root(authority, binding).parent/'receipt.json').read_bytes())
    materialize_checkpoint(authority, receipt['checkpoint_id'], experiment_id='unbound-copy', created_by='user')
    with pytest.raises(WorkspaceExperimentConflict, match='another source workspace'):
        bind_session(authority, **{**request, 'capsule_id':'new', 'experiment_id':'unbound-copy'},
                     seeded_project=True)
    own = 'new-project-' + ('c'*64)[:40]
    materialize_checkpoint(authority, receipt['checkpoint_id'], experiment_id=own, created_by='user')
    with pytest.raises(WorkspaceExperimentConflict, match='another source workspace'):
        bind_session(authority, capsule_id='own', experiment_id=own, request_sha256='c'*64,
                     created_by=request['created_by'])
    bound = bind_session(authority, capsule_id='own', experiment_id=own, request_sha256='c'*64,
                         created_by=request['created_by'], seeded_project=True)
    assert bound['experiment_id'] == own


def test_relocated_grok_preserves_separate_native_and_mediated_configs(tmp_path, monkeypatch):
    monkeypatch.delenv('AR_HARNESS_WORKER_CLI_ROOT', raising=False)
    old, moved = tmp_path/'original', tmp_path/'relocated'
    first = _cli(monkeypatch, old, 'grok_cli', mcp=sys.executable)
    config_roots = (first.workspace_root, first.mediated_workspace_root)
    expected = [(r/'.grok/config.toml').read_bytes() for r in config_roots]
    shutil.copytree(old, moved)
    old.rename(tmp_path/'original-offline')
    restored = _cli(monkeypatch, moved, 'grok_cli', mcp=sys.executable)
    roots = (restored.workspace_root, restored.mediated_workspace_root)
    assert all(root.is_relative_to(moved) for root in roots)
    assert [(r/'.grok/config.toml').read_bytes() for r in roots] == expected
    plain = ModelRequest('portable', (ModelMessage('user', 'Inspect the copy.'),))
    mediated = ModelRequest('portable-tools', plain.messages, tools=(
        ModelToolDefinition('fixture_read', 'Read', {
            'type':'object','properties':{},'required':[],'additionalProperties':False}),))
    import copy
    assert restored._execution_workspace(plain) == roots[1]
    assert restored._execution_workspace(mediated) == roots[1]
    unmediated = copy.copy(restored)
    unmediated._host_mediated = False
    assert unmediated._execution_workspace(plain) == roots[0]
    assert unmediated._execution_workspace(mediated) == roots[1]


@pytest.mark.parametrize('enabled', [False, True])
def test_moved_external_mcp_path_has_actionable_refusal_without_rewriting(tmp_path, enabled):
    _write_grok_project_mcp(tmp_path, str(tmp_path/'old-bridge'), enabled=enabled)
    config = tmp_path/'.grok/config.toml'
    before = config.read_bytes()
    with pytest.raises(ValueError, match='new role CLI_ROOT'):
        _write_grok_project_mcp(tmp_path, str(tmp_path/'new-bridge'), enabled=enabled)
    assert config.read_bytes() == before
