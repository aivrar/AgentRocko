"""Explicit immutable web bundles and contained, shared Canvas browser previews.

No project command is executed. Only selected, hash-checked assets are served
from an ephemeral loopback origin; the existing browser owns resource admission.
"""
from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import PurePosixPath
import re
import secrets
import threading
import time
import unicodedata
from urllib.parse import unquote, urlsplit

from .application_services import ApplicationPrincipal
from .browser_control import validate_browser_interaction
from .canvas_authority import CanvasConflict, CanvasCancelled
from .distro_containment import DistroShutdownIncomplete
from .workspace_artifact_handoff import owned_copy_workspace

PREVIEW_MEDIA_TYPE = 'application/vnd.agent-rocko.web-preview+json'
MAX_FILES = 32
MAX_BYTES = 8 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_SESSIONS = 4
PREVIEW_TTL_SECONDS = 900
_SHA = re.compile(r'[0-9a-f]{64}')
_TYPES = {'.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript',
          '.json': 'application/json', '.png': 'image/png', '.jpg': 'image/jpeg',
          '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.svg': 'image/svg+xml',
          '.gif': 'image/gif', '.woff': 'font/woff', '.woff2': 'font/woff2',
          '.wav': 'audio/wav', '.mp3': 'audio/mpeg'}
_CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
        "media-src 'self'; connect-src 'none'; frame-src 'none'; object-src 'none'; "
        "worker-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def _path(value):
    if (not isinstance(value, str) or len(value) > 256
            or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]*', value) is None
            or any(p in {'', '.', '..'} for p in value.split('/'))
            or PurePosixPath(value).suffix.lower() not in _TYPES):
        raise ValueError('Preview assets require normalized relative web-file paths')
    return value


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def preview_manifest(payload):
    """Build JSON from finite typed selections, never from model JSON text."""
    entries = payload.get('files')
    if not isinstance(entries, (list, tuple)) or not 1 <= len(entries) <= MAX_FILES:
        raise ValueError('Select 1..32 exact preview files')
    files = []
    for entry in entries:
        if not isinstance(entry, Mapping) or set(entry) != {'path', 'sha256'}:
            raise ValueError('Each preview file requires only path and sha256')
        path = _path(entry['path'])
        digest = entry['sha256']
        if not isinstance(digest, str) or _SHA.fullmatch(digest) is None:
            raise ValueError('Preview requires actual complete-file SHA256 values')
        files.append({'path': path, 'sha256': digest})
    if len({e['path'].casefold() for e in files}) != len(files):
        raise ValueError('Preview paths must be unique, including case')
    entrypoint = _path(payload.get('entrypoint'))
    if PurePosixPath(entrypoint).suffix.lower() != '.html' or entrypoint not in {e['path'] for e in files}:
        raise ValueError('Preview entrypoint must be one of the selected HTML files')
    experiment = payload.get('experiment_id')
    if not isinstance(experiment, str) or not 1 <= len(experiment) <= 128:
        raise ValueError('Preview requires an exact owned copy ID')
    return {'schema_version': 1, 'kind': 'workspace-web-preview',
            'experiment_id': experiment, 'entrypoint': entrypoint,
            'files': sorted(files, key=lambda e: e['path'])}


def publish_preview(canvas, workspace, fabric, context, payload):
    if workspace is None or workspace.artifact_store is not canvas.artifact_store:
        raise ValueError('Managed workspace preview is unavailable')
    if 'workspaces:manage' not in context.principal.scopes:
        raise PermissionError('Workspace manage scope is required for preview publication')
    manifest = preview_manifest(payload)
    label = payload.get('label', 'Live app preview')
    if (not isinstance(label, str) or any(unicodedata.category(ch) == 'Cc' or ch in '\u2028\u2029' for ch in label)):
        raise ValueError('App name must be a single line without control characters')
    label = label.strip()
    if not label or len(label) > 120 or len(label.encode('utf-8')) > 256:
        raise ValueError('App name must contain 1..120 characters and at most 256 UTF-8 bytes')
    content = _json(manifest)
    artifact_id = 'sha256:' + hashlib.sha256(content).hexdigest()
    cancelled = lambda: context.cancelled() or context.deadline_expired()

    def capture():
        with owned_copy_workspace(workspace, fabric, manifest['experiment_id'],
                                  principal_id=context.principal.principal_id) as copied:
            total = 0
            for entry in manifest['files']:
                reviewed = copied.inspect_artifact_file(entry['path'], cancel_check=cancelled)
                if reviewed['sha256'] != entry['sha256']:
                    raise CanvasConflict('A preview file changed since inspection')
                total += reviewed['size_bytes']
                if reviewed['size_bytes'] > MAX_FILE_BYTES or total > MAX_BYTES:
                    raise ValueError('Preview exceeds 2 MiB per file or 8 MiB total')
            for entry in manifest['files']:
                copied.capture_artifact_file(entry['path'], expected_sha256=entry['sha256'],
                                             cancel_check=cancelled)
            if cancelled():
                raise CanvasCancelled('Preview publication cancelled')
            canvas.artifact_store.put_bytes(content, media_type=PREVIEW_MEDIA_TYPE,
                producer='agent-rocko.canvas-preview',
                parent_artifact_ids=tuple(dict.fromkeys('sha256:' + e['sha256'] for e in manifest['files'])),
                provenance={'source': 'owned-workspace-web-preview'}, metadata={})

    node = {'schema_version': 1, 'node_id': payload['node_id'], 'node_kind': 'artifact',
        'reference_id': artifact_id, 'reference_revision': None, 'label': label,
        'annotation': 'Contained preview of selected immutable workspace files.',
        'x': 24, 'y': 24, 'width': 640, 'height': 480, 'z_index': 0,
        'provenance_labels': ['workspace-copy', 'web-preview'], 'permission_labels': []}
    if cancelled():
        raise CanvasCancelled('Preview publication cancelled before Canvas update')
    receipt = canvas.apply(payload['canvas_id'], expected_revision=payload['expected_revision'],
        expected_change_token=payload['expected_change_token'], command_id=payload['command_id'],
        principal_id=context.principal.principal_id, upsert_nodes=[node], prepare_artifacts=capture,
        preserve_node_fields=tuple(field for field in (
            'label', 'annotation', 'x', 'y', 'width', 'height', 'z_index', 'provenance_labels', 'permission_labels'
        ) if field != 'label' or 'label' not in payload))
    return {**receipt.as_dict(), 'node_id': payload['node_id'], 'artifact_id': artifact_id,
            'experiment_id': manifest['experiment_id'], 'content_exposed_as_path': False}


@dataclass
class _Preview:
    canvas_id: str
    artifact_id: str
    preview_id: str
    context: object
    server: HTTPServer
    thread: threading.Thread
    origin: dict | None = None
    session_id: str | None = None
    snapshot: dict | None = None
    expires: float = 0
    stage: str = 'starting_browser'
    started: float = field(default_factory=time.monotonic)
    lock: threading.RLock = field(default_factory=threading.RLock)


class CanvasPreviewRuntime:
    """One shared, resource-governed browser per exact Canvas bundle."""
    def __init__(self, canvas, browser, *, fabric=None):
        self.canvas, self.browser = canvas, browser
        self.fabric = fabric
        self._lock = threading.RLock()
        self._sessions = {}
        self._draining = False
        self._stop = threading.Event()
        self._reaper = None

    def _authorize(
        self,
        context,
        canvas_id,
        artifact_id,
        *,
        write=False,
        active=True,
        require_attached=True,
    ):
        selected = self.canvas.read(canvas_id, principal_id=context.principal.principal_id)
        if write:
            self.canvas._authorize(context.principal.principal_id, 'publish_content',
                selected.owner_capsule_id, selected.session_id, selected.operation_id, selected.project_id)
            if active and selected.lifecycle != 'active':
                raise CanvasConflict('Preview controls require an active Canvas')
        if require_attached:
            if not any(n['node_kind'] == 'artifact' and n['reference_id'] == artifact_id
                       for n in selected.as_dict()['nodes']):
                raise PermissionError('Preview is not attached to this authorized Canvas')
            manifest = self.canvas.artifact_store.verify(artifact_id)
            if manifest.media_type != PREVIEW_MEDIA_TYPE or manifest.size_bytes > 16 * 1024:
                raise ValueError('Choose an exact managed web-preview artifact')
            return manifest
        return selected

    @staticmethod
    def _browser_context(context, preview):
        # The caller never receives this browser principal. Every public read or
        # action rechecks the current Canvas authority before the internal bridge.
        return replace(context, principal=ApplicationPrincipal.internal(
            'canvas-preview/' + preview.preview_id, ('browser:control',)))

    def _manifest(self, manifest):
        raw = b''.join(self.canvas.artifact_store.iter_verified_range(manifest))
        value = json.loads(raw)
        if set(value) != {'schema_version', 'kind', 'experiment_id', 'entrypoint', 'files'} or value['schema_version'] != 1 or value['kind'] != 'workspace-web-preview':
            raise ValueError('Preview manifest is invalid')
        canonical = preview_manifest(value)
        if canonical != value:
            raise ValueError('Preview manifest is not canonical')
        return canonical

    def _assets(self, manifest):
        canonical = self._manifest(manifest)
        assets, total = {}, 0
        for entry in canonical['files']:
            item = self.canvas.artifact_store.verify('sha256:' + entry['sha256'])
            total += item.size_bytes
            if item.size_bytes > MAX_FILE_BYTES or total > MAX_BYTES:
                raise ValueError('Preview assets exceed their byte bounds')
            assets[entry['path']] = (b''.join(self.canvas.artifact_store.iter_verified_range(item)),
                                    _TYPES[PurePosixPath(entry['path']).suffix.lower()])
        return canonical, assets

    def _request_origin(self, context):
        if (self.fabric is None or not context.operation_id
                or not context.principal.principal_id.startswith('capsule/')):
            return None
        from .workflow_delivery_origin import resolve_workflow_continuation
        runtime = self.fabric.task_execution_authority.runtime
        lineage = resolve_workflow_continuation(runtime, context,
            owner_capsule_id=context.principal.principal_id.removeprefix('capsule/'),
            command_id=context.request_id, include_worker_origin=True)
        return (lineage['origin'] if 'origin' in lineage
                else runtime.delivery.journal.root(lineage['root_id'])['origin'])

    def open(self, context, canvas_id, artifact_id):
        manifest = self._authorize(context, canvas_id, artifact_id, write=True)
        if context.cancelled() or context.deadline_expired():
            raise CanvasCancelled('Preview start cancelled before resource admission')
        origin_identity = self._request_origin(context)
        with self._lock:
            expired = next((p for p in self._sessions.values() if
                (p.canvas_id, p.artifact_id) == (canvas_id, artifact_id)
                and p.expires <= time.monotonic()), None)
        if expired is not None:
            self._close(expired)
        with self._lock:
            existing = next((p for p in self._sessions.values() if
                (p.canvas_id, p.artifact_id) == (canvas_id, artifact_id)), None)
        if existing:
            with existing.lock:
                with self._lock:
                    retained = self._sessions.get(existing.preview_id) is existing
                if retained:
                    if existing.stage != 'closing_failed' and (
                        not existing.session_id or self._browser_alive(context, existing)
                    ):
                        return self._summary(existing)
                    self._close(existing)
        with self._lock:
            # A concurrent opener may already own a new starting/live preview.
            existing = next((p for p in self._sessions.values() if
                (p.canvas_id, p.artifact_id) == (canvas_id, artifact_id)), None)
            if existing:
                return self._summary(existing)
            if self._draining or len(self._sessions) >= MAX_SESSIONS:
                raise CanvasConflict('Managed preview capacity is full or shutting down')
            value, assets = self._assets(manifest)
            prefix = '/' + secrets.token_urlsafe(24) + '/'

            class Handler(BaseHTTPRequestHandler):
                def setup(self):
                    super().setup()
                    self.connection.settimeout(2)

                def do_GET(self):
                    parsed = urlsplit(self.path)
                    path = unquote(parsed.path)
                    item = assets.get(path[len(prefix):]) if path.startswith(prefix) else None
                    if (time.monotonic() >= preview.expires
                            or self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}'
                            or parsed.query or item is None):
                        self.send_error(404)
                        return
                    content, media_type = item
                    self.send_response(200)
                    self.send_header('Content-Type', media_type)
                    self.send_header('Content-Length', str(len(content)))
                    self.send_header('Content-Security-Policy', _CSP)
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self.send_header('Referrer-Policy', 'no-referrer')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
                    self.end_headers()
                    self.wfile.write(content)

                def log_message(self, *args):
                    pass

            server = HTTPServer(('127.0.0.1', 0), Handler)
            server.timeout = 1
            thread = threading.Thread(target=server.serve_forever,
                kwargs={'poll_interval': .1}, daemon=True, name='ar-canvas-preview')
            preview = _Preview(canvas_id, artifact_id, secrets.token_hex(16), context,
                               server, thread, origin=origin_identity,
                               expires=time.monotonic() + PREVIEW_TTL_SECONDS)
            self._sessions[preview.preview_id] = preview
            try:
                thread.start()
                if self._reaper is None:
                    reaper = threading.Thread(target=self._reap, daemon=True,
                                              name='ar-canvas-preview-expiry')
                    reaper.start()
                    self._reaper = reaper
            except BaseException:
                if thread.is_alive():
                    server.shutdown()
                    thread.join(timeout=3)
                server.server_close()
                self._sessions.pop(preview.preview_id, None)
                raise
        with preview.lock:
            try:
                with self._lock:
                    if (
                        self._draining
                        or preview.stage == 'closed'
                        or self._sessions.get(preview.preview_id) is not preview
                    ):
                        raise CanvasConflict('Managed preview closed before browser startup')
                if context.cancelled() or context.deadline_expired():
                    raise CanvasCancelled('Preview start cancelled before browser startup')
                bound = self._browser_context(context, preview)
                origin = f'http://127.0.0.1:{server.server_port}'
                opened = self.browser.open_managed_preview(bound, origin=origin, viewport=(960, 640))
                preview.session_id = opened['session_id']
                preview.stage = 'opening_app'
                self.browser.navigate(bound, session_id=preview.session_id,
                    url=origin + prefix + value['entrypoint'], policy='private_exact',
                    confirm_private=True, timeout_seconds=20)
                preview.stage = 'ready'
                return self._summary(preview)
            except BaseException:
                if preview.session_id is None:
                    with self._lock:
                        if self._sessions.get(preview.preview_id) is preview:
                            self._sessions.pop(preview.preview_id, None)
                self._close(preview)
                raise

    @staticmethod
    def _summary(preview):
        return {'schema_version': 1, 'preview_id': preview.preview_id,
            'canvas_id': preview.canvas_id, 'artifact_id': preview.artifact_id,
            'state': ('closed' if preview.stage in {'closed', 'closing_failed'} else
                      'ready' if preview.stage == 'ready' and preview.session_id else 'starting'),
            'stage': preview.stage,
            'elapsed_ms': max(0, int((time.monotonic() - preview.started) * 1000)),
            'expires_in_seconds': max(0, int(preview.expires - time.monotonic())),
            'isolated': True, 'content_exposed_as_path': False}

    def _selected(
        self,
        context,
        canvas_id,
        artifact_id,
        preview_id,
        *,
        write=False,
        active=True,
        require_attached=True,
    ):
        self._authorize(
            context,
            canvas_id,
            artifact_id,
            write=write,
            active=active,
            require_attached=require_attached,
        )
        with self._lock:
            selected = self._sessions.get(preview_id)
        if selected is None or (selected.canvas_id, selected.artifact_id) != (canvas_id, artifact_id):
            raise CanvasConflict('Preview is unavailable; reopen the saved bundle')
        if selected.expires <= time.monotonic():
            self._close(selected)
            raise CanvasConflict('Preview expired; reopen the saved bundle')
        return selected

    def _browser_alive(self, context, preview):
        sessions = self.browser.list_sessions(self._browser_context(context, preview))['sessions']
        return any(row['session_id'] == preview.session_id for row in sessions)

    def lookup(self, context, canvas_id, artifact_id):
        self._authorize(context, canvas_id, artifact_id)
        with self._lock:
            existing = next((p for p in self._sessions.values() if
                (p.canvas_id, p.artifact_id) == (canvas_id, artifact_id)
                and p.expires > time.monotonic()), None)
        if existing and (
            existing.stage == 'closing_failed'
            or (existing.stage == 'ready' and existing.session_id and not self._browser_alive(context, existing))
        ):
            existing = None
        return (self._summary(existing) if existing else
                {'canvas_id': canvas_id, 'artifact_id': artifact_id, 'state': 'closed'})

    def view(self, context, canvas_id, artifact_id, preview_id, *, frame=False):
        selected = self._selected(context, canvas_id, artifact_id, preview_id)
        with selected.lock:
            if selected.stage != 'ready' or not selected.session_id:
                raise CanvasConflict('Preview is not ready; wait or reopen the saved bundle')
            bound = self._browser_context(context, selected)
            if frame:
                # Transient frames do not create a new durable artifact per poll.
                image = self.browser.preview_frame(bound, session_id=selected.session_id)
                return {**self._summary(selected), 'frame': 'data:image/png;base64,' + base64.b64encode(image).decode(),
                        'snapshot': selected.snapshot}
            snapshot = self.browser.snapshot(bound, session_id=selected.session_id,
                include_text=True, max_nodes=100, max_text_bytes=8000, timeout_seconds=10)
            screenshot = self.browser.screenshot(bound, session_id=selected.session_id,
                full_page=False, timeout_seconds=10, register_capture=False)
            # This exact image was disclosed after the caller's Canvas read
            # authorization. Do not grant access to the internal browser session.
            self.browser._remember_captured_image(context, screenshot['artifact']['artifact_id'])
            selected.snapshot = dict(snapshot)
            return {**self._summary(selected), 'snapshot': dict(snapshot),
                    'screenshot': dict(screenshot)}

    def interact(self, context, payload):
        selected = self._selected(context, payload['canvas_id'], payload['artifact_id'], payload['preview_id'], write=True)
        with selected.lock:
            if selected.stage != 'ready' or not selected.session_id:
                raise CanvasConflict('Preview is not ready; wait or reopen the saved bundle')
            interaction = {k: v for k, v in payload.items()
                           if k not in {'canvas_id', 'artifact_id', 'preview_id'}}
            interaction.update(action='interact', session_id=selected.session_id, confirm=True,
                               timeout_seconds=10, observe_after=True)
            validated = validate_browser_interaction(interaction)
            if validated['interaction'] not in {'click', 'fill', 'select_option', 'press', 'check', 'uncheck'}:
                raise ValueError('Preview supports clicks, fields, selectors, checks and hotkeys')
            result = self.browser.action(self._browser_context(context, selected), **validated)
            # Watching must not take a fresh semantic snapshot and invalidate
            # the model's refs. Keep the actual post-action observation for UI.
            selected.snapshot = dict(result['observation']) if 'observation' in result else None
            return {**self._summary(selected), 'interaction': dict(result)}

    def has_sessions_for_canvas(self, canvas_id: str) -> bool:
        with self._lock:
            return any(item.canvas_id == canvas_id for item in self._sessions.values())

    def close_for_canvas(self, canvas_id: str) -> int:
        """Close every active managed preview session bound to a deleted Canvas."""
        with self._lock:
            targets = tuple(
                item for item in self._sessions.values() if item.canvas_id == canvas_id
            )
        closed = 0
        for item in targets:
            try:
                self._close(item)
                closed += 1
            except Exception:
                # Retain uncleaned sessions for shutdown/reaper retry; never claim clean.
                pass
        return closed

    def close_unattached_for_canvas(self, canvas_id: str, attached_artifact_ids) -> int:
        """Close managed preview sessions on a Canvas whose artifact node was removed."""
        retained = frozenset(attached_artifact_ids)
        with self._lock:
            targets = tuple(
                item
                for item in self._sessions.values()
                if item.canvas_id == canvas_id and item.artifact_id not in retained
            )
        closed = 0
        for item in targets:
            try:
                self._close(item)
                closed += 1
            except Exception:
                pass
        return closed

    def close(self, context, canvas_id, artifact_id, preview_id):
        canvas_deleted = False
        try:
            canvas_snapshot = self._authorize(
                context,
                canvas_id,
                artifact_id,
                write=True,
                active=False,
                require_attached=False,
            )
            canvas_deleted = getattr(canvas_snapshot, 'lifecycle', None) == 'deleted'
        except KeyError:
            with self._lock:
                candidate = self._sessions.get(preview_id)
            if (
                candidate is None
                or (candidate.canvas_id, candidate.artifact_id) != (canvas_id, artifact_id)
            ):
                raise
            if candidate.context.principal.principal_id != context.principal.principal_id:
                raise PermissionError('Preview is not attached to this authorized Canvas')
            self._close(candidate)
            return {'preview_id': preview_id, 'closed': True, 'clean': True}
        with self._lock:
            selected = self._sessions.get(preview_id)
        if selected is None or (selected.canvas_id, selected.artifact_id) != (canvas_id, artifact_id):
            if canvas_deleted:
                return {'preview_id': preview_id, 'closed': True, 'clean': True}
            raise CanvasConflict('Preview is unavailable; reopen the saved bundle')
        self._close(selected)
        return {'preview_id': preview_id, 'closed': True, 'clean': True}

    def _close(self, selected):
        with selected.lock:
            if selected.stage == 'closed':
                with self._lock:
                    self._sessions.pop(selected.preview_id, None)
                return
            try:
                if selected.session_id:
                    self.browser.close_managed_preview(self._browser_context(selected.context, selected),
                                                       session_id=selected.session_id)
                    selected.session_id = None
            finally:
                selected.stage = 'closing_failed'
                if selected.thread.is_alive():
                    selected.server.shutdown()
                selected.server.server_close()
                if selected.thread.is_alive():
                    selected.thread.join(timeout=3)
            selected.stage = 'closed'
            with self._lock:
                self._sessions.pop(selected.preview_id, None)

    def _reap(self):
        while not self._stop.wait(5):
            with self._lock:
                candidates = tuple(self._sessions.values())
            for item in candidates:
                try:
                    if item.expires <= time.monotonic():
                        self._close(item)
                    elif item.stage == 'ready' and item.lock.acquire(blocking=False):
                        try:
                            if (item.stage == 'ready' and item.session_id
                                    and not self._browser_alive(item.context, item)):
                                self._close(item)
                        finally:
                            item.lock.release()
                except Exception:
                    pass  # Retain it for shutdown retry; never claim clean.

    def stop_all(self):
        with self._lock:
            self._draining = True
            selected = tuple(self._sessions.values())
        self._stop.set()
        if self._reaper:
            self._reaper.join(timeout=6)
        failures = []
        for item in selected:
            try:
                self._close(item)
            except Exception:
                failures.append(item.preview_id)
        if failures or self._sessions:
            raise DistroShutdownIncomplete('One or more managed preview resources need cleanup retry')
        return {'clean': True}


@dataclass
class CanvasPreviewShutdownParticipant:
    runtime: CanvasPreviewRuntime
    participant_id: str = 'canvas-preview'

    def stop(self):
        return self.runtime.stop_all()
