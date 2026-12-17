"""Small cached upstream metadata, separate from installation authority."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib.metadata
from pathlib import Path
import re
import threading
import time

from packaging.version import InvalidVersion

from .bounded_json import read_bounded_json, loads_bounded_json
from .job_document_store import JobDocumentError
from .native_cli_runtime import write_document
from .claude_sdk_runtime import CodexSdkRuntimeStore, latest_compatible_version, stable_sdk_version
from .native_cli_startup import ACCOUNT_SOURCES
from .native_cli_updates import BoundedNativeCliUpdateFetcher, NativeCliUpdateError, _latest_version, _version, release_status

REPOSITORIES = {
    'inference.llama-cpp.stock': 'ggml-org/llama.cpp',
    'inference.llama-cpp.stock-cuda': 'ggml-org/llama.cpp',
    'inference.llama-cpp.stock-next': 'ggml-org/llama.cpp',
    'inference.llama-cpp.expert-cache': 'csantiago78/llama.cpp',
    'inference.llama-cpp.buun': 'spiritbuun/buun-llama-cpp',
    'inference.llama-cpp.rotor': 'johndpope/llama-cpp-turboquant',
    'inference.llama-cpp.prism': 'PrismML-Eng/llama.cpp',
    'inference.llamampere': 'JakeATX/llamAmpere',
    'inference.beellama': 'Anbeeld/beellama.cpp',
    'inference.ik-llama': 'ikawrakow/ik_llama.cpp',
    'inference.ninfer-3090': 'ashalliants/ninfer-3090',
    'inference.exllamav3': 'theroyallab/tabbyAPI',
    'inference.hyperqwen': 'syv-ai/HyperQwen',
    'inference.strata': 'Niko1221/Strata',
    'inference.tqllm': 'turbo-tan/tqllm',
    'inference.magnitude': 'magnitudedev/magnitude',
    'inference.maya': 'mw00/project-maya',
}
ENGINE_RELEASES = {'inference.sglang': 'sgl-project/sglang', 'inference.vllm': 'vllm-project/vllm',
                   'inference.vllm-isolated': 'vllm-project/vllm',
                   'omni.comfyui': 'Comfy-Org/ComfyUI'}
COMFY_PACKAGES = {
    'comfy.frontend': ('comfyui-frontend-package', 'ComfyUI frontend'),
    'comfy.templates': ('comfyui-workflow-templates', 'ComfyUI workflow templates'),
    'comfy.docs': ('comfyui-embedded-docs', 'ComfyUI node documentation'),
}
PACKAGES = {'sdk.lmstudio-python': 'lmstudio', **{key: value[0] for key, value in COMFY_PACKAGES.items()}}
UPSTREAM_IDS = (*REPOSITORIES, *ENGINE_RELEASES, *PACKAGES, 'sdk.lmstudio-js')
MIN_CHECK_NS = 60 * 10**9
FRESH_NS = 12 * 3600 * 10**9
_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+/@:-]{0,255}\Z')


def _ref(value):
    if not isinstance(value, str) or not _REF.fullmatch(value):
        raise ValueError('Upstream identity is invalid')
    return value


def source_for(component):
    if component in ('inference.ninfer-3090', 'inference.maya'):
        repo = REPOSITORIES[component]
        return 'release', f'https://api.github.com/repos/{repo}/releases/latest', f'https://github.com/{repo}/releases'
    if component in ENGINE_RELEASES:
        repo = ENGINE_RELEASES[component]
        return 'release', f'https://api.github.com/repos/{repo}/releases/latest', f'https://github.com/{repo}/releases'
    if component in REPOSITORIES:
        repo = REPOSITORIES[component]
        return ('commit', f'https://api.github.com/repos/{repo}/commits?per_page=1',
                f'https://github.com/{repo}')
    if component in PACKAGES:
        package = PACKAGES[component]
        return 'pypi', f'https://pypi.org/pypi/{package}/json', f'https://pypi.org/project/{package}/'
    if component == 'sdk.lmstudio-js':
        return 'npm', 'https://registry.npmjs.org/@lmstudio%2Fsdk/latest', 'https://github.com/lmstudio-ai/lmstudio-js'
    return None


class RuntimeUpdateInventory:
    def __init__(self, state_root, component_state, cli_updates, *, fetcher=None, clock=time.time_ns, optional_releases=None):
        directory = Path(state_root).absolute() / 'component-updates'
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if directory.is_symlink() or directory.resolve() != directory:
            raise ValueError('Runtime update cache needs real portable state storage')
        self.path = directory / 'runtime-upstream.json'
        self.state = component_state
        self.optional_releases = optional_releases
        self.cli = cli_updates
        self.fetcher = fetcher or BoundedNativeCliUpdateFetcher()
        self.clock = clock
        from .shared_dependency_graph import SharedPythonGraph
        self._comfy_versions = SharedPythonGraph().constraints
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread = None
        self._startup_error = None

    def _component_state(self):
        return (self.state.observe() if self.optional_releases is None else
                self.optional_releases.read_view(self.state)[1])['components']

    def _selected_for_observation(self, component):
        if self.optional_releases is None:
            return None
        try:
            return self.optional_releases.selected(component)
        except (JobDocumentError, ValueError, KeyError, TypeError, OSError):
            # The read view records unreadable selections and uses the base state.
            return None

    def _comfy_packages(self):
        selected = self._selected_for_observation('omni.comfyui')
        if selected is not None:
            return selected['prepared']['lock'].get('isolated_runtime', {}).get('packages', {})
        return {}

    @staticmethod
    def _package_version(package, scoped_packages):
        try:
            return scoped_packages[package] if package in scoped_packages else importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            return None

    def _background_sources(self):
        state = self._component_state()
        installed = {component for component in UPSTREAM_IDS if state.get(component, {}).get('status') == 'installed'}
        if 'omni.comfyui' in installed:
            scoped_packages = self._comfy_packages()
            installed.update(component for component, (package, _) in COMFY_PACKAGES.items()
                             if component in UPSTREAM_IDS and self._package_version(package, scoped_packages))
        # Bundled SDKs and account runtimes remain available from a manual check.
        return {source_for(component)[:2] for component in installed}

    def start(self):
        if self._thread is not None or self._cancel.is_set():
            return
        try:
            if not self._background_sources():
                return
        except Exception as error:
            self._startup_error = type(error).__name__
            return

        def run():
            try:
                self.refresh(cancelled=self._cancel.is_set, force=False)
            except Exception as error:
                self._startup_error = type(error).__name__
        self._thread = threading.Thread(target=run, name='ar-runtime-upstream-startup', daemon=True)
        self._thread.start()

    def stop(self):
        self._cancel.set()
        if self._thread is not None:
            self._thread.join(15)
            if self._thread.is_alive():
                raise RuntimeError('Upstream metadata check is still stopping')

    def _load(self):
        if not self.path.exists():
            return {}
        try:
            if self.path.is_symlink():
                raise ValueError('Update cache cannot be a link')
            value = read_bounded_json(self.path, max_bytes=65536)
            if set(value) != {'schema_version', 'sources'} or value['schema_version'] != 1:
                raise ValueError('Invalid update cache')
            sources = value['sources']
            if not isinstance(sources, dict) or len(sources) > 32:
                raise ValueError('Update source bound exceeded')
            account_urls = {url: kind for kind, url in ACCOUNT_SOURCES.values()}
            allowed = {source_for(k)[1] for k in UPSTREAM_IDS} | account_urls.keys()
            for url, row in sources.items():
                if (url not in allowed or not isinstance(row, dict)
                        or set(row) != {'ref', 'checked_at_ns', 'attempted_at_ns', 'error'}
                        or type(row['checked_at_ns']) is not int or row['checked_at_ns'] < 0
                        or type(row['attempted_at_ns']) is not int or row['attempted_at_ns'] < 1
                        or row['error'] not in {None, 'check_failed'}):
                    raise ValueError('Invalid cached update source')
                if row['ref'] is not None:
                    _ref(row['ref'])
                    if account_urls.get(url) == "account_sdk":
                        stable_sdk_version(row["ref"])
                    elif url in account_urls:
                        _version(row["ref"], "CLI stable version")
            return sources
        except (OSError, ValueError, TypeError, KeyError, NativeCliUpdateError):
            return {}  # Never turn an invalid cache into installation authority.

    def refresh(self, *, cancelled=lambda: False, force=True):
        caller_cancelled = cancelled
        def cancelled():
            return self._cancel.is_set() or caller_cancelled()
        deadline = time.monotonic() + 90
        while not self._lock.acquire(timeout=.1):
            if cancelled():
                return {'checked_sources': 0, 'cancelled': True, 'inventory': self.observe()}
            if time.monotonic() >= deadline:
                raise RuntimeError('A previous upstream check is still active; cached status is available')
        try:
            saved = self._load()
            now = max(1, self.clock())
            sources = {source_for(k)[:2] for k in UPSTREAM_IDS} if force else self._background_sources()
            if force and self.cli is not None:  # A person asked to check. Startup never contacts account runtime authorities.
                sources.update(ACCOUNT_SOURCES.values())
            due = [(kind, url) for kind, url in sorted(sources)
                   if not 0 <= now - saved.get(url, {}).get('attempted_at_ns', 0) < (
                       MIN_CHECK_NS if force or saved.get(url, {}).get('error') else FRESH_NS)]

            def check(item):
                kind, url = item
                if cancelled():
                    return None
                previous = saved.get(url, {})
                try:
                    payload = self.fetcher.fetch(url, accept='text/plain' if kind == 'account_cli' else 'application/json',
                                                 timeout_seconds=3)
                    value = None if kind == 'account_cli' else loads_bounded_json(payload, max_bytes=4 * 1024**2)
                    if kind == 'commit':
                        ref = value[0]['sha']
                        if not re.fullmatch(r'[0-9a-f]{40}', ref):
                            raise ValueError('Invalid commit identity')
                    elif kind == 'account_cli':
                        ref = _latest_version('cli.grok', payload)
                    elif kind == 'account_cli_antigravity':
                        ref = _latest_version('cli.antigravity', payload)
                    elif kind == 'account_sdk':
                        ref = latest_compatible_version(value)
                    elif kind == 'release':
                        if value.get('draft') is not False or value.get('prerelease') is not False:
                            raise ValueError('A stable release is required')
                        ref = value['tag_name'].removeprefix('v')
                    else:
                        ref = value['info']['version'] if kind == 'pypi' else value['version']
                    row = {'ref': _ref(ref), 'checked_at_ns': now, 'attempted_at_ns': now, 'error': None}
                except Exception:
                    row = {'ref': previous.get('ref'), 'checked_at_ns': previous.get('checked_at_ns', 0),
                           'attempted_at_ns': now, 'error': 'check_failed'}
                return url, row

            if due and not cancelled():
                # At most two requests at once; duplicate engine families share one response.
                with ThreadPoolExecutor(max_workers=2, thread_name_prefix='ar-runtime-check') as pool:
                    for result in pool.map(check, due):
                        if result is not None:
                            saved[result[0]] = result[1]
                if not cancelled():
                    write_document(self.path, {'schema_version': 1, 'sources': saved})
            return {'checked_sources': len(due), 'cancelled': cancelled(), 'inventory': self.observe()}
        finally:
            self._lock.release()

    def observe(self):
        saved = self._load()
        now = max(1, self.clock())
        state = self._component_state()
        rows = []
        for item in self.state.catalog['components']:
            if not item['id'].startswith('inference.') and item['id'] != 'omni.comfyui':
                continue
            entry = state.get(item['id'], {})
            target = item['target']
            selected = self._selected_for_observation(item['id'])
            update = bool(selected is None and entry.get('installed_version') and (
                entry.get('installed_version') != target['version'] or entry.get('installed_ref') != target['ref']))
            rows.append({'id': item['id'], 'name': item['display_name'],
                         'installed_version': entry.get('installed_version'),
                         'installed_ref': entry.get('installed_ref'),
                         'selected_release': None if selected is None else {
                             'scope_id': selected['scope_id'],
                             'version': selected['prepared']['catalog']['components'][0]['target']['version'],
                             'ref': selected['prepared']['catalog']['components'][0]['target']['ref']},
                         'offered_version': target['version'], 'offered_ref': target['ref'],
                         'qualified_update_available': update,
                         # Both native archives and optional Python packs have an
                         # existing review path. That review identifies any shared
                         # runtime delivery blocker; package type alone cannot.
                         'installation_path': 'review_installation',
                         'requires_idle_engine': True, 'requires_build': item['requires_build'],
                         'estimate': dict(item['estimate'])})
        from .lm_studio import SDK_VERSION
        from .lm_studio_load_options import MANAGEMENT_SDK_VERSION
        python_sdk = self._package_version('lmstudio', {})
        for component, name, offered, installed in (
                ('sdk.lmstudio-python', 'LM Studio Python SDK', SDK_VERSION, python_sdk),
                ('sdk.lmstudio-js', 'LM Studio JavaScript SDK', MANAGEMENT_SDK_VERSION, MANAGEMENT_SDK_VERSION)):
            rows.append({'id': component, 'name': name, 'installed_version': installed,
                         'offered_version': offered, 'offered_ref': offered,
                         'qualified_update_available': bool(installed and installed != offered),
                         'installation_path': 'runtime_delivery', 'requires_idle_engine': True,
                         'requires_build': False, 'estimate': None})
        comfy_packages = self._comfy_packages()
        for component, (package, name) in COMFY_PACKAGES.items():
            installed = self._package_version(package, comfy_packages)
            offered = self._comfy_versions[package]
            rows.append({'id': component, 'name': name, 'installed_version': installed,
                         'offered_version': offered, 'offered_ref': offered,
                         'qualified_update_available': bool(not comfy_packages and installed and installed != offered),
                         'installation_path': 'review_installation' if comfy_packages else 'runtime_delivery', 'requires_idle_engine': True,
                         'requires_build': False, 'estimate': None})
        for row in rows:
            source = source_for(row['id'])
            observed = saved.get(source[1], {}) if source else {}
            observed_ref = observed.get('ref')
            offered = ((row.get('installed_ref') or row['offered_ref']) if source and source[0] == 'commit'
                else (row['installed_version'] or row['offered_version']).split('+')[0])
            component = row['id']
            state_id = 'omni.comfyui' if component in COMFY_PACKAGES else component
            installed = row['installed_version']
            newer = False
            if (installed and observed_ref and source and source[0] != 'commit'
                    and state.get(state_id, {}).get('status') == 'installed'):
                try:
                    newer = release_status(installed, observed_ref) == 'update_available'
                except InvalidVersion:
                    pass  # Opaque revisions cannot establish version order.
            row['upstream'] = {'url': source[2] if source else None, 'ref': observed_ref, 'newer': newer,
                'checked_at_ns': observed.get('checked_at_ns', 0), 'error': observed.get('error'),
                'stale': not 0 <= now - observed.get('checked_at_ns', 0) < FRESH_NS,
                'differs': observed_ref is not None and observed_ref != offered,
                'comparison': 'different_revision_not_qualified' if source and source[0] == 'commit' else 'version_difference_not_qualified'}
        cli = self.cli.observe() if self.cli else None
        for row in (cli or {}).get("components", []):
            observed = saved.get(row.get("source_url"), {})
            if observed.get("ref") and observed["checked_at_ns"] > row["checked_at_ns"]:
                latest, installed = observed["ref"], row["installed_version"]
                try:
                    legacy = (row["component_id"] == "cli.codex" and installed and
                              not CodexSdkRuntimeStore(self.path.parent.parent).record())
                except (OSError, ValueError):
                    continue  # Preserve the account reader's local failure detail.
                row.update(latest_version=latest, checked_at_ns=observed["checked_at_ns"], source="cache",
                           status=release_status(installed, latest, legacy=legacy))
        return {'schema_version': 1, 'entries': rows, 'cli_updates': cli,
                'check_active': self._lock.locked(), 'startup_error': self._startup_error,
                'automatic_installation_from_upstream': False,
                'notice': 'Upstream metadata is for information only. A different revision is not always a newer or installable release. Review qualified packages before changing a runtime.'}
