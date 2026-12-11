"""CLI-advertised choices with release identity and last-complete refresh status."""
import time

from .bounded_json import read_bounded_json
from .log_failure_note import note_failure
from .native_cli_model_catalog import MAX_CATALOG_BYTES, probe_codex_models, validate_catalog_rows
from .native_cli_account_catalog import probe_antigravity_models, probe_claude_models, probe_grok_models
from .claude_sdk_runtime import ClaudeSdkRuntimeStore, CodexSdkRuntimeStore
from .native_cli_runtime import NativeCliRuntimeStore, write_document


COMPONENT = 'cli.codex'
TRANSPORTS = {
    'cli.codex': 'codex_cli',
    'cli.grok': 'grok_cli',
    'cli.claude': 'claude_agent_sdk',
    'cli.antigravity': 'antigravity_cli',
}
SOURCE = 'unauthenticated_cli_catalog'
DETAIL = 'CLI-advertised choices; account access, usable context and task suitability are not verified.'


def _identity(record):
    if 'sdk_version' in record['current']:
        row = record['current']
        return {'cli_version': row['cli_version'], 'sdk_version': row['sdk_version'],
                'executable_sha256': row['cli_sha256'], 'executable_bytes': row['cli_bytes']}
    lock = record['current']['lock']
    executable = lock['probe']['executable']
    payload = next(row for row in lock['payloads'] if row['install_path'] == executable)
    return {'cli_version': lock['target']['version'],
            'artifact_sha256': lock['artifact']['sha256'], 'executable_sha256': payload['sha256'],
            'executable_bytes': payload['bytes']}


def _read(path, identity):
    if path.is_symlink():
        raise ValueError('CLI catalog cannot be a link')
    value = read_bounded_json(path, max_bytes=MAX_CATALOG_BYTES)
    if (not isinstance(value, dict) or set(value) != {
            'schema_version', 'source', 'identity', 'checked_at_ns', 'refresh_failed', 'models'}
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or value['source'] != SOURCE or not isinstance(value["identity"], dict)
            or not isinstance(value["identity"].get("cli_version"), str)
            or type(value['checked_at_ns']) is not int or value['checked_at_ns'] < 1
            or type(value['refresh_failed']) is not bool):
        raise ValueError('CLI catalog identity or shape differs')
    return {**value, 'refresh_failed': value['refresh_failed'] or value['identity'] != identity,
            'models': validate_catalog_rows(value['models'])}


def _signed_in_auth_home(store, transport: str, preferred_role=None):
    try:
        from .native_cli_auth import PROFILES, _login_present, _portable_home
        state_root = getattr(store, 'state_root', None)
        if state_root is None:
            state_root = store.root.parent.parent
        roles = ((preferred_role, *(r for r in PROFILES if r != preferred_role))
                 if preferred_role in PROFILES else PROFILES)
        for role in roles:
            if _login_present(state_root, transport, role):
                return _portable_home(state_root, role)
    except (OSError, ValueError, AttributeError):
        return None
    return None


def refresh_cli_model_catalog(store, component, *, force=False, preferred_role=None):
    """Best-effort metadata inside the already bounded CLI updater.

    A shared execution lease pins the actual release while probing. Discovery
    failure never changes activation, configuration, or the working executable.
    No credentials are read. A failed refresh keeps the last complete list and its release identity.
    """
    if component not in TRANSPORTS:
        return
    try:
        with store.lock(component):
            record = store.record(component)
            if record is None:
                return
            identity = _identity(record)
            path = store.directory(component) / 'model-catalog.json'
            try:
                prior = _read(path, identity)
            except (OSError, ValueError, TypeError):
                prior = None
            if not force and prior and not prior['refresh_failed'] and 0 <= time.time_ns() - prior['checked_at_ns'] < 86400 * 10**9:
                return
            if 'sdk_version' in record['current']:
                python, executable = store.paths(record['current'])
            else:
                executable = (store.directory(component) / record['current']['directory'] /
                              record['current']['lock']['probe']['executable'])
            try:
                if executable.is_symlink() or not executable.is_file():
                    raise ValueError('CLI executable is unavailable')
                before = executable.stat()
                if before.st_size != identity['executable_bytes']:
                    raise ValueError('CLI executable size differs from the active release')
                if component == COMPONENT:
                    auth_home = _signed_in_auth_home(store, 'codex_cli', preferred_role)
                    if auth_home is not None:
                        try:
                            rows = probe_codex_models(executable, path.parent, auth_home=auth_home)
                        except Exception:
                            rows = probe_codex_models(executable, path.parent)
                    else:
                        rows = probe_codex_models(executable, path.parent)
                elif component == 'cli.grok':
                    rows = probe_grok_models(executable, path.parent)
                elif component == 'cli.antigravity':
                    auth_home = _signed_in_auth_home(store, 'antigravity_cli', preferred_role)
                    rows = probe_antigravity_models(executable, path.parent, auth_home=auth_home)
                else:
                    rows = probe_claude_models(executable, path.parent, python)
                rows = validate_catalog_rows(rows)
                if not rows:
                    raise ValueError("Model list is empty")
                after = executable.stat()
                if (before.st_size, before.st_mtime_ns, before.st_ino) != (
                        after.st_size, after.st_mtime_ns, after.st_ino):
                    raise ValueError('CLI executable changed during discovery')
                value = {'schema_version': 1, 'source': SOURCE, 'identity': identity,
                         'checked_at_ns': time.time_ns(), 'refresh_failed': False, 'models': rows}
            except Exception:
                # Optional metadata cannot block an otherwise working CLI. Do not
                # persist provider stderr, config, auth or arbitrary exception text.
                value = ({**prior, 'refresh_failed': True} if prior is not None else {
                    'schema_version': 1, 'source': SOURCE, 'identity': identity,
                    'checked_at_ns': time.time_ns(), 'refresh_failed': True, 'models': []})
            write_document(path, value, max_bytes=MAX_CATALOG_BYTES)
    except (OSError, ValueError, RuntimeError):
        # Busy update/invalid state/unwritable cache: status remains unavailable
        # or visibly dated. The caller's update outcome must remain authoritative.
        return


class NativeCliModelCatalogStore:
    def __init__(self, state_root):
        self.runtime = NativeCliRuntimeStore(state_root)
        self.claude = ClaudeSdkRuntimeStore(state_root)
        self.codex = CodexSdkRuntimeStore(state_root)

    def snapshot(self):
        """Bounded local read only: never spawn a CLI on a UI status request."""
        result = {transport: {'status': 'unavailable', 'models': [],
                  'detail': 'No saved model list for this installed version. Use its default model, or enter a model ID in Advanced. Lists refresh when the CLI is installed or updated. Use Runtime updates to refresh.'}
                  for transport in TRANSPORTS.values()}
        for component, transport in TRANSPORTS.items():
            try:
                store = self.claude if component == 'cli.claude' else self.runtime
                if component == COMPONENT and self.codex.record() is not None:
                    store = self.codex
                record = store.record(component)
                if record is None:
                    continue
                row = _read(store.directory(component) / 'model-catalog.json', _identity(record))
                result[transport] = {
                    'status': 'stale' if row['refresh_failed'] and row['models'] else
                              'unavailable' if row['refresh_failed'] else 'available',
                    'models': row['models'], 'cli_version': row['identity']['cli_version'],
                    'checked_at_ns': row['checked_at_ns'], 'source': SOURCE,
                    'detail': ('Model list not refreshed; showing the last complete list. '
                               if row['refresh_failed'] and row['models'] else
                               'Model discovery unavailable; enter the model ID manually. '
                               if row['refresh_failed'] else '') + DETAIL,
                }
            except (OSError, ValueError, TypeError, KeyError, StopIteration) as noted:
                # A missing first list or invalid cache is an ordinary unavailable snapshot.
                if not isinstance(noted, (FileNotFoundError, ValueError)):
                    note_failure("native_cli_catalog.read_failed",
                                 "A CLI's saved model catalog or release record could not be read; "
                                 "that CLI shows no saved model list.",
                                 component="native_cli_model_catalog_store", error=noted,
                                 code="catalog_or_record_unreadable", correlation={"component_id": component})
        return result
