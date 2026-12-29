"""Small, bounded HTTP projection of repository connection state.

The served UI is a client projection. It may advance its own immutable
``ConnectionSnapshot`` with ordered connection events, but it never mutates the
repository checkpoint or becomes a second workflow authority.
"""

from __future__ import annotations

import hashlib
import html
import http.client
import ipaddress
import json
import logging
import os
import re
import socket
import sqlite3
import ssl
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol
from urllib.parse import parse_qs, quote, urlsplit

from .application_service_http import (
    ApplicationServiceHttpAdapter,
    ApplicationServiceHttpRequest,
    ApplicationServiceHttpResponse,
    MAX_APPLICATION_SERVICE_QUERY_BYTES,
    validate_unique_security_headers,
)
from .application_services import ApplicationServiceRegistry
from .bounded_json import BoundedJsonError, loads_bounded_json
from .connection_authority import CONNECTION_APPLIED, apply_connection_event
from .contract_spine.connection import ConnectionEvent, ConnectionSnapshot
from .contract_spine.session import SessionIdentity
from .connector_application_services import CONNECTOR_OAUTH_CALLBACK_PATH
from .first_party_ui import (
    FIRST_PARTY_UI_SERVICE_PREFIX,
    FIRST_PARTY_UI_SESSION_PATH,
    FIRST_PARTY_UI_CANCEL_PATH,
    MAX_FIRST_PARTY_UI_CANCEL_BYTES,
    FIRST_PARTY_UI_INITIAL_SCOPES,
    FirstPartyUiError,
    FirstPartyUiHttpAdapter,
    FirstPartyUiSessionAuthority,
    runtime_host_platform,
    validate_unique_first_party_ui_headers,
)
from .model_harness_runtime import (
    ExplicitOperationStartRequired,
    HarnessOperationCancelled,
    HarnessOperationPaused,
    IndeterminateModelAttempt,
    ModelHarnessRuntimeError,
)
from .model_provider import ModelExecutionCancelled, ModelProviderError
from .openai_compatibility import (
    OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
    OPENAI_COMPATIBILITY_MODELS_PATH,
    OpenAICompatibleHttpAdapter,
    OpenAICompatibleHttpRequest,
)
from .repository_vertical_slice import (
    RepositoryVerticalSlice,
    RepositoryVerticalSliceOperation,
)
from .product_registry import (
    AGENT_ROCKO_SERVICE_ID,
    DEFAULT_AGENT_ROCKO_HOST,
    DEFAULT_AGENT_ROCKO_PORT,
    load_product_manifest,
)
from .product_artifacts import (
    ProductArtifactCancellationError,
    ProductArtifactError,
    ProductArtifactStore,
)
from .product_application_services import (
    MAX_REMOTE_BINARY_ARTIFACT_RANGE_BYTES,
    build_core_product_application_services,
)
from .remote_ingress import (
    RemoteIngressAuthority,
    RemoteIngressBindPolicy,
    RemoteIngressError,
)
from .vme_project_store import MAX_VME_PROJECT_BYTES, VmeProjectConflictError


class _StreamHeartbeat:
    """Source308b: writes to one open event stream, events and heartbeats alike, under one lock. Once started, a
    comment line goes out whenever the stream has been quiet for `interval` seconds; a failed write ends the
    heartbeat (the next event's write reports the disconnect). Stopped before the terminal event is written."""

    def __init__(self, wfile, interval: float | None = None) -> None:
        self._wfile = wfile
        self._interval = STREAM_HEARTBEAT_SECONDS if interval is None else interval
        self._lock = threading.Lock()
        self._last = time.monotonic()
        self._stop = threading.Event()
        self.disconnected = threading.Event()
        self._thread: threading.Thread | None = None

    def write(self, data: bytes) -> None:
        with self._lock:
            if self.disconnected.is_set():
                raise BrokenPipeError("stream disconnected")
            try:
                self._wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
                self.disconnected.set()
                raise
            self._last = time.monotonic()

    def flush(self) -> None:
        with self._lock:
            if self.disconnected.is_set():
                raise BrokenPipeError("stream disconnected")
            try:
                self._wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
                self.disconnected.set()
                raise

    def start(self) -> None:
        if self._thread is None and not self._stop.is_set():
            self._thread = threading.Thread(target=self._run, name="ui-stream-heartbeat", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def _run(self) -> None:
        while not self._stop.wait(max(0.0, self._last + self._interval - time.monotonic())):
            with self._lock:
                if self._stop.is_set() or self.disconnected.is_set():
                    return
                if time.monotonic() - self._last < self._interval:
                    continue
                try:
                    self._wfile.write(b": keepalive\n\n")
                    self._wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
                    self.disconnected.set()
                    return
                self._last = time.monotonic()


MAX_REQUEST_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 256 * 1024
MAX_UI_ASSET_BYTES = 2 * 1024 * 1024
_RUNTIME_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
MAX_EVENTS = 128
MAX_EVENT_BYTES = 16 * 1024
MAX_PATH_BYTES = 4096
MAX_TTS_PROXY_REQUEST_BYTES = 64 * 1024 * 1024
MAX_TTS_PROXY_RESPONSE_BYTES = 512 * 1024 * 1024
MAX_OMNI_ARTIFACT_BYTES = 512 * 1024 * 1024
MAX_VME_PROJECT_RESPONSE_BYTES = MAX_VME_PROJECT_BYTES + 256 * 1024
MAX_INGRESS_HANDLER_THREADS = 64
STREAM_HEARTBEAT_SECONDS = 15.0  # Source308b: well inside the ~100 s idle limit seen between the app and the page.
INGRESS_CONNECTION_TIMEOUT_SECONDS = 30.0
# W19.5 (Shard 5 H3/L1/L3): a direct-TLS handshake runs on its handler thread within this bound; a page's event
# stream gives up on a reader that takes no data for this long; a full handler pool writes at most one row a minute.
TLS_HANDSHAKE_TIMEOUT_SECONDS = 5.0
STREAM_WRITE_TIMEOUT_SECONDS = 5.0
HANDLER_SLOTS_FULL_LOG_SECONDS = 60.0
INGRESS_REQUEST_QUEUE_SIZE = 128
LEGACY_REJECTION_DRAIN_TIMEOUT_SECONDS = 0.1
LEGACY_LOOPBACK_REQUEST_HEADER = "X-Agent-Rocko-Legacy-Request"
_LOGGER = logging.getLogger(__name__)


def _request_target_within_limits(target: str) -> bool:
    path, _, query = target.partition("?")
    if path.startswith((FIRST_PARTY_UI_SERVICE_PREFIX, "/api/v1/")):
        # Versioned services bound path and query separately. Workload previews
        # can carry complete assignments in the query; legacy routes keep their
        # existing combined ceiling. The HTTP request-line cap also still applies.
        return (len(path.encode("utf-8")) <= MAX_PATH_BYTES
                and len(query.encode("utf-8")) <= MAX_APPLICATION_SERVICE_QUERY_BYTES)
    return len(target.encode("utf-8")) <= MAX_PATH_BYTES

_UI_ASSET_SPECS = {
    "/ui/asr-validation.js": ("asr-validation.js", "text/javascript; charset=utf-8"),
    "/ui/asr-choices.js": ("asr-choices.js", "text/javascript; charset=utf-8"),
    "/ui/session-context-status.js": ("session-context-status.js", "text/javascript; charset=utf-8"),
    "/ui/creator-field-copy.js": ("creator-field-copy.js", "text/javascript; charset=utf-8"),
    "/ui/ui-presentation.js": ("ui-presentation.js", "text/javascript; charset=utf-8"),
    "/ui/ui-states.js": ("ui-states.js", "text/javascript; charset=utf-8"),
    "/ui/agent-picker.js": ("agent-picker.js", "text/javascript; charset=utf-8"),
    "/ui/new-agent-dialog.js": ("new-agent-dialog.js", "text/javascript; charset=utf-8"),
    "/ui/on-demand-setup.js": ("on-demand-setup.js", "text/javascript; charset=utf-8"),
    "/ui/media-picker.js": ("media-picker.js", "text/javascript; charset=utf-8"),
    "/ui/page-guides.js": ("page-guides.js", "text/javascript; charset=utf-8"),
    "/ui/role-packs-panel.js": ("role-packs-panel.js", "text/javascript; charset=utf-8"),
    "/ui/ecosystem-packs-panel.js": ("ecosystem-packs-panel.js", "text/javascript; charset=utf-8"),
    "/ui/media-thumbnails.js": ("media-thumbnails.js", "text/javascript; charset=utf-8"),
    "/ui/welcome-workspace.js": ("welcome-workspace.js", "text/javascript; charset=utf-8"),
    "/ui/setup-hardware.js": ("setup-hardware.js", "text/javascript; charset=utf-8"),
    "/ui/rocko-brand.js": ("rocko-brand.js", "text/javascript; charset=utf-8"),
    "/ui/hosted-media-panel.js": ("hosted-media-panel.js", "text/javascript; charset=utf-8"),
    "/ui/agent-profile-panel.js": ("agent-profile-panel.js", "text/javascript; charset=utf-8"),
    "/ui/creator-production-panel.js": ("creator-production-panel.js", "text/javascript; charset=utf-8"),
    "/ui/host-storage-panel.js": ("host-storage-panel.js", "text/javascript; charset=utf-8"),
    "/ui/retention-preview-panel.js": ("retention-preview-panel.js", "text/javascript; charset=utf-8"),
    "/ui/server-access-panel.js": ("server-access-panel.js", "text/javascript; charset=utf-8"),
    "/ui/storage-panel.js": ("storage-panel.js", "text/javascript; charset=utf-8"),
    "/ui/vme-project-import.js": ("vme-project-import.js", "text/javascript; charset=utf-8"),
    "/ui/vme-speech-panel.js": ("vme-speech-panel.js", "text/javascript; charset=utf-8"),
    "/ui/app.css": ("app.css", "text/css; charset=utf-8"),
    "/ui/apps-panel.js": (
        "apps-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/ui/secondary-tab-visibility.js": ("secondary-tab-visibility.js", "text/javascript; charset=utf-8"),
    "/ui/application-client.js": (
        "application-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/api-client.js": ("api-client.js", "text/javascript; charset=utf-8"),
    "/ui/artifact-client.js": (
        "artifact-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/canvas-client.js": ("canvas-client.js", "text/javascript; charset=utf-8"),
    "/ui/canvas-workspace.js": (
        "canvas-workspace.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/chat-canvas.js": (
        "chat-canvas.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/dashboard-layout.js": (
        "dashboard-layout.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/consensus-controls.js": (
        "consensus-controls.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/role-links-panel.js": (
        "role-links-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/capsule-tree.js": (
        "capsule-tree.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/chat-markdown.js": (
        "chat-markdown.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/chat-artifact-actions.js": (
        "chat-artifact-actions.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/comfy-client.js": ("comfy-client.js", "text/javascript; charset=utf-8"),
    "/ui/comfy-preview-panel.js": ("comfy-preview-panel.js", "text/javascript; charset=utf-8"),
    "/ui/comfy-extensions-panel.js": ("comfy-extensions-panel.js", "text/javascript; charset=utf-8"),
    "/ui/comfy-extension-search.js": ("comfy-extension-search.js", "text/javascript; charset=utf-8"),
    "/ui/comfy-extension-preparations.js": ("comfy-extension-preparations.js", "text/javascript; charset=utf-8"),
    "/ui/comfy-extension-publications.js": ("comfy-extension-publications.js", "text/javascript; charset=utf-8"),
    "/ui/comfy-model-search.js": ("comfy-model-search.js", "text/javascript; charset=utf-8"),
    "/ui/comfy-placement.js": ("comfy-placement.js", "text/javascript; charset=utf-8"),
    "/ui/comfy-requirements-panel.js": ("comfy-requirements-panel.js", "text/javascript; charset=utf-8"),
    "/ui/pack-acquisition.js": ("pack-acquisition.js", "text/javascript; charset=utf-8"),
    "/ui/components-client.js": (
        "components-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/native-install-limits.js": ("native-install-limits.js", "text/javascript; charset=utf-8"),
    "/ui/creative-workspaces.js": (
        "creative-workspaces.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/finish-workspace.js": (
        "finish-workspace.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/governance-client.js": (
        "governance-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/governance-workspaces.js": (
        "governance-workspaces.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/media-process-client.js": (
        "media-process-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/media-library-view-model.js": (
        "media-library-view-model.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/media-operation-inputs.js": (
        "media-operation-inputs.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/media-library-controls.js": (
        "media-library-controls.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/curation-unicode.js": (
        "curation-unicode.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/model-workspaces.js": (
        "model-workspaces.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/lm-studio-workspace.js": (
        "lm-studio-workspace.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/setup-options.js": (
        "setup-options.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/setup-chat-bridge.js": (
        "setup-chat-bridge.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/first-connection.js": (
        "first-connection.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/endpoint-key-intake.js": ("endpoint-key-intake.js", "text/javascript; charset=utf-8"),
    "/ui/chat-token-vault.js": ("chat-token-vault.js", "text/javascript; charset=utf-8"),
    "/ui/endpoint-settings.js": (
        "endpoint-settings.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/chat-starters.js": ("chat-starters.js", "text/javascript; charset=utf-8"),
    "/ui/chat-cli-auth-card.js": ("chat-cli-auth-card.js", "text/javascript; charset=utf-8"),
    "/ui/conversation-client.js": (
        "conversation-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/execution-grant-panel.js": ("execution-grant-panel.js", "text/javascript; charset=utf-8"),
    "/ui/workspace-task-permissions.js": (
        "workspace-task-permissions.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/isolated-build-options.js": (
        "isolated-build-options.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/connection-notice.js": (
        "connection-notice.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/debug-report.js": ("debug-report.js", "text/javascript; charset=utf-8"),
    "/ui/saved-chat-activity.js": (
        "saved-chat-activity.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/orchestrator-client.js": (
        "orchestrator-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/orchestrator-workspaces.js": (
        "orchestrator-workspaces.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/orchestration-workflow-panel.js": (
        "orchestration-workflow-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/workflow-directory-panel.js": (
        "workflow-directory-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/workflow-recovery-controls.js": (
        "workflow-recovery-controls.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/model-route-selection-panel.js": (
        "model-route-selection-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/orchestration-run-panel.js": (
        "orchestration-run-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/operations-client.js": (
        "operations-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/omni-client.js": ("omni-client.js", "text/javascript; charset=utf-8"),
    "/ui/operations-view-model.js": (
        "operations-view-model.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/poll-scheduler.js": (
        "poll-scheduler.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/product-state-client.js": (
        "product-state-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/project-workspaces.js": (
        "project-workspaces.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/settings-client.js": (
        "settings-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/settings-workspaces.js": (
        "settings-workspaces.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/runtime-update-client.js": (
        "runtime-update-client.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/runtime-update-panel.js": (
        "runtime-update-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/tts-client.js": ("tts-client.js", "text/javascript; charset=utf-8"),
    "/ui/tts-worker-panel.js": ("tts-worker-panel.js", "text/javascript; charset=utf-8"),
    "/ui/tts-whisper-panel.js": ("tts-whisper-panel.js", "text/javascript; charset=utf-8"),
    "/ui/tts-voice-batch.js": ("tts-voice-batch.js", "text/javascript; charset=utf-8"),
    "/ui/vme-json-studio.js": ("vme-json-studio.js", "text/javascript; charset=utf-8"),
    "/ui/vme-json-snippets.js": ("vme-json-snippets.js", "text/javascript; charset=utf-8"),
    "/ui/vme-client.js": ("vme-client.js", "text/javascript; charset=utf-8"),
    "/ui/connector-accounts.js": (
        "connector-accounts.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/vme-timeline-edits.js": (
        "vme-timeline-edits.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/vme-live-player.js": ("vme-live-player.js", "text/javascript; charset=utf-8"),
    "/ui/vme-live-preview.js": ("vme-live-preview.js", "text/javascript; charset=utf-8"),
    "/ui/canvas-browser-tools.js": ("canvas-browser-tools.js", "text/javascript; charset=utf-8"),
    "/ui/canvas-managed-preview.js": ("canvas-managed-preview.js", "text/javascript; charset=utf-8"),
    "/ui/canvas-renderers.js": ("canvas-renderers.js", "text/javascript; charset=utf-8"),
    "/ui/model-switch-dialog.js": ("model-switch-dialog.js", "text/javascript; charset=utf-8"),
    "/ui/conversation-routing-preflight.js": (
        "conversation-routing-preflight.js", "text/javascript; charset=utf-8",
    ),
    "/ui/vme-layers.js": (
        "vme-layers.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/vme-text-style.js": (
        "vme-text-style.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/vme-media-placement.js": (
        "vme-media-placement.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/vme-beat-tools.js": (
        "vme-beat-tools.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/vme-curve-editor.js": ("vme-curve-editor.js", "text/javascript; charset=utf-8"),
    "/ui/vme-motion-presets.js": (
        "vme-motion-presets.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/vme-effect-clipboard.js": (
        "vme-effect-clipboard.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/vme-edit-modes.js": (
        "vme-edit-modes.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/vme-creator-workspaces.js": (
        "vme-creator-workspaces.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/work-operations-workspaces.js": (
        "work-operations-workspaces.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/execution-history-panel.js": (
        "execution-history-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/capsule-memory-panel.js": (
        "capsule-memory-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/self-build-readiness.js": (
        "self-build-readiness.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/skill-candidate-panel.js": (
        "skill-candidate-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/skill-lifecycle-panel.js": (
        "skill-lifecycle-panel.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/workspace-checkpoints.js": (
        "workspace-checkpoints.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/workspace-registry.js": (
        "workspace-registry.js",
        "text/javascript; charset=utf-8",
    ),
    "/ui/work-view-model.js": (
        "work-view-model.js",
        "text/javascript; charset=utf-8",
    ),
}
_UI_RESPONSE_HEADERS = (
    ("Cache-Control", "no-store"),
    (
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data: blob:; media-src 'self' blob:; "
        "connect-src 'self'; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self'",
    ),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Permissions-Policy", "camera=(self), microphone=(self), geolocation=()"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
)
# M-P1-01: artifact bodies are agent-produced and untrusted. Passive media may
# render inline; everything else (HTML, SVG, XML, scripts, unknown types) is
# sandboxed and forced to download so it never runs as the same-origin UI.
_ARTIFACT_SANDBOX_CSP = (
    "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'"
)
# PDF previews load in a same-origin Canvas iframe. A CSP sandbox breaks the
# Chromium PDF viewer, so PDF gets a no-content policy that may only be framed
# by the UI itself; HTML/SVG are never allowed in a frame.
_ARTIFACT_PDF_CSP = "default-src 'none'; object-src 'self'; frame-ancestors 'self'"
_PASSIVE_ARTIFACT_MEDIA_TYPES = frozenset({"text/plain", "application/json"})
_PASSIVE_ARTIFACT_MEDIA_FAMILIES = ("image/", "audio/", "video/")
_ARTIFACT_FILENAME_UNSAFE = re.compile(r'[\x00-\x1f\x7f"\\/;:*?<>|%]+')


def _artifact_media_class(media_type: str) -> str:
    """Return ``pdf``, ``passive`` or ``active`` for an artifact media type."""

    normalized = str(media_type or "").split(";", 1)[0].strip().casefold()
    if normalized == "application/pdf":
        return "pdf"
    if normalized in _PASSIVE_ARTIFACT_MEDIA_TYPES:
        return "passive"
    if normalized.startswith(_PASSIVE_ARTIFACT_MEDIA_FAMILIES):
        subtype = normalized.split("/", 1)[1]
        if not subtype.endswith("+xml") and subtype not in {"xml", ""}:
            return "passive"
    return "active"


def _artifact_download_name(manifest: Any) -> str:
    metadata = getattr(manifest, "metadata", None) or {}
    raw = ""
    for key in ("filename", "file_name", "display_name", "name"):
        value = metadata.get(key) if isinstance(metadata, Mapping) else None
        if isinstance(value, str) and value.strip():
            raw = value
            break
    name = raw.replace("\\", "/").rsplit("/", 1)[-1]
    name = _ARTIFACT_FILENAME_UNSAFE.sub("_", name).strip(" ._")[:120]
    if not name:
        name = f"artifact-{str(getattr(manifest, 'sha256', ''))[:16] or 'content'}"
    return name


def _artifact_content_disposition(disposition: str, manifest: Any) -> str:
    name = _artifact_download_name(manifest)
    ascii_name = (
        name.encode("ascii", "replace").decode("ascii").replace("?", "_")
    )
    return (
        f'{disposition}; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(name, safe='')}"
    )


def _artifact_security_headers(manifest: Any) -> tuple[tuple[str, str], ...]:
    """Isolation headers for one artifact body response."""

    media_class = _artifact_media_class(manifest.media_type)
    headers: list[tuple[str, str]] = [
        ("Cross-Origin-Resource-Policy", "same-origin"),
    ]
    if media_class == "pdf":
        headers.extend(
            (
                ("Content-Security-Policy", _ARTIFACT_PDF_CSP),
                ("X-Frame-Options", "SAMEORIGIN"),
                (
                    "Content-Disposition",
                    _artifact_content_disposition("inline", manifest),
                ),
            )
        )
    else:
        headers.extend(
            (
                ("Content-Security-Policy", _ARTIFACT_SANDBOX_CSP),
                ("X-Frame-Options", "DENY"),
            )
        )
        if media_class == "active":
            headers.append(
                (
                    "Content-Disposition",
                    _artifact_content_disposition("attachment", manifest),
                )
            )
    return tuple(headers)


class _BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """Bound listener threads and idle sockets, including direct-TLS handshakes."""

    daemon_threads = True
    request_queue_size = INGRESS_REQUEST_QUEUE_SIZE

    def __init__(
        self,
        server_address: tuple[str, int],
        request_handler_class: type[BaseHTTPRequestHandler],
        *,
        max_handler_threads: int = MAX_INGRESS_HANDLER_THREADS,
        connection_timeout_seconds: float = INGRESS_CONNECTION_TIMEOUT_SECONDS,
        tls_context: ssl.SSLContext | None = None,
        close_callbacks: tuple[Callable[[], None], ...] = (),
    ) -> None:
        if (
            isinstance(max_handler_threads, bool)
            or not isinstance(max_handler_threads, int)
            or not 1 <= max_handler_threads <= 4096
        ):
            raise ValueError("max_handler_threads must be within [1, 4096]")
        if (
            isinstance(connection_timeout_seconds, bool)
            or not isinstance(connection_timeout_seconds, (int, float))
            or not 0.1 <= float(connection_timeout_seconds) <= 300.0
        ):
            raise ValueError("connection_timeout_seconds must be within [0.1, 300]")
        if tls_context is not None and not isinstance(tls_context, ssl.SSLContext):
            raise TypeError("tls_context must be SSLContext or null")
        if not isinstance(close_callbacks, tuple) or any(
            not callable(callback) for callback in close_callbacks
        ):
            raise TypeError("close_callbacks must be a tuple of callables")
        self._handler_slots = threading.BoundedSemaphore(max_handler_threads)
        self._max_handler_threads = max_handler_threads
        # Only the accept thread calls process_request, so these two need no lock.
        self._slots_full_dropped = 0
        self._slots_full_logged_at: float | None = None
        # Reserve two of the existing bounded handlers for short control/header work.
        # Ordinary admission happens after parsing, before any route or body effects.
        self._ordinary_slots = threading.BoundedSemaphore(max(1, max_handler_threads - 2))
        self._connection_timeout_seconds = float(connection_timeout_seconds)
        self._tls_context = tls_context
        self._close_callbacks = close_callbacks
        self._close_callbacks_lock = threading.Lock()
        self._active_requests: set[Any] = set()
        self._active_requests_lock = threading.Lock()
        super().__init__(server_address, request_handler_class)

    def get_request(self) -> tuple[Any, Any]:
        request, client_address = super().get_request()
        request.settimeout(self._connection_timeout_seconds)
        if self._tls_context is None:
            return request, client_address
        # W19.5 (Shard 5 H3): no handshake here. It runs on the request's own handler thread (_finish_tls_handshake),
        # so a peer that connects and sends nothing holds only its own slot, never this single accept thread.
        try:
            secured = self._tls_context.wrap_socket(
                request, server_side=True, do_handshake_on_connect=False
            )
        except Exception:
            request.close()
            raise
        return secured, client_address

    def _finish_tls_handshake(self, request: Any) -> bool:
        """Completes a direct-TLS handshake within TLS_HANDSHAKE_TIMEOUT_SECONDS, then restores the connection timeout.
        A failed or late handshake closes the socket quietly (as a failed handshake on the accept thread did)."""
        try:
            request.settimeout(min(self._connection_timeout_seconds, TLS_HANDSHAKE_TIMEOUT_SECONDS))
            request.do_handshake()
            request.settimeout(self._connection_timeout_seconds)
        except (OSError, ValueError):
            self.shutdown_request(request)
            return False
        return True

    def _note_handler_slots_full(self) -> None:
        """W19.5 (Shard 5 L3): a connection closed because every handler slot is busy is counted, and at most one row
        a minute says how many were closed since the last row."""
        self._slots_full_dropped += 1
        now = time.monotonic()
        if (self._slots_full_logged_at is not None
                and now - self._slots_full_logged_at < HANDLER_SLOTS_FULL_LOG_SECONDS):
            return
        dropped, self._slots_full_dropped, self._slots_full_logged_at = self._slots_full_dropped, 0, now
        _LOGGER.warning(
            "All %d request handler slots are busy: closed %d new connection(s) without a response",
            self._max_handler_threads, dropped,
        )

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._handler_slots.acquire(blocking=False):
            self._note_handler_slots_full()
            self.shutdown_request(request)
            return
        with self._active_requests_lock:
            self._active_requests.add(request)
        try:
            super().process_request(request, client_address)
        except Exception:
            with self._active_requests_lock:
                self._active_requests.discard(request)
            self._handler_slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            if self._tls_context is not None and not self._finish_tls_handshake(request):
                return
            super().process_request_thread(request, client_address)
        finally:
            with self._active_requests_lock:
                self._active_requests.discard(request)
            self._handler_slots.release()

    def _run_close_callbacks(self) -> None:
        with self._close_callbacks_lock:
            callbacks, self._close_callbacks = self._close_callbacks, ()
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass

    def shutdown(self) -> None:
        self._run_close_callbacks()
        super().shutdown()

    def server_close(self) -> None:
        self._run_close_callbacks()
        super().server_close()
        with self._active_requests_lock:
            active = tuple(self._active_requests)
        for request in active:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            request.close()


class _TtsRuntime(Protocol):
    endpoint: str

    def status(self) -> Any: ...

    def proxy_headers(self) -> Mapping[str, str]: ...


class _OmniRuntime(Protocol):
    def minimax_status(self) -> Mapping[str, object]: ...

    def minimax_load(
        self, payload: Mapping[str, object]
    ) -> Mapping[str, object]: ...

    def minimax_generate(
        self, payload: Mapping[str, object]
    ) -> Mapping[str, object]: ...

    def minimax_unload(self) -> Mapping[str, object]: ...

    def minimax_output_path(self, job_id: str, filename: str) -> Path: ...


class _VmeRuntime(Protocol):
    def schema(self) -> Mapping[str, object]: ...

    def list_projects(self) -> Mapping[str, object]: ...

    def load_current(self) -> Mapping[str, object]: ...

    def save_current(
        self,
        project: Mapping[str, object],
        *,
        expected_change_token: str | None,
    ) -> Mapping[str, object]: ...


class _HarnessRuntime(Protocol):
    def chat(self, session: SessionIdentity, **kwargs: Any) -> Any: ...

    def analyze_repository(
        self, session: SessionIdentity, **kwargs: Any
    ) -> Any: ...

    def steer_operation(
        self, session: SessionIdentity, **kwargs: Any
    ) -> Mapping[str, Any]: ...

    def pause_operation(
        self, session: SessionIdentity, **kwargs: Any
    ) -> Mapping[str, Any]: ...

    def cancel_operation(
        self, session: SessionIdentity, **kwargs: Any
    ) -> Mapping[str, Any]: ...

    def load_named(self, name: str) -> Mapping[str, object]: ...

    def save_named(
        self,
        project: Mapping[str, object],
        *,
        name: str,
        expected_revision: int | None,
    ) -> Mapping[str, object]: ...

    def delete_named(
        self,
        *,
        name: str,
        expected_revision: int,
        confirmed: bool,
    ) -> Mapping[str, object]: ...


_TTS_PROXY_PREFIXES = (
    "/api/tts/",
    "/api/schema/tts",
    "/api/voices",
    "/api/audio",
    "/api/transcribe",
    "/api/whisper",
    "/api/jobs",
    "/api/projects",
    "/api/workers",
    "/api/models",
    "/api/devices",
    "/api/disk",
    "/api/config",
    "/api/logs",
)
_LEGACY_JSON_MUTATION_ROUTES = frozenset(
    {
        "/api/harness/chat",
        "/api/harness/operations/repository-analysis",
        "/api/harness/operations/steer",
        "/api/harness/operations/pause",
        "/api/harness/operations/cancel",
        "/api/project/current",
        "/api/project/save",
        "/api/project/load",
        "/api/project/delete",
        "/api/minimax_music3/load",
        "/api/minimax_music3/generate",
        "/api/minimax_music3/unload",
        "/api/update",
    }
)


def _is_safe_proxy_path(raw_target: str) -> bool:
    if not isinstance(raw_target, str) or not raw_target:
        return False
    raw_path = urlsplit(raw_target).path
    if not raw_path.startswith("/"):
        return False
    lower = raw_path.lower()
    if (
        "\\" in raw_path
        or "\x00" in raw_path
        or "//" in raw_path
        or "%2e" in lower
        or "%2f" in lower
        or "%5c" in lower
    ):
        return False
    segments = raw_path.split("/")
    if any(seg in {".", ".."} for seg in segments):
        return False
    return True


def _is_tts_proxy_route(path: str) -> bool:
    if not _is_safe_proxy_path(path):
        return False
    return any(
        path.startswith(prefix)
        if prefix.endswith("/")
        else path == prefix or path.startswith(prefix + "/")
        for prefix in _TTS_PROXY_PREFIXES
    )


def _connection_snapshot(source: Any) -> ConnectionSnapshot:
    if isinstance(source, RepositoryVerticalSliceOperation):
        return source.state.connection
    if isinstance(source, RepositoryVerticalSlice):
        return source.connection
    return ConnectionSnapshot.from_dict(source)


def _items(state: Mapping[str, Any], plural: str, singular: str) -> list[Any]:
    if plural in state:
        value = state[plural]
        if not isinstance(value, list):
            raise ValueError(f"{plural} must be an array")
        return value
    value = state.get(singular)
    return [] if value is None else [value]


def project_connection(connection: Any) -> dict[str, Any]:
    """Render one validated production connection snapshot without mutation."""

    snapshot = _connection_snapshot(connection)
    state = snapshot.as_dict()["state"]
    operation = state.get("operation_status", state.get("operation"))
    return {
        "generation": snapshot.cursor.generation,
        "sequence": snapshot.cursor.sequence,
        "operation": operation,
        "reload_continuity": state.get(
            "can_continue_after_reload", state.get("reload_continuity")
        ),
        "workers": _items(state, "workers", "worker"),
        "mailboxes": _items(state, "mailboxes", "mailbox"),
        "artifacts": list(state.get("artifacts", [])),
        "events": [],
        "summary": state.get("summary", ""),
    }


class ProjectionEventRejected(ValueError):
    """A valid connection event that the ordered projection did not accept."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


class _ArtifactRangeTooLarge(ValueError):
    """A valid native range that exceeds the transport response ceiling."""


class _ProjectionStore:
    def __init__(self, source: Any):
        self.snapshot = _connection_snapshot(source)
        self.events: list[dict[str, Any]] = []
        self.lock = threading.RLock()

    def view(self) -> dict[str, Any]:
        with self.lock:
            view = project_connection(self.snapshot)
            view["events"] = list(self.events)
            return view

    def update(self, payload: Any) -> dict[str, Any]:
        raw_event = (
            payload.get("event")
            if isinstance(payload, Mapping) and "event" in payload
            else payload
        )
        encoded = json.dumps(
            raw_event, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        if len(encoded) > MAX_EVENT_BYTES:
            raise ValueError("event too large")
        event = ConnectionEvent.from_dict(raw_event)
        with self.lock:
            outcome = apply_connection_event(self.snapshot, event)
            if outcome.status != CONNECTION_APPLIED or outcome.snapshot is None:
                raise ProjectionEventRejected(outcome.status, outcome.reason)
            self.snapshot = outcome.snapshot
            self.events.append(event.as_dict())
            self._trim_events()
            return self.view()

    def _trim_events(self) -> None:
        if len(self.events) > MAX_EVENTS:
            del self.events[: len(self.events) - MAX_EVENTS]
        while self.events and len(
            json.dumps(self.events, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        ) > MAX_RESPONSE_BYTES // 2:
            del self.events[0]


def _load_ui_bundle() -> tuple[bytes, dict[str, tuple[bytes, str]]]:
    """Load the bounded, packaged UI once before opening the listener."""

    ui_root = resources.files("agent_rocko").joinpath("ui")
    try:
        page = ui_root.joinpath("index.html").read_bytes()
        assets = {
            route: (ui_root.joinpath(filename).read_bytes(), content_type)
            for route, (filename, content_type) in _UI_ASSET_SPECS.items()
        }
    except (FileNotFoundError, OSError, UnicodeError) as exc:
        raise RuntimeError("Agent Rocko UI assets are unavailable") from exc
    for body, _content_type in ((page, "text/html"), *assets.values()):
        if len(body) > MAX_UI_ASSET_BYTES:
            raise RuntimeError("Agent Rocko UI asset exceeds the response bound")
    return page, assets


UI_REVISION_HEADER = "X-Agent-Rocko-UI-Revision"


def ui_bundle_revision(
    page: bytes, assets: Mapping[str, tuple[bytes, str]], *source_revisions: str | None,
) -> str:
    """One SHA-256 identity for the UI this server start serves.

    The page embeds this identity so it can detect a newer server even on its
    first request.
    Every part is length-prefixed so different bundles cannot share an encoding.
    """
    digest = hashlib.sha256(b"agent-rocko-ui-bundle/v1\0")

    def part(value: bytes) -> None:
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)

    part(page)
    for route, (body, content_type) in sorted(assets.items()):
        part(route.encode("utf-8"))
        part(content_type.encode("utf-8"))
        part(body)
    for revision in source_revisions:
        part(b"" if revision is None else revision.encode("utf-8"))
    return digest.hexdigest()


def make_server(
    source: Any,
    host: str = DEFAULT_AGENT_ROCKO_HOST,
    port: int = DEFAULT_AGENT_ROCKO_PORT,
    *,
    ui_owner_principal_id: str | None = None,
    allow_projection_updates: bool = False,
    shutdown_callback: Callable[[], None] | None = None,
    tts_runtime: _TtsRuntime | None = None,
    omni_runtime: _OmniRuntime | None = None,
    vme_runtime: _VmeRuntime | None = None,
    harness_runtime: _HarnessRuntime | None = None,
    harness_repository_root: str | Path | None = None,
    build_id: str | None = None,
    instance_id: str | None = None,
    application_services: ApplicationServiceRegistry | None = None,
    artifact_store: ProductArtifactStore | None = None,
    remote_ingress_authority: RemoteIngressAuthority | None = None,
    remote_ingress_policy: RemoteIngressBindPolicy | None = None,
    ui_session_audit_sink: Callable[[Mapping[str, Any]], None] | None = None,
    tls_context: ssl.SSLContext | None = None,
    connector_oauth_callback: Callable[[str, str, str], bool] | None = None,
    rocko_apps_host: Any | None = None,
) -> ThreadingHTTPServer:
    """Create the one AR ingress; the caller owns its lifecycle."""


    if remote_ingress_authority is not None and application_services is None:
        raise ValueError("remote ingress authority requires application services")
    if artifact_store is not None and not isinstance(artifact_store, ProductArtifactStore):
        raise TypeError("artifact_store must be a ProductArtifactStore or null")
    if artifact_store is not None and application_services is None:
        raise ValueError("native artifact delivery requires authenticated application services")
    if host != DEFAULT_AGENT_ROCKO_HOST and remote_ingress_authority is None:
        raise ValueError("non-loopback ingress requires authentication and direct TLS")
    # Read once per server, never per request or from the host checkout.
    diagnostic_source_revision = None
    startup_source_notice = None
    active_source = Path(os.environ.get("AR_STATE_ROOT", "/var/lib/agent-rocko")) / "application-updates/active.json"
    try:
        if not active_source.is_symlink() and active_source.stat().st_size <= 64 * 1024:
            active_source_info = json.loads(active_source.read_bytes())
            revision = active_source_info.get("source_revision")
            if (isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{64}", revision)
                    and active_source_info.get("base_build_id") == build_id):
                diagnostic_source_revision = revision
                additions = active_source_info.get("catalog_additions", [])
                if isinstance(additions, list) and 0 < len(additions) <= 128 and all(
                        isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", v) for v in additions):
                    startup_source_notice = f"Added {len(additions)} optional engine choices. No engines or models were installed."
    except (OSError, ValueError, TypeError, AttributeError):
        pass  # Unknown is honest; diagnostics must not prevent startup.
    if startup_source_notice is None:
        try:
            from .bounded_json import read_bounded_json
            from .catalog_overlay import validate_overlay_receipt
            overlay = validate_overlay_receipt(read_bounded_json(
                active_source.parent.parent / "components/catalog-overlay.json", max_bytes=65536))
            if overlay["added_component_ids"]:
                startup_source_notice = f"Added {len(overlay['added_component_ids'])} optional engine choices. No engines or models were installed."
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    try:
        source_control = os.environ.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT")
        if source_control:
            from .bounded_json import read_bounded_json
            retained = read_bounded_json(Path(source_control) / "retained-differences.json", max_bytes=65536)
            message = _retained_source_notice(retained)
            if message and retained.get("startup_refusal"):
                startup_source_notice = message
            elif message:
                startup_source_notice = ((startup_source_notice + " ") if startup_source_notice else "") + message
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    ingress_policy = remote_ingress_policy or RemoteIngressBindPolicy()
    ingress_policy.validate_server(host, tls_context)
    legacy_projection_enabled = ingress_policy.mode == "loopback_http"
    resolved_application_services = application_services
    if resolved_application_services is None and legacy_projection_enabled:
        resolved_application_services = build_core_product_application_services(
            lambda: {"status": "ready", "service_id": AGENT_ROCKO_SERVICE_ID},
            shutdown_provider=shutdown_callback,
        )
    remote_adapter = (
        None
        if resolved_application_services is None or remote_ingress_authority is None
        else ApplicationServiceHttpAdapter(
            resolved_application_services,
            remote_ingress_authority,
            ingress_policy,
        )
    )
    openai_compatibility_adapter = (
        None
        if resolved_application_services is None or remote_ingress_authority is None
        else OpenAICompatibleHttpAdapter(
            resolved_application_services,
            remote_ingress_authority,
            ingress_policy,
        )
    )
    ui_session_authority = (
        FirstPartyUiSessionAuthority(
            FIRST_PARTY_UI_INITIAL_SCOPES,
            audit_sink=ui_session_audit_sink,
            owner_principal_id=ui_owner_principal_id,
        )
        if legacy_projection_enabled and resolved_application_services is not None
        else None
    )
    ui_adapter: FirstPartyUiHttpAdapter | None = None
    if (build_id is None) != (instance_id is None):
        raise ValueError("runtime build and instance identities must be provided together")
    if build_id is not None and (
        _RUNTIME_ID.fullmatch(build_id) is None
        or _RUNTIME_ID.fullmatch(instance_id or "") is None
    ):
        raise ValueError("runtime build or instance identity is invalid")

    from .installed_runtime import running_source_revision
    runtime_source_revision = running_source_revision(build_id)
    copy_distro = os.environ.get("AGENT_ROCKO_COPY_DISTRO")
    if copy_distro is not None and re.fullmatch(r"linbox-Agent_Rocko(?:_[A-Za-z0-9][A-Za-z0-9_-]{0,47})?", copy_distro) is None:
        raise ValueError("Invalid portable copy identity")
    store = _ProjectionStore(source)
    product_manifest = load_product_manifest()
    page, ui_assets = _load_ui_bundle()
    # Read once per server start, never per request.
    ui_revision = ui_bundle_revision(page, ui_assets, diagnostic_source_revision, runtime_source_revision)
    page = page.replace(
        b"<head>",
        f'<head>\n    <meta name="agent-rocko-ui-revision" content="{ui_revision}">'.encode("ascii"),
        1,
    )
    if harness_runtime is not None and harness_repository_root is None:
        raise ValueError("harness_repository_root is required with harness_runtime")
    resolved_harness_root = (
        None
        if harness_repository_root is None
        else Path(harness_repository_root).resolve(strict=True)
    )
    if resolved_harness_root is not None and not resolved_harness_root.is_dir():
        raise ValueError("harness_repository_root must be a directory")
    tts_endpoint = urlsplit(tts_runtime.endpoint) if tts_runtime is not None else None
    if tts_endpoint is not None and (
        tts_endpoint.scheme != "http"
        or tts_endpoint.hostname != "127.0.0.1"
        or tts_endpoint.port is None
        or tts_endpoint.path not in ("", "/")
    ):
        raise ValueError("TTS runtime endpoint must be a loopback HTTP origin")

    shutdown_schedule_lock = threading.Lock()
    shutdown_scheduled = False

    def schedule_server_shutdown(thread_name: str) -> None:
        nonlocal shutdown_scheduled
        with shutdown_schedule_lock:
            if shutdown_scheduled:
                return
            shutdown_scheduled = True
        if ui_session_authority is not None:
            ui_session_authority.revoke_all(reason="product_shutdown")
        threading.Thread(
            target=server.shutdown,
            name=thread_name,
            daemon=True,
        ).start()

    class Handler(BaseHTTPRequestHandler):
        server_version = "AgentRockoIngress/1"
        protocol_version = "HTTP/1.1"

        def log_message(self, *_: Any) -> None:
            return

        def send_response(self, code: int, message: str | None = None) -> None:
            super().send_response(code, message)
            self._send_revision_headers()

        def _send_revision_headers(self) -> None:
            self.send_header(UI_REVISION_HEADER, ui_revision)
            if diagnostic_source_revision is not None:
                self.send_header("X-Agent-Rocko-Source-Revision", diagnostic_source_revision)
            if startup_source_notice is not None:
                self.send_header("X-Agent-Rocko-Startup-Notice", startup_source_notice)

        def handle_one_request(self) -> None:
            """Close quietly when a client leaves during the final HTTP flush."""

            self._ordinary_admitted = False
            try:
                super().handle_one_request()
            except (
                BrokenPipeError,
                ConnectionAbortedError,
                ConnectionResetError,
                ssl.SSLEOFError,
            ):
                self.close_connection = True
            finally:
                if self._ordinary_admitted:
                    self.server._ordinary_slots.release()
                    self._ordinary_admitted = False

        def parse_request(self) -> bool:
            if not super().parse_request():
                return False
            if urlsplit(self.path).path == FIRST_PARTY_UI_CANCEL_PATH and self.path != FIRST_PARTY_UI_CANCEL_PATH:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "cancel requires its canonical request target"})
                return False
            control = self.command == "POST" and self.path == FIRST_PARTY_UI_CANCEL_PATH
            if not control:
                if not self.server._ordinary_slots.acquire(blocking=False):
                    self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "ordinary request capacity reached"})
                    return False
                self._ordinary_admitted = True
            return True

        def _send(
            self,
            status: int,
            body: bytes,
            content_type: str = "application/json",
            *,
            write_body: bool = True,
            max_body_bytes: int = MAX_RESPONSE_BYTES,
            extra_headers: tuple[tuple[str, str], ...] = (),
        ) -> None:
            if len(body) > max_body_bytes:
                status = HTTPStatus.INTERNAL_SERVER_ERROR
                body = b'{"error":"response too large"}'
            reserved_headers = {"connection", "content-length", "content-type"}
            if any(
                name.casefold() in reserved_headers
                or "\r" in name
                or "\n" in name
                or "\r" in value
                or "\n" in value
                for name, value in extra_headers
            ):
                raise ValueError("invalid additional response header")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            for name, value in extra_headers:
                self.send_header(name, value)
            self.end_headers()
            if write_body:
                self.wfile.write(body)
            self.close_connection = True

        def _json(
            self,
            status: int,
            value: Any,
            *,
            write_body: bool = True,
            max_body_bytes: int = MAX_RESPONSE_BYTES,
            extra_headers: tuple[tuple[str, str], ...] = (),
        ) -> None:
            try:
                body = json.dumps(
                    value, separators=(",", ":"), ensure_ascii=True
                ).encode()
            except (TypeError, ValueError):
                status = HTTPStatus.INTERNAL_SERVER_ERROR
                body = b'{"error":"invalid projection"}'
            existing = {name.lower() for name, _ in extra_headers}
            sec_headers = list(extra_headers)
            if "content-security-policy" not in existing:
                sec_headers.append(("Content-Security-Policy", "default-src 'none'; sandbox"))
            if "cross-origin-opener-policy" not in existing:
                sec_headers.append(("Cross-Origin-Opener-Policy", "same-origin"))
            self._send(
                status,
                body,
                write_body=write_body,
                max_body_bytes=max_body_bytes,
                extra_headers=tuple(sec_headers),
            )

        def _tts_status(self) -> dict[str, Any]:
            if tts_runtime is None:
                return {"status": "disabled", "ready": False}
            try:
                status = tts_runtime.status()
                return {
                    "status": "ready" if status.ready else "unavailable",
                    "ready": bool(status.ready),
                    "running": bool(status.running),
                }
            except (OSError, RuntimeError, ValueError):
                return {"status": "unavailable", "ready": False, "running": False}

        def _omni_status(self) -> dict[str, Any]:
            if omni_runtime is None:
                return {"status": "disabled", "running": False}
            try:
                return dict(omni_runtime.minimax_status())
            except (OSError, RuntimeError, ValueError):
                return {"status": "unavailable", "running": False}

        def _request_object(self) -> Mapping[str, object]:
            try:
                size = int(self.headers.get("Content-Length", "-1"))
            except ValueError as exc:
                raise ValueError("invalid Content-Length") from exc
            if size < 0 or size > MAX_REQUEST_BYTES:
                raise ValueError("request exceeds the API limit")
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError("incomplete request")
            payload = loads_bounded_json(raw, max_bytes=MAX_REQUEST_BYTES)
            if not isinstance(payload, Mapping):
                raise ValueError("request must be an object")
            return payload

        def _allow_legacy_request(
            self,
            *,
            mutation: bool,
            require_json: bool = False,
            guardian_identity_probe: bool = False,
        ) -> bool:
            """Fail closed against browser cross-site use of compatibility routes."""

            request_id = self.headers.get("X-Agent-Rocko-Request-Id")
            try:
                security_headers = {
                    name: self.headers.get_all(name, failobj=[])
                    for name in (
                        "authorization",
                        "content-length",
                        "content-type",
                        "cookie",
                        "host",
                        "origin",
                        "sec-fetch-site",
                        "transfer-encoding",
                        "x-agent-rocko-request-id",
                    )
                }
                validate_unique_first_party_ui_headers(security_headers)
                marker_values = self.headers.get_all(
                    LEGACY_LOOPBACK_REQUEST_HEADER, failobj=[]
                )
                if len(marker_values) > 1:
                    raise FirstPartyUiError(
                        "legacy.duplicate_security_header",
                        "A compatibility security header was repeated",
                        status=400,
                    )
                if self.headers.get("Transfer-Encoding") is not None:
                    raise FirstPartyUiError(
                        "legacy.transfer_encoding_unsupported",
                        "Chunked compatibility requests are not supported",
                        status=400,
                    )
                try:
                    peer_is_loopback = ipaddress.ip_address(
                        str(self.client_address[0]).split("%", 1)[0]
                    ).is_loopback
                except ValueError:
                    peer_is_loopback = False
                if not peer_is_loopback or ui_adapter is None:
                    raise FirstPartyUiError(
                        "legacy.loopback_required",
                        "Compatibility routes are local-only",
                        status=403,
                    )
                request_host = self.headers.get("Host", "").casefold()
                expected_hosts = ui_adapter.allowed_hosts
                guardian_host = "127.0.0.1"
                if request_host not in expected_hosts and not (
                    guardian_identity_probe
                    and build_id is not None
                    and request_host == guardian_host
                ):
                    raise FirstPartyUiError(
                        "legacy.host_invalid",
                        "The compatibility request host is invalid",
                        status=403,
                    )
                fetch_site = self.headers.get("Sec-Fetch-Site")
                if fetch_site is not None and fetch_site.casefold() not in {
                    "same-origin",
                    "none",
                }:
                    raise FirstPartyUiError(
                        "legacy.fetch_site_invalid",
                        "Cross-site compatibility requests are forbidden",
                        status=403,
                    )
                origin = self.headers.get("Origin")
                if origin is not None and origin not in ui_adapter.allowed_origins:
                    raise FirstPartyUiError(
                        "legacy.origin_invalid",
                        "Cross-origin compatibility requests are forbidden",
                        status=403,
                    )
                if mutation and marker_values != ["1"]:
                    raise FirstPartyUiError(
                        "legacy.marker_required",
                        "The loopback compatibility marker is required",
                        status=403,
                    )
                if require_json:
                    content_type = self.headers.get("Content-Type", "")
                    media_type = content_type.split(";", 1)[0].strip().casefold()
                    if media_type != "application/json":
                        raise FirstPartyUiError(
                            "legacy.json_required",
                            "This compatibility route requires application/json",
                            status=415,
                        )
            except FirstPartyUiError as exc:
                if ui_session_authority is not None:
                    ui_session_authority.audit_rejection(
                        exc,
                        request_id=request_id,
                        operation="legacy.compatibility",
                    )
                self._json(exc.status, {"error": exc.code})
                self._drain_rejected_legacy_body()
                return False
            return True

        def _drain_rejected_legacy_body(self) -> None:
            """Briefly drain one bounded declared body so Windows can send the error."""

            lengths = self.headers.get_all("Content-Length", failobj=[])
            if len(lengths) != 1:
                return
            try:
                remaining = int(lengths[0], 10)
            except (TypeError, ValueError):
                return
            if remaining <= 0 or remaining > MAX_REQUEST_BYTES:
                return
            previous_timeout = self.connection.gettimeout()
            try:
                self.wfile.flush()
                self.connection.settimeout(LEGACY_REJECTION_DRAIN_TIMEOUT_SECONDS)
                while remaining:
                    chunk = self.rfile.read1(min(remaining, 16 * 1024))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except (OSError, ValueError):
                return
            finally:
                try:
                    self.connection.settimeout(previous_timeout)
                except OSError:
                    pass

        def _send_application_response(
            self, response: ApplicationServiceHttpResponse, *,
            extra_headers: tuple[tuple[str, str], ...] = (),
        ) -> None:
            completion_pending = response.transport_completion_pending
            response_attempted = False
            try:
                response_attempted = True
                self.send_response(response.status)
                for name, value in response.headers.items():
                    self.send_header(name, value)
                for name, value in extra_headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(response.body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(response.body)
                self.wfile.flush()
            except (
                BrokenPipeError,
                ConnectionAbortedError,
                ConnectionResetError,
                ssl.SSLEOFError,
            ):
                if not completion_pending:
                    raise
                response.complete_transport(
                    status=499,
                    outcome="disconnected",
                )
            except OSError:
                if not completion_pending:
                    raise
                response.complete_transport(
                    status=response.status if response_attempted else 500,
                    outcome="failed",
                )
            except BaseException:
                if completion_pending:
                    response.complete_transport(
                        status=response.status if response_attempted else 500,
                        outcome="failed",
                    )
                raise
            else:
                response.complete_transport()
            finally:
                self.close_connection = True

        def _remote_header_values(self) -> dict[str, list[str]]:
            values: dict[str, list[str]] = {}
            for name in self.headers.keys():
                normalized = name.strip().lower()
                if normalized not in values:
                    values[normalized] = self.headers.get_all(
                        name, failobj=[]
                    )
            return values

        def _first_party_request(
            self,
            method: str,
            parsed_path: Any,
            *,
            body_limit: int,
        ) -> ApplicationServiceHttpRequest:
            security_headers = {
                name: self.headers.get_all(name, failobj=[])
                for name in (
                    "accept",
                    "authorization",
                    "content-length",
                    "content-type",
                    "cookie",
                    "host",
                    "if-none-match",
                    "origin",
                    "range",
                    "sec-fetch-dest",
                    "sec-fetch-mode",
                    "sec-fetch-site",
                    "transfer-encoding",
                    "x-agent-rocko-csrf",
                    "x-agent-rocko-request-id",
                    "x-agent-rocko-timeout-ms",
                    "x-agent-rocko-ui-request",
                )
            }
            validate_unique_first_party_ui_headers(security_headers)
            if self.headers.get("Transfer-Encoding") is not None:
                raise FirstPartyUiError(
                    "ui.transfer_encoding_unsupported",
                    "Chunked UI request transfer is not supported",
                    status=400,
                )
            raw_length = self.headers.get("Content-Length")
            try:
                size = 0 if raw_length is None else int(raw_length, 10)
            except ValueError as exc:
                raise FirstPartyUiError(
                    "ui.content_length_invalid",
                    "UI request Content-Length is invalid",
                    status=400,
                ) from exc
            if size < 0 or size > body_limit:
                raise FirstPartyUiError(
                    "ui.request_too_large",
                    "Request exceeds the UI capability limit",
                    status=413,
                )
            body = self.rfile.read(size) if size else b""
            if len(body) != size:
                raise FirstPartyUiError(
                    "ui.incomplete_request",
                    "UI request body is incomplete",
                    status=400,
                )
            return ApplicationServiceHttpRequest(
                method,
                parsed_path.path,
                parsed_path.query,
                dict(self.headers.items()),
                body,
                str(self.client_address[0]),
            )

        def _ui_session(self, method: str, parsed_path: Any) -> None:
            if ui_adapter is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "first-party UI sessions are not enabled"},
                )
            try:
                request = self._first_party_request(
                    method, parsed_path,
                    body_limit=MAX_FIRST_PARTY_UI_CANCEL_BYTES if parsed_path.path == FIRST_PARTY_UI_CANCEL_PATH else 0,
                )
                response = (
                    ui_adapter.cancel_request(request) if parsed_path.path == FIRST_PARTY_UI_CANCEL_PATH
                    else ui_adapter.open_session(request) if method == "GET"
                    else ui_adapter.close_session(request)
                )
            except FirstPartyUiError as exc:
                if ui_session_authority is not None:
                    ui_session_authority.audit_rejection(
                        exc,
                        request_id=self.headers.get("X-Agent-Rocko-Request-Id"),
                        operation="session.transport",
                    )
                response = ApplicationServiceHttpResponse(
                    exc.status,
                    {
                        "Cache-Control": "no-store",
                        "Content-Type": "application/json; charset=utf-8",
                    },
                    json.dumps(
                        {
                            "schema_version": 1,
                            "ok": False,
                            "status": exc.status,
                            "error": {"code": exc.code, "message": exc.message},
                        },
                        separators=(",", ":"),
                        ensure_ascii=True,
                    ).encode("utf-8"),
                )
            except (TypeError, ValueError):
                exc = FirstPartyUiError(
                    "ui.invalid_request", "UI session request is malformed", status=400
                )
                if ui_session_authority is not None:
                    ui_session_authority.audit_rejection(
                        exc,
                        request_id=self.headers.get("X-Agent-Rocko-Request-Id"),
                        operation="session.transport",
                    )
                response = ApplicationServiceHttpResponse(
                    exc.status,
                    {
                        "Cache-Control": "no-store",
                        "Content-Type": "application/json; charset=utf-8",
                    },
                    b'{"error":{"code":"ui.invalid_request","message":"UI session request is malformed"},"ok":false,"schema_version":1,"status":400}',
                )
            return self._send_application_response(
                response,
                extra_headers=(("X-Agent-Rocko-Host-Platform", runtime_host_platform()),)
                if method == "GET" and response.status == HTTPStatus.OK else (),
            )

        def _ui_api(self, method: str, parsed_path: Any) -> None:
            if ui_adapter is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "first-party UI application services are not enabled"},
                )
            marker = self.headers.get("X-Agent-Rocko-UI-Request")
            native_destination = self.headers.get("Sec-Fetch-Dest", "").casefold()
            binary_fetch = self.headers.get("Range") is not None or (
                "application/octet-stream"
                in {
                    item.split(";", 1)[0].strip().lower()
                    for item in self.headers.get("Accept", "").split(",")
                }
            )
            native_download = (
                marker is None
                and self.headers.get("Sec-Fetch-Mode", "").casefold() == "navigate"
                and native_destination in {"document", "empty", "iframe"}
            )
            if (
                method == "GET"
                and artifact_store is not None
                and re.fullmatch(
                    r"/api/ui/v1/artifacts/[^/]+/content", parsed_path.path
                )
                and (
                    binary_fetch
                    or native_download
                    or (
                        marker is None
                        and native_destination in {"audio", "image", "video"}
                    )
                )
            ):
                return self._send_product_artifact(
                    parsed_path,
                    adapter=ui_adapter,
                    first_party=True,
                )
            stream_started = False
            stream_disconnected = False
            heartbeat = None
            try:
                limit = ui_adapter.request_body_limit(method, parsed_path.path)
                request = self._first_party_request(
                    method, parsed_path, body_limit=limit
                )
                stream_requested = "text/event-stream" in {
                    value.split(";", 1)[0].strip().lower()
                    for value in self.headers.get("Accept", "").split(",")
                }

                heartbeat = _StreamHeartbeat(self.wfile)  # Source308b

                def emit_stream(event: Any) -> bool:
                    nonlocal stream_started, stream_disconnected
                    if stream_disconnected or heartbeat.disconnected.is_set():
                        stream_disconnected = True
                        return False
                    try:
                        if not stream_started:
                            # W19.5 (Shard 5 L1) & review P2-2: install the 5 s write timeout before the first
                            # header write so a frozen client never stalls headers or events for 30 s.
                            self.connection.settimeout(STREAM_WRITE_TIMEOUT_SECONDS)
                            self.send_response(HTTPStatus.OK)
                            self.send_header(
                                "Content-Type", "text/event-stream; charset=utf-8"
                            )
                            self.send_header("Cache-Control", "no-store")
                            self.send_header("X-Accel-Buffering", "no")
                            self.send_header("X-Agent-Rocko-API-Version", "v1")
                            request_id = self.headers.get(
                                "X-Agent-Rocko-Request-Id"
                            )
                            if request_id:
                                self.send_header(
                                    "X-Agent-Rocko-Request-Id", request_id
                                )
                            self.send_header("Connection", "close")
                            self.end_headers()
                            stream_started = True
                            heartbeat.start()
                        encoded = json.dumps(
                            event.as_dict(),
                            ensure_ascii=True,
                            allow_nan=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode("utf-8")
                        heartbeat.write(
                            f"id: {event.sequence}\nevent: {event.event_type}\ndata: ".encode(
                                "ascii"
                            )
                            + encoded
                            + b"\n\n"
                        )
                        heartbeat.flush()
                        return True
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        stream_disconnected = True
                        return False

                try:
                    response = (
                        ui_adapter.handle_stream(request, emit_stream)
                        if stream_requested
                        else ui_adapter.handle(request)
                    )
                finally:
                    heartbeat.stop()  # Source308b: nothing more after the last event but the terminal one
            except FirstPartyUiError as exc:
                if ui_session_authority is not None:
                    ui_session_authority.audit_rejection(
                        exc,
                        request_id=self.headers.get("X-Agent-Rocko-Request-Id"),
                        operation="service.transport",
                    )
                response = ApplicationServiceHttpResponse(
                    exc.status,
                    {
                        "Cache-Control": "no-store",
                        "Content-Type": "application/json; charset=utf-8",
                    },
                    json.dumps(
                        {
                            "schema_version": 1,
                            "ok": False,
                            "status": exc.status,
                            "error": {"code": exc.code, "message": exc.message},
                        },
                        separators=(",", ":"),
                        ensure_ascii=True,
                    ).encode("utf-8"),
                )
            except (TypeError, ValueError):
                exc = FirstPartyUiError(
                    "ui.invalid_request",
                    "Application-service request is malformed",
                    status=400,
                )
                if ui_session_authority is not None:
                    ui_session_authority.audit_rejection(
                        exc,
                        request_id=self.headers.get("X-Agent-Rocko-Request-Id"),
                        operation="service.transport",
                    )
                response = ApplicationServiceHttpResponse(
                    exc.status,
                    {
                        "Cache-Control": "no-store",
                        "Content-Type": "application/json; charset=utf-8",
                    },
                    b'{"error":{"code":"ui.invalid_request","message":"Application-service request is malformed"},"ok":false,"schema_version":1,"status":400}',
                )
            if stream_disconnected or (
                heartbeat is not None and heartbeat.disconnected.is_set()
            ):
                self.close_connection = True
                return None
            if stream_started:
                terminal = (
                    "response.completed"
                    if 200 <= response.status < 300
                    else "response.failed"
                )
                try:
                    self.wfile.write(
                        f"event: {terminal}\ndata: ".encode("ascii")
                        + response.body
                        + b"\n\n"
                    )
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                self.close_connection = True
                return None
            should_shutdown = (
                parsed_path.path == "/api/ui/v1/system/shutdown"
                and 200 <= response.status < 300
            )
            try:
                self._send_application_response(response)
            finally:
                if should_shutdown:
                    schedule_server_shutdown("agent-rocko-ui-ingress-shutdown")
            return None

        def _openai_compatibility_api(self, method: str, parsed_path: Any) -> None:
            """Serve the allowlisted OpenAI wire projection on this listener."""

            if openai_compatibility_adapter is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {
                        "error": {
                            "message": "OpenAI-compatible inference is not enabled",
                            "type": "server_error",
                            "param": None,
                            "code": "compatibility_unavailable",
                        }
                    },
                )
            stream_started = False
            stream_disconnected = False
            transport_request_id = (
                openai_compatibility_adapter.allocate_transport_request_id()
            )
            try:
                validate_unique_security_headers(self._remote_header_values())
                if self.headers.get("Transfer-Encoding") is not None:
                    raise RemoteIngressError(
                        "ingress.transfer_encoding_unsupported",
                        "Chunked request transfer is not supported",
                        status=400,
                    )
                raw_length = self.headers.get("Content-Length")
                try:
                    size = 0 if raw_length is None else int(raw_length, 10)
                except ValueError as exc:
                    raise RemoteIngressError(
                        "ingress.content_length_invalid",
                        "Request Content-Length is invalid",
                        status=400,
                    ) from exc
                limit = openai_compatibility_adapter.request_body_limit(
                    method, parsed_path.path
                )
                if size < 0 or size > limit:
                    raise RemoteIngressError(
                        "ingress.request_too_large",
                        "Request exceeds the compatibility capability limit",
                        status=413,
                    )
                if (
                    method == "POST"
                    and parsed_path.path
                    == OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH
                ):
                    content_type = self.headers.get("Content-Type", "")
                    media_type = content_type.split(";", 1)[0].strip().casefold()
                    if media_type != "application/json":
                        raise RemoteIngressError(
                            "ingress.json_required",
                            "Chat completions require application/json",
                            status=415,
                        )
                body = self.rfile.read(size) if size else b""
                if len(body) != size:
                    raise RemoteIngressError(
                        "ingress.incomplete_request",
                        "Request body is incomplete",
                        status=400,
                    )
                request = OpenAICompatibleHttpRequest(
                    method,
                    parsed_path.path,
                    parsed_path.query,
                    dict(self.headers.items()),
                    body,
                    str(self.client_address[0]),
                )

                def emit_chunk(chunk: bytes) -> bool:
                    nonlocal stream_started, stream_disconnected
                    if stream_disconnected:
                        return False
                    try:
                        if not stream_started:
                            # W19.5 review P2-2: install the 5 s SSE write timeout before headers on all SSE paths.
                            self.connection.settimeout(STREAM_WRITE_TIMEOUT_SECONDS)
                            self.send_response(HTTPStatus.OK)
                            self.send_header(
                                "Content-Type", "text/event-stream; charset=utf-8"
                            )
                            self.send_header("Cache-Control", "no-store")
                            self.send_header("X-Accel-Buffering", "no")
                            self.send_header("X-Request-Id", transport_request_id)
                            self.send_header("Connection", "close")
                            self.end_headers()
                            stream_started = True
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        return True
                    except (
                        BrokenPipeError,
                        ConnectionAbortedError,
                        ConnectionResetError,
                        OSError,
                    ):
                        stream_disconnected = True
                        return False

                response = openai_compatibility_adapter.handle(
                    request,
                    emit_chunk,
                    transport_request_id=transport_request_id,
                )
            except (
                BrokenPipeError,
                ConnectionAbortedError,
                ConnectionResetError,
            ):
                self.close_connection = True
                return None
            except RemoteIngressError as exc:
                response = ApplicationServiceHttpResponse(
                    exc.status,
                    {
                        "Cache-Control": "no-store",
                        "Content-Type": "application/json; charset=utf-8",
                    },
                    json.dumps(
                        {
                            "error": {
                                "message": exc.message,
                                "type": (
                                    "authentication_error"
                                    if exc.status == 401
                                    else "rate_limit_error"
                                    if exc.status == 429
                                    else "invalid_request_error"
                                ),
                                "param": None,
                                "code": exc.code,
                            }
                        },
                        ensure_ascii=True,
                        separators=(",", ":"),
                    ).encode("utf-8"),
                )
            except (TypeError, ValueError):
                response = ApplicationServiceHttpResponse(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "Cache-Control": "no-store",
                        "Content-Type": "application/json; charset=utf-8",
                    },
                    b'{"error":{"message":"The compatibility request is malformed","type":"invalid_request_error","param":null,"code":"invalid_request"}}',
                )
            if stream_started:
                self.close_connection = True
                return None
            if stream_disconnected:
                self.close_connection = True
                return None
            return self._send_application_response(response)

        def _remote_api(self, method: str, parsed_path: Any) -> None:
            if remote_adapter is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "versioned remote API is not enabled"},
                )
            stream_started = False
            stream_disconnected = False
            if (
                method == "GET"
                and artifact_store is not None
                and re.fullmatch(r"/api/v1/artifacts/[^/]+/content", parsed_path.path)
                and (
                    self.headers.get("Range") is not None
                    or "application/octet-stream"
                    in {
                        item.split(";", 1)[0].strip().lower()
                        for item in self.headers.get("Accept", "").split(",")
                    }
                )
            ):
                return self._send_product_artifact(
                    parsed_path,
                    adapter=remote_adapter,
                )
            try:
                validate_unique_security_headers(
                    self._remote_header_values()
                )
                if self.headers.get("Transfer-Encoding") is not None:
                    raise RemoteIngressError(
                        "ingress.transfer_encoding_unsupported",
                        "Chunked request transfer is not supported",
                        status=400,
                    )
                raw_length = self.headers.get("Content-Length")
                size = 0 if raw_length is None else int(raw_length, 10)
                limit = remote_adapter.request_body_limit(method, parsed_path.path)
                if size < 0 or size > limit:
                    raise RemoteIngressError(
                        "ingress.request_too_large",
                        "Request exceeds the capability limit",
                        status=413,
                    )
                body = self.rfile.read(size) if size else b""
                if len(body) != size:
                    raise RemoteIngressError(
                        "ingress.incomplete_request",
                        "Request body is incomplete",
                        status=400,
                    )
                request = ApplicationServiceHttpRequest(
                    method,
                    parsed_path.path,
                    parsed_path.query,
                    dict(self.headers.items()),
                    body,
                    str(self.client_address[0]),
                )
                stream_requested = "text/event-stream" in {
                    value.split(";", 1)[0].strip().lower()
                    for value in self.headers.get("Accept", "").split(",")
                }
                heartbeat = _StreamHeartbeat(self.wfile)  # Source308b

                def emit_stream(event: Any) -> bool:
                    nonlocal stream_started, stream_disconnected
                    if stream_disconnected or heartbeat.disconnected.is_set():
                        stream_disconnected = True
                        return False
                    try:
                        if not stream_started:
                            # W19.5 review P2-2: match the first-party SSE write timeout before writing headers.
                            self.connection.settimeout(STREAM_WRITE_TIMEOUT_SECONDS)
                            self.send_response(HTTPStatus.OK)
                            self.send_header(
                                "Content-Type", "text/event-stream; charset=utf-8"
                            )
                            self.send_header("Cache-Control", "no-store")
                            self.send_header("X-Accel-Buffering", "no")
                            self.send_header(
                                "X-Agent-Rocko-API-Version", "v1"
                            )
                            request_id = self.headers.get(
                                "X-Agent-Rocko-Request-Id"
                            )
                            if request_id:
                                self.send_header(
                                    "X-Agent-Rocko-Request-Id", request_id
                                )
                            self.send_header("Connection", "close")
                            self.end_headers()
                            stream_started = True
                            heartbeat.start()
                        encoded = json.dumps(
                            event.as_dict(),
                            ensure_ascii=True,
                            allow_nan=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode("utf-8")
                        heartbeat.write(
                            f"id: {event.sequence}\nevent: {event.event_type}\ndata: ".encode(
                                "ascii"
                            )
                            + encoded
                            + b"\n\n"
                        )
                        heartbeat.flush()
                        return True
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        stream_disconnected = True
                        return False

                try:
                    response = (
                        remote_adapter.handle_stream(request, emit_stream)
                        if stream_requested
                        else remote_adapter.handle(
                            request,
                            defer_completion=True,
                        )
                    )
                finally:
                    heartbeat.stop()  # Source308b: nothing more after the last event but the terminal one
            except RemoteIngressError as exc:
                response = ApplicationServiceHttpResponse(
                    exc.status,
                    {"Content-Type": "application/json; charset=utf-8"},
                    json.dumps(
                        {
                            "schema_version": 1,
                            "request_id": self.headers.get(
                                "X-Agent-Rocko-Request-Id"
                            ),
                            "ok": False,
                            "status": exc.status,
                            "error": {"code": exc.code, "message": exc.message},
                        },
                        separators=(",", ":"),
                        ensure_ascii=True,
                    ).encode("utf-8"),
                )
            except (TypeError, ValueError):
                response = ApplicationServiceHttpResponse(
                    HTTPStatus.BAD_REQUEST,
                    {"Content-Type": "application/json; charset=utf-8"},
                    b'{"error":{"code":"ingress.invalid_request","message":"Request is malformed"},"ok":false,"schema_version":1,"status":400}',
                )
            if stream_disconnected or (
                locals().get("heartbeat") is not None and heartbeat.disconnected.is_set()
            ):
                self.close_connection = True
                return None
            if stream_started:
                terminal = (
                    "response.completed"
                    if 200 <= response.status < 300
                    else "response.failed"
                )
                try:
                    self.wfile.write(
                        f"event: {terminal}\ndata: ".encode("ascii")
                        + response.body
                        + b"\n\n"
                    )
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                self.close_connection = True
                return None
            should_shutdown = (
                parsed_path.path == "/api/v1/system/shutdown"
                and 200 <= response.status < 300
            )
            try:
                self._send_application_response(response)
            finally:
                if should_shutdown:
                    schedule_server_shutdown("agent-rocko-remote-ingress-shutdown")

        @staticmethod
        def _artifact_range(
            range_header: str | None,
            query: str,
            size_bytes: int,
            *,
            maximum_bytes: int | None = None,
        ) -> tuple[int, int, bool]:
            if size_bytes < 1:
                raise ValueError("artifact is empty")
            values = parse_qs(query, keep_blank_values=True, strict_parsing=True)
            unknown = set(values) - {"start", "end_exclusive"}
            if unknown or any(len(items) != 1 for items in values.values()):
                raise ValueError("artifact range query is invalid")
            if range_header is not None and values:
                raise ValueError("Range header and range query are mutually exclusive")
            if range_header is not None:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
                if match is None or (not match.group(1) and not match.group(2)):
                    raise ValueError("only one explicit byte range is supported")
                if match.group(1):
                    start = int(match.group(1), 10)
                    end = (
                        size_bytes
                        if not match.group(2)
                        else min(int(match.group(2), 10) + 1, size_bytes)
                    )
                else:
                    suffix = int(match.group(2), 10)
                    if suffix < 1:
                        raise ValueError("artifact suffix range is invalid")
                    start = max(size_bytes - suffix, 0)
                    end = size_bytes
                partial = True
            elif values:
                start = int(values.get("start", ["0"])[0], 10)
                end = int(values.get("end_exclusive", [str(size_bytes)])[0], 10)
                partial = start != 0 or end != size_bytes
            else:
                start, end, partial = 0, size_bytes, False
            if start < 0 or start >= size_bytes or end <= start or end > size_bytes:
                raise ValueError("artifact byte range is unsatisfiable")
            if maximum_bytes is not None and end - start > maximum_bytes:
                raise _ArtifactRangeTooLarge(
                    "artifact byte range exceeds the native transport limit"
                )
            return start, end, partial

        def _send_product_artifact(
            self,
            parsed_path: Any,
            *,
            adapter: ApplicationServiceHttpAdapter | FirstPartyUiHttpAdapter | None,
            first_party: bool = False,
        ) -> None:
            if adapter is None or artifact_store is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "native artifact delivery is unavailable"},
                )
            request: ApplicationServiceHttpRequest | None = None
            response_started = False
            try:
                if first_party:
                    request = self._first_party_request(
                        "GET", parsed_path, body_limit=0
                    )
                else:
                    validate_unique_security_headers(
                        self._remote_header_values()
                    )
                    if self.headers.get("Transfer-Encoding") is not None:
                        raise RemoteIngressError(
                            "ingress.transfer_encoding_unsupported",
                            "Chunked request transfer is not supported",
                            status=400,
                        )
                    raw_length = self.headers.get("Content-Length")
                    if raw_length not in {None, "0"}:
                        raise RemoteIngressError(
                            "ingress.invalid_request",
                            "Artifact GET requests cannot contain a body",
                            status=400,
                        )
                    request = ApplicationServiceHttpRequest(
                        "GET",
                        parsed_path.path,
                        parsed_path.query,
                        dict(self.headers.items()),
                        b"",
                        str(self.client_address[0]),
                    )
                with adapter.admit_native_response(
                    request,
                    expected_capability_id="artifacts.content",
                ) as admission:
                    def send_json_result(
                        status: int,
                        code: str,
                        message: str,
                        outcome: str,
                        *,
                        extra_headers: tuple[tuple[str, str], ...] = (),
                    ) -> None:
                        nonlocal response_started
                        response_started = True
                        self._json(
                            status,
                            {"error": {"code": code, "message": message}},
                            extra_headers=extra_headers,
                        )
                        admission.report_response(status, outcome)

                    def cancelled() -> bool:
                        return (
                            admission.context.cancelled()
                            or admission.context.deadline_expired()
                        )

                    def bound_socket_to_deadline() -> bool:
                        deadline = admission.context.deadline_monotonic_ns
                        if deadline is None:
                            return True
                        remaining_seconds = (
                            deadline - time.monotonic_ns()
                        ) / 1_000_000_000
                        if remaining_seconds <= 0:
                            return False
                        current_timeout = self.connection.gettimeout()
                        if (
                            current_timeout is None
                            or remaining_seconds < current_timeout
                        ):
                            self.connection.settimeout(remaining_seconds)
                        return True

                    if not bound_socket_to_deadline():
                        return send_json_result(
                            HTTPStatus.GATEWAY_TIMEOUT,
                            "artifacts.delivery_cancelled",
                            "Artifact delivery was cancelled or timed out",
                            "failed",
                        )

                    artifact_id = admission.payload.get("artifact_id")
                    if not isinstance(artifact_id, str):
                        return send_json_result(
                            HTTPStatus.NOT_FOUND,
                            "artifacts.not_found",
                            "Artifact was not found",
                            "rejected",
                        )
                    try:
                        manifest = artifact_store.verify(
                            artifact_id,
                            cancel_check=cancelled,
                        )
                    except KeyError:
                        # storage-keep: removed media says so plainly (410), as the read service does.
                        from .product_application_services import missing_artifact_error
                        missing = missing_artifact_error(artifact_store, artifact_id)
                        return send_json_result(
                            missing.status,
                            missing.code,
                            missing.message,
                            "rejected",
                        )
                    except ValueError:
                        return send_json_result(
                            HTTPStatus.NOT_FOUND,
                            "artifacts.not_found",
                            "Artifact was not found",
                            "rejected",
                        )
                    except ProductArtifactCancellationError:
                        return send_json_result(
                            HTTPStatus.GATEWAY_TIMEOUT,
                            "artifacts.delivery_cancelled",
                            "Artifact delivery was cancelled or timed out",
                            "failed",
                        )
                    except (
                        ProductArtifactError,
                        sqlite3.Error,
                        OSError,
                    ):
                        return send_json_result(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            "artifacts.integrity_failed",
                            "Artifact integrity verification failed",
                            "failed",
                        )
                    if not bound_socket_to_deadline():
                        return send_json_result(
                            HTTPStatus.GATEWAY_TIMEOUT,
                            "artifacts.delivery_cancelled",
                            "Artifact delivery was cancelled or timed out",
                            "failed",
                        )
                    # M-P1-01: only a PDF may be framed (Canvas PDF preview);
                    # HTML, SVG and every other type are refused in a frame.
                    if (
                        self.headers.get("Sec-Fetch-Dest", "").casefold()
                        in {"iframe", "frame", "embed", "object"}
                        and _artifact_media_class(manifest.media_type) != "pdf"
                    ):
                        return send_json_result(
                            HTTPStatus.FORBIDDEN,
                            "artifacts.frame_forbidden",
                            "Only PDF artifacts may be shown in a frame",
                            "rejected",
                        )
                    etag = f'"{manifest.sha256}"'
                    if self.headers.get("If-None-Match") == etag:
                        if cancelled():
                            return send_json_result(
                                HTTPStatus.GATEWAY_TIMEOUT,
                                "artifacts.delivery_cancelled",
                                "Artifact delivery was cancelled or timed out",
                                "failed",
                            )
                        if not bound_socket_to_deadline():
                            return send_json_result(
                                HTTPStatus.GATEWAY_TIMEOUT,
                                "artifacts.delivery_cancelled",
                                "Artifact delivery was cancelled or timed out",
                                "failed",
                            )
                        response_started = True
                        try:
                            self.send_response(HTTPStatus.NOT_MODIFIED)
                            self.send_header("ETag", etag)
                            self.send_header("Accept-Ranges", "bytes")
                            self.send_header(
                                "Content-Length", str(manifest.size_bytes)
                            )
                            self.send_header("Connection", "close")
                            self.end_headers()
                            if cancelled() or not bound_socket_to_deadline():
                                raise ProductArtifactCancellationError(
                                    "artifact delivery was cancelled"
                                )
                            self.wfile.flush()
                        except (
                            BrokenPipeError,
                            ConnectionAbortedError,
                            ConnectionResetError,
                            ssl.SSLEOFError,
                        ):
                            raise
                        except (ProductArtifactError, OSError):
                            admission.report_response(304, "failed")
                            raise
                        admission.report_response(304, "completed")
                        self.close_connection = True
                        return None
                    try:
                        start, end, partial = self._artifact_range(
                            self.headers.get("Range"),
                            parsed_path.query,
                            manifest.size_bytes,
                            maximum_bytes=(
                                None
                                if first_party
                                else MAX_REMOTE_BINARY_ARTIFACT_RANGE_BYTES
                            ),
                        )
                    except _ArtifactRangeTooLarge:
                        return send_json_result(
                            HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                            "artifacts.range_too_large",
                            "Artifact range exceeds the native transfer limit",
                            "rejected",
                        )
                    except (TypeError, ValueError):
                        return send_json_result(
                            HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE,
                            "artifacts.range_unsatisfiable",
                            "Artifact byte range is unsatisfiable",
                            "rejected",
                            extra_headers=(
                                (
                                    "Content-Range",
                                    f"bytes */{manifest.size_bytes}",
                                ),
                            ),
                        )
                    chunks = artifact_store.iter_verified_range(
                        manifest,
                        start=start,
                        end_exclusive=end,
                        cancel_check=cancelled,
                    )
                    try:
                        first = next(chunks)
                    except ProductArtifactCancellationError:
                        return send_json_result(
                            HTTPStatus.GATEWAY_TIMEOUT,
                            "artifacts.delivery_cancelled",
                            "Artifact delivery was cancelled or timed out",
                            "failed",
                        )
                    except KeyError:
                        # SK4: media cleaned after verify() still says so plainly (410).
                        from .product_application_services import missing_artifact_error
                        missing = missing_artifact_error(artifact_store, artifact_id)
                        return send_json_result(
                            missing.status,
                            missing.code,
                            missing.message,
                            "rejected",
                        )
                    except (
                        ProductArtifactError,
                        sqlite3.Error,
                        OSError,
                    ):
                        return send_json_result(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            "artifacts.integrity_failed",
                            "Artifact integrity verification failed",
                            "failed",
                        )
                    if cancelled():
                        return send_json_result(
                            HTTPStatus.GATEWAY_TIMEOUT,
                            "artifacts.delivery_cancelled",
                            "Artifact delivery was cancelled or timed out",
                            "failed",
                        )
                    if not bound_socket_to_deadline():
                        return send_json_result(
                            HTTPStatus.GATEWAY_TIMEOUT,
                            "artifacts.delivery_cancelled",
                            "Artifact delivery was cancelled or timed out",
                            "failed",
                        )
                    response_status = (
                        HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK
                    )
                    response_started = True
                    try:
                        self.send_response(response_status)
                        self.send_header("Content-Type", manifest.media_type)
                        self.send_header("Content-Length", str(end - start))
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("ETag", etag)
                        self.send_header("Cache-Control", "private, no-store")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        for name, value in _artifact_security_headers(manifest):
                            self.send_header(name, value)
                        if partial:
                            self.send_header(
                                "Content-Range",
                                f"bytes {start}-{end - 1}/{manifest.size_bytes}",
                            )
                        self.send_header("Connection", "close")
                        self.end_headers()
                        if cancelled():
                            raise ProductArtifactCancellationError(
                                "artifact delivery was cancelled"
                            )
                        if not bound_socket_to_deadline():
                            raise ProductArtifactCancellationError(
                                "artifact delivery deadline expired"
                            )
                        self.wfile.write(first)
                        for chunk in chunks:
                            if cancelled():
                                raise ProductArtifactCancellationError(
                                    "artifact delivery was cancelled"
                                )
                            if not bound_socket_to_deadline():
                                raise ProductArtifactCancellationError(
                                    "artifact delivery deadline expired"
                                )
                            self.wfile.write(chunk)
                        if not bound_socket_to_deadline():
                            raise ProductArtifactCancellationError(
                                "artifact delivery deadline expired"
                            )
                        self.wfile.flush()
                    except (
                        BrokenPipeError,
                        ConnectionAbortedError,
                        ConnectionResetError,
                        ssl.SSLEOFError,
                    ):
                        raise
                    except (
                        KeyError,
                        ProductArtifactError,
                        sqlite3.Error,
                        OSError,
                    ):
                        admission.report_response(response_status, "failed")
                        raise
                    admission.report_response(response_status, "completed")
                    self.close_connection = True
                    return None
            except RemoteIngressError as exc:
                return self._json(
                    exc.status,
                    {"error": {"code": exc.code, "message": exc.message}},
                )
            except FirstPartyUiError as exc:
                if request is None and ui_session_authority is not None:
                    ui_session_authority.audit_rejection(
                        exc,
                        request_id=self.headers.get("X-Agent-Rocko-Request-Id"),
                        operation="artifact.transport",
                    )
                return self._json(
                    exc.status,
                    {"error": {"code": exc.code, "message": exc.message}},
                )
            except (
                BrokenPipeError,
                ConnectionAbortedError,
                ConnectionResetError,
                ssl.SSLEOFError,
            ):
                self.close_connection = True
                return None
            except ProductArtifactCancellationError:
                self.close_connection = True
                return None
            except (ProductArtifactError, sqlite3.Error, OSError):
                if not response_started:
                    return self._json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {"error": {"code": "artifacts.integrity_failed", "message": "Artifact integrity verification failed"}},
                    )
                self.close_connection = True
                return None

        @staticmethod
        def _harness_session(payload: Mapping[str, object]) -> SessionIdentity:
            value = payload.get("session")
            if not isinstance(value, Mapping) or set(value) != {
                "schema_version",
                "service_id",
                "build_id",
                "instance_id",
                "session_id",
            }:
                raise ValueError("session must be one exact SessionIdentity object")
            session = SessionIdentity(**dict(value))
            if session.service_id != AGENT_ROCKO_SERVICE_ID:
                raise ValueError("harness sessions must belong to agent_rocko")
            return session

        @staticmethod
        def _required_text(
            payload: Mapping[str, object], name: str, *, maximum: int = 16 * 1024
        ) -> str:
            value = payload.get(name)
            if not isinstance(value, str) or not value or len(value) > maximum:
                raise ValueError(f"{name} must be bounded nonempty text")
            return value

        @staticmethod
        def _inspection_paths(payload: Mapping[str, object]) -> tuple[str, ...]:
            value = payload.get("inspection_paths", ["src"])
            if (
                not isinstance(value, list)
                or not value
                or len(value) > 128
                or any(not isinstance(item, str) or not item for item in value)
            ):
                raise ValueError("inspection_paths must be a bounded nonempty array")
            return tuple(value)

        @staticmethod
        def _chat_response(outcome: Any) -> dict[str, Any]:
            context = outcome.context
            return {
                "session_id": outcome.session_id,
                "request_id": outcome.request_id,
                "status": outcome.status,
                "result": outcome.result.as_dict(),
                "context_receipt": {
                    "selected_event_ids": list(context.selected_event_ids),
                    "source_heads": dict(context.source_heads),
                    "projected_bytes": context.projected_bytes,
                    "loss_receipt": (
                        None
                        if context.loss_receipt is None
                        else context.loss_receipt.compact()  # Source272: the count, not every omitted id.
                    ),
                },
                "replayed": outcome.replayed,
            }

        def _sse_data(self, event: Mapping[str, object]) -> bool:
            try:
                body = json.dumps(
                    event, ensure_ascii=True, separators=(",", ":")
                ).encode("utf-8")
                self.wfile.write(b"data: " + body + b"\n\n")
                self.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError, OSError):
                return False

        def _harness_chat(self, payload: Mapping[str, object]) -> None:
            if harness_runtime is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "harness runtime is not enabled"},
                )
            session = self._harness_session(payload)
            request_id = self._required_text(payload, "request_id", maximum=192)
            prompt = self._required_text(payload, "prompt", maximum=256 * 1024)
            stream = payload.get("stream", False)
            if not isinstance(stream, bool):
                raise ValueError("stream must be boolean")
            if not stream:
                outcome = harness_runtime.chat(
                    session, request_id=request_id, prompt=prompt
                )
                return self._json(HTTPStatus.OK, self._chat_response(outcome))

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            connected = True

            def emit_delta(event: Any) -> None:
                nonlocal connected
                if connected:
                    connected = self._sse_data(
                        {
                            "type": "content.delta",
                            "sequence": event.sequence,
                            "delta": event.delta,
                            "observed_model": event.observed_model,
                            "finish_reason": event.finish_reason,
                        }
                    )

            try:
                outcome = harness_runtime.chat(
                    session,
                    request_id=request_id,
                    prompt=prompt,
                    on_stream_event=emit_delta,
                )
                if connected:
                    self._sse_data(
                        {"type": "response.completed", **self._chat_response(outcome)}
                    )
            except Exception as exc:  # response headers are already committed
                if connected:
                    self._sse_data(
                        {
                            "type": "response.failed",
                            "error": type(exc).__name__,
                        }
                    )
            self.close_connection = True
            return None

        def _harness_operation(self, payload: Mapping[str, object]) -> None:
            if harness_runtime is None or resolved_harness_root is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "harness runtime is not enabled"},
                )
            start = payload.get("start", False)
            if not isinstance(start, bool):
                raise ValueError("start must be boolean")
            outcome = harness_runtime.analyze_repository(
                self._harness_session(payload),
                operation_id=self._required_text(
                    payload, "operation_id", maximum=192
                ),
                request_id=self._required_text(payload, "request_id", maximum=192),
                objective=self._required_text(
                    payload, "objective", maximum=64 * 1024
                ),
                repository_root=resolved_harness_root,
                inspection_paths=self._inspection_paths(payload),
                start=start,
            )
            return self._json(HTTPStatus.OK, outcome.as_dict())

        def _harness_control(
            self, payload: Mapping[str, object], action: str
        ) -> None:
            if harness_runtime is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "harness runtime is not enabled"},
                )
            session = self._harness_session(payload)
            operation_id = self._required_text(
                payload, "operation_id", maximum=192
            )
            if action == "steer":
                outcome = harness_runtime.steer_operation(
                    session,
                    operation_id=operation_id,
                    steer_id=self._required_text(payload, "steer_id", maximum=192),
                    instruction=self._required_text(
                        payload, "instruction", maximum=16 * 1024
                    ),
                )
            elif action == "pause":
                outcome = harness_runtime.pause_operation(
                    session,
                    operation_id=operation_id,
                    pause_id=self._required_text(payload, "pause_id", maximum=192),
                )
            else:
                outcome = harness_runtime.cancel_operation(
                    session,
                    operation_id=operation_id,
                    cancellation_id=self._required_text(
                        payload, "cancellation_id", maximum=192
                    ),
                )
            return self._json(HTTPStatus.ACCEPTED, outcome)

        def _request_vme_object(self) -> Mapping[str, object]:
            try:
                size = int(self.headers.get("Content-Length", "-1"))
            except ValueError as exc:
                raise ValueError("invalid Content-Length") from exc
            if size < 0 or size > MAX_VME_PROJECT_BYTES:
                raise ValueError("request exceeds the VME project API limit")
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError("incomplete request")
            payload = loads_bounded_json(raw, max_bytes=MAX_VME_PROJECT_BYTES)
            if not isinstance(payload, Mapping):
                raise ValueError("request must be an object")
            return payload

        def _vme_json(self, status: int, value: Any) -> None:
            try:
                body = json.dumps(
                    value, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
            except (TypeError, ValueError):
                status = HTTPStatus.INTERNAL_SERVER_ERROR
                body = b'{"error":"invalid VME response"}'
            return self._send(
                status,
                body,
                max_body_bytes=MAX_VME_PROJECT_RESPONSE_BYTES,
            )

        def _send_minimax_output(self, path: str) -> None:
            if omni_runtime is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "Omni engine is not enabled"},
                )
            parts = path.split("/")
            if len(parts) != 6:
                return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            try:
                target = omni_runtime.minimax_output_path(parts[4], parts[5])
                size = target.stat().st_size
            except (FileNotFoundError, OSError, ValueError):
                return self._json(
                    HTTPStatus.NOT_FOUND, {"error": "output not found"}
                )
            if size <= 0 or size > MAX_OMNI_ARTIFACT_BYTES:
                return self._json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": "output is outside the delivery limit"},
                )
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/wav")
            self.send_header(
                "Content-Disposition", f'attachment; filename="{target.name}"'
            )
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(size))
            self.send_header("Connection", "close")
            self.end_headers()
            with target.open("rb") as stream:
                while chunk := stream.read(64 * 1024):
                    self.wfile.write(chunk)
            self.close_connection = True

        def _proxy_tts(self, method: str) -> None:
            if not _is_safe_proxy_path(self.path):
                return self._json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "invalid TTS proxy path"},
                )
            if tts_runtime is None or tts_endpoint is None:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "TTS engine is not enabled"},
                )
            status = self._tts_status()
            if not status["ready"]:
                return self._json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "TTS engine is unavailable"},
                )
            try:
                size_header = self.headers.get("Content-Length")
                size = int(size_header) if size_header is not None else 0
            except ValueError:
                size = -1
            if size < 0 or size > MAX_TTS_PROXY_REQUEST_BYTES:
                return self._json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": "TTS request is too large"},
                )
            body = self.rfile.read(size) if size else None
            if body is not None and len(body) != size:
                return self._json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "incomplete TTS request"},
                )
            connection: http.client.HTTPConnection | None = None
            try:
                upstream_headers = dict(tts_runtime.proxy_headers())
                for name in ("Content-Type", "Accept", "Range"):
                    value = self.headers.get(name)
                    if value:
                        upstream_headers[name] = value
                connection = http.client.HTTPConnection(
                    tts_endpoint.hostname, tts_endpoint.port, timeout=120
                )
                connection.request(method, self.path, body=body, headers=upstream_headers)
                response = connection.getresponse()
            except (OSError, RuntimeError, ValueError, http.client.HTTPException):
                if connection is not None:
                    connection.close()
                return self._json(
                    HTTPStatus.BAD_GATEWAY,
                    {"error": "TTS engine request failed"},
                )
            try:
                length_header = response.getheader("Content-Length")
                length = int(length_header) if length_header is not None else None
                if length is not None and (
                    length < 0 or length > MAX_TTS_PROXY_RESPONSE_BYTES
                ):
                    return self._json(
                        HTTPStatus.BAD_GATEWAY,
                        {"error": "TTS engine response is too large"},
                    )
                self.send_response(response.status)
                for name in (
                    "Content-Type",
                    "Content-Disposition",
                    "Cache-Control",
                    "ETag",
                    "Last-Modified",
                    "Accept-Ranges",
                    "Content-Range",
                ):
                    value = response.getheader(name)
                    if value is not None:
                        self.send_header(name, value)
                self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("X-Frame-Options", "DENY")
                if length is not None:
                    self.send_header("Content-Length", str(length))
                self.send_header("Connection", "close")
                self.end_headers()
                transferred = 0
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    transferred += len(chunk)
                    if transferred > MAX_TTS_PROXY_RESPONSE_BYTES:
                        break
                    self.wfile.write(chunk)
                self.close_connection = True
            finally:
                response.close()
                connection.close()

        def _connector_oauth_callback(self, parsed_path: Any) -> None:
            # A provider's browser redirect cannot carry AR credentials; the
            # single-use OAuth state (constant-time matched) is the authority.
            accepted = False
            if connector_oauth_callback is not None and legacy_projection_enabled:
                query = parse_qs(parsed_path.query, keep_blank_values=True)

                def value(name: str) -> str:
                    items = query.get(name) or [""]
                    return str(items[0])[:4096]

                error = value("error_description") or value("error")
                try:
                    accepted = bool(connector_oauth_callback(value("state"), value("code"), error))
                except Exception:
                    accepted = False
            message = (
                "Account authorized. You can close this window and return to Agent Rocko."
                if accepted else
                "Authorization was not accepted. Return to Agent Rocko for details."
            )
            body = (
                "<!doctype html><meta charset=utf-8><title>Agent Rocko account</title>"
                f"<p>{html.escape(message)}</p>"
            ).encode("utf-8")
            return self._send(
                HTTPStatus.OK if accepted else HTTPStatus.BAD_REQUEST,
                body,
                "text/html; charset=utf-8",
                extra_headers=(
                    ("Cache-Control", "no-store"),
                    ("Referrer-Policy", "no-referrer"),
                    ("Content-Security-Policy", "default-src 'none'"),
                ),
            )

        def do_GET(self) -> None:
            if not _request_target_within_limits(self.path):
                return self._json(
                    HTTPStatus.REQUEST_URI_TOO_LONG, {"error": "path too long"}
                )
            parsed_path = urlsplit(self.path)
            path = parsed_path.path
            try:
                if path == FIRST_PARTY_UI_SESSION_PATH:
                    return self._ui_session("GET", parsed_path)
                if path.startswith(FIRST_PARTY_UI_SERVICE_PREFIX):
                    return self._ui_api("GET", parsed_path)
                if path == CONNECTOR_OAUTH_CALLBACK_PATH:
                    return self._connector_oauth_callback(parsed_path)
                if path in {
                    OPENAI_COMPATIBILITY_MODELS_PATH,
                    OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
                }:
                    return self._openai_compatibility_api("GET", parsed_path)
                if path.startswith("/v1/"):
                    return self._json(
                        HTTPStatus.NOT_FOUND,
                        {
                            "error": {
                                "message": "Compatibility route was not found",
                                "type": "invalid_request_error",
                                "param": None,
                                "code": "route_not_found",
                            }
                        },
                    )
                if path.startswith("/api/v"):
                    return self._remote_api("GET", parsed_path)
                if not legacy_projection_enabled:
                    return self._json(
                        HTTPStatus.NOT_FOUND,
                        {"error": "remote clients must use the authenticated v1 API"},
                    )
                if path == "/":
                    return self._send(
                        HTTPStatus.OK,
                        page,
                        "text/html; charset=utf-8",
                        max_body_bytes=MAX_UI_ASSET_BYTES,
                        extra_headers=_UI_RESPONSE_HEADERS,
                    )
                if path in ui_assets:
                    body, content_type = ui_assets[path]
                    return self._send(
                        HTTPStatus.OK,
                        body,
                        content_type,
                        max_body_bytes=MAX_UI_ASSET_BYTES,
                        extra_headers=_UI_RESPONSE_HEADERS,
                    )
                if path.startswith("/apps/"):
                    try:
                        peer_is_loopback = ipaddress.ip_address(
                            str(self.client_address[0]).split("%", 1)[0]
                        ).is_loopback
                    except ValueError:
                        peer_is_loopback = False
                    if not peer_is_loopback:
                        return self._json(
                            HTTPStatus.FORBIDDEN,
                            {"error": "Rocko Apps are local-only"},
                        )
                    req_host = (self.headers.get("Host") or "").strip().casefold()
                    if ui_adapter is not None and req_host not in ui_adapter.allowed_hosts:
                        return self._json(
                            HTTPStatus.FORBIDDEN,
                            {"error": "Invalid Rocko App request host"},
                        )
                    if rocko_apps_host is None:
                        return self._json(
                            HTTPStatus.NOT_FOUND,
                            {"error": "Rocko Apps host is not enabled"},
                        )
                    # SEC-1: refuse direct top-level browser tab navigation into app pages
                    fetch_dest = (self.headers.get("Sec-Fetch-Dest") or "").strip().lower()
                    if fetch_dest == "document":
                        return self._json(
                            HTTPStatus.FORBIDDEN,
                            {"error": "Rocko Apps must be opened inside Agent Rocko Canvas"},
                        )
                    req_origin = (self.headers.get("Origin") or "").strip().lower()
                    allowed_origins_lower = (
                        {o.lower() for o in ui_adapter.allowed_origins}
                        if ui_adapter is not None
                        else set()
                    )
                    if req_origin and req_origin != "null" and req_origin not in allowed_origins_lower:
                        return self._json(
                            HTTPStatus.FORBIDDEN,
                            {"error": "Cross-origin Rocko App asset requests are forbidden"},
                        )
                    fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
                    if fetch_site == "cross-site" and fetch_dest in {"", "empty", "iframe"}:
                        return self._json(
                            HTTPStatus.FORBIDDEN,
                            {"error": "Cross-site Rocko App requests are forbidden"},
                        )
                    remainder = path[len("/apps/"):]
                    parts = remainder.split("/", 1)
                    app_id = parts[0]
                    rel_path = parts[1] if len(parts) > 1 else ""
                    if not app_id or "/" not in remainder:
                        return self._json(
                            HTTPStatus.NOT_FOUND,
                            {"error": "Use /apps/<app-id>/ to load a Rocko App"},
                        )
                    try:
                        body, content_type = rocko_apps_host.read_public_asset(
                            app_id, rel_path
                        )
                    except Exception as exc:
                        status_code = getattr(exc, "status", 404)
                        safe_msg = (
                            "App asset not found"
                            if status_code == 404
                            else ("App asset access forbidden" if status_code == 403 else "App asset unavailable")
                        )
                        return self._json(
                            HTTPStatus(status_code),
                            {"error": safe_msg},
                        )
                    # SEC-1 & SEC-9: derive loopback origin dynamically from the allowlisted Host
                    # (supporting 127.0.0.1, localhost, and [::1]) while allowing sandboxed
                    # opaque ("null") canvas iframe subresources to load safely.
                    bound_port = getattr(self.server, "server_port", port)
                    bound_host = host if host not in ("0.0.0.0", "::", "") else "127.0.0.1"
                    formatted_bound = (
                        f"[{bound_host}]"
                        if ":" in bound_host and not bound_host.startswith("[")
                        else bound_host
                    )
                    scheme = "https" if tls_context is not None else "http"
                    if ui_adapter is not None and req_host in ui_adapter.allowed_hosts:
                        app_origin = f"{scheme}://{req_host}"
                    else:
                        app_origin = f"{scheme}://{formatted_bound}:{bound_port}"
                    app_prefix = f"{app_origin}/apps/{app_id}/"
                    app_headers_list = [
                        ("Cache-Control", "no-store"),
                        (
                            "Content-Security-Policy",
                            f"sandbox allow-scripts allow-forms allow-downloads; "
                            f"default-src 'none'; script-src {app_prefix}; "
                            f"style-src {app_prefix} 'unsafe-inline'; "
                            f"img-src {app_prefix} data: blob:; "
                            f"media-src {app_prefix} blob:; "
                            f"font-src {app_prefix}; "
                            "connect-src 'none'; object-src 'none'; "
                            "base-uri 'none'; frame-ancestors 'self'; form-action 'none'",
                        ),
                        ("Cross-Origin-Resource-Policy", "cross-origin"),
                        ("Cross-Origin-Opener-Policy", "same-origin"),
                        ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
                        ("Referrer-Policy", "no-referrer"),
                        ("X-Content-Type-Options", "nosniff"),
                        ("X-Frame-Options", "SAMEORIGIN"),
                        ("Vary", "Origin"),
                    ]
                    if req_origin == "null":
                        app_headers_list.append(("Access-Control-Allow-Origin", "null"))
                    app_headers = tuple(app_headers_list)
                    return self._send(
                        HTTPStatus.OK,
                        body,
                        content_type,
                        max_body_bytes=MAX_UI_ASSET_BYTES,
                        extra_headers=app_headers,
                    )
                if not self._allow_legacy_request(
                    mutation=False,
                    guardian_identity_probe=path == "/api/runtime-identity",
                ):
                    return None
                if (
                    path == "/api/ready"
                    and "model" in parse_qs(parsed_path.query, keep_blank_values=True)
                ):
                    return self._proxy_tts("GET")
                if path in ("/health", "/api/health", "/api/ready"):
                    health: dict[str, Any] = {
                        "status": "ready",
                        "service_id": AGENT_ROCKO_SERVICE_ID,
                    }
                    if tts_runtime is not None:
                        health["engines"] = {"tts": self._tts_status()}
                    if omni_runtime is not None:
                        health.setdefault("engines", {})["minimax_music3"] = (
                            self._omni_status()
                        )
                    if harness_runtime is not None:
                        health["harness"] = {"status": "enabled"}
                    if build_id is not None:
                        health["build_id"] = build_id
                        health["instance_id"] = instance_id
                    return self._json(
                        HTTPStatus.OK,
                        health,
                    )
                if path == "/api/runtime-identity":
                    if build_id is None:
                        return self._json(
                            HTTPStatus.SERVICE_UNAVAILABLE,
                            {"error": "native guardian runtime identity is unavailable"},
                        )
                    return self._json(
                        HTTPStatus.OK,
                        {
                            "service_id": AGENT_ROCKO_SERVICE_ID,
                            "build_id": build_id,
                            "instance_id": instance_id,
                            **({"source_revision": runtime_source_revision}
                               if runtime_source_revision is not None else {}),
                            **({"copy_distro": copy_distro} if copy_distro is not None else {}),
                            # Linux portable: named only on the Linux host; absent means Windows, as before.
                            **({"host_platform": "linux"} if runtime_host_platform() == "linux" else {}),
                        },
                        extra_headers=(("X-Agent-Rocko-Runtime", f"{build_id};{copy_distro}"),)
                            if copy_distro is not None else (),
                    )
                if path == "/api/engines/tts":
                    return self._json(HTTPStatus.OK, self._tts_status())
                if path == "/api/minimax_music3/status":
                    return self._json(HTTPStatus.OK, self._omni_status())
                if path.startswith("/api/minimax_music3/outputs/"):
                    return self._send_minimax_output(path)
                if path == "/api/project/schema":
                    if vme_runtime is None:
                        return self._json(
                            HTTPStatus.SERVICE_UNAVAILABLE,
                            {"error": "VME project domain is not enabled"},
                        )
                    return self._vme_json(HTTPStatus.OK, vme_runtime.schema())
                if path == "/api/project/files":
                    if vme_runtime is None:
                        return self._json(
                            HTTPStatus.SERVICE_UNAVAILABLE,
                            {"error": "VME project domain is not enabled"},
                        )
                    return self._vme_json(
                        HTTPStatus.OK, vme_runtime.list_projects()
                    )
                if path == "/api/project/current":
                    if vme_runtime is None:
                        return self._json(
                            HTTPStatus.SERVICE_UNAVAILABLE,
                            {"error": "VME project domain is not enabled"},
                        )
                    return self._vme_json(HTTPStatus.OK, vme_runtime.load_current())
                if path == "/api/product":
                    return self._json(HTTPStatus.OK, product_manifest)
                if path in ("/api/state", "/api/events"):
                    view = store.view()
                    if path == "/api/events":
                        view = {
                            "generation": view["generation"],
                            "sequence": view["sequence"],
                            "events": view["events"],
                        }
                    return self._json(HTTPStatus.OK, view)
                if _is_tts_proxy_route(path):
                    return self._proxy_tts("GET")
                return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            except (OSError, TypeError, ValueError):
                return self._json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": "projection unavailable"},
                )

        def do_POST(self) -> None:
            if not _request_target_within_limits(self.path):
                return self._json(
                    HTTPStatus.REQUEST_URI_TOO_LONG, {"error": "path too long"}
                )
            parsed_path = urlsplit(self.path)
            path = parsed_path.path
            if path == FIRST_PARTY_UI_CANCEL_PATH:
                return self._ui_session("POST", parsed_path)
            if path.startswith(FIRST_PARTY_UI_SERVICE_PREFIX):
                return self._ui_api("POST", parsed_path)
            if path == FIRST_PARTY_UI_SESSION_PATH:
                return self._method_not_allowed()
            if path in {
                OPENAI_COMPATIBILITY_MODELS_PATH,
                OPENAI_COMPATIBILITY_CHAT_COMPLETIONS_PATH,
            }:
                return self._openai_compatibility_api("POST", parsed_path)
            if path.startswith("/v1/"):
                return self._json(
                    HTTPStatus.NOT_FOUND,
                    {
                        "error": {
                            "message": "Compatibility route was not found",
                            "type": "invalid_request_error",
                            "param": None,
                            "code": "route_not_found",
                        }
                    },
                )
            if path.startswith("/api/v"):
                return self._remote_api("POST", parsed_path)
            if not legacy_projection_enabled:
                return self._json(
                    HTTPStatus.NOT_FOUND,
                    {"error": "remote clients must use the authenticated v1 API"},
                )
            if not self._allow_legacy_request(
                mutation=True,
                require_json=path in _LEGACY_JSON_MUTATION_ROUTES,
            ):
                return None
            harness_routes = {
                "/api/harness/chat": "chat",
                "/api/harness/operations/repository-analysis": "operation",
                "/api/harness/operations/steer": "steer",
                "/api/harness/operations/pause": "pause",
                "/api/harness/operations/cancel": "cancel",
            }
            harness_action = harness_routes.get(path)
            if harness_action is not None:
                try:
                    payload = self._request_object()
                    if harness_action == "chat":
                        return self._harness_chat(payload)
                    if harness_action == "operation":
                        return self._harness_operation(payload)
                    return self._harness_control(payload, harness_action)
                except ExplicitOperationStartRequired:
                    return self._json(
                        HTTPStatus.CONFLICT,
                        {"error": "explicit_operation_start_required"},
                    )
                except IndeterminateModelAttempt:
                    return self._json(
                        HTTPStatus.CONFLICT,
                        {"error": "indeterminate_model_attempt"},
                    )
                except HarnessOperationPaused:
                    return self._json(
                        HTTPStatus.CONFLICT, {"error": "operation_paused"}
                    )
                except HarnessOperationCancelled:
                    return self._json(
                        HTTPStatus.CONFLICT, {"error": "operation_cancelled"}
                    )
                except ModelExecutionCancelled:
                    return self._json(
                        HTTPStatus.CONFLICT, {"error": "model_execution_cancelled"}
                    )
                except ModelHarnessRuntimeError:
                    return self._json(
                        HTTPStatus.CONFLICT, {"error": "harness_request_rejected"}
                    )
                except ModelProviderError:
                    return self._json(
                        HTTPStatus.BAD_GATEWAY,
                        {"error": "model_provider_unavailable"},
                    )
                except (
                    BoundedJsonError,
                    TypeError,
                    ValueError,
                    UnicodeError,
                    json.JSONDecodeError,
                ):
                    return self._json(
                        HTTPStatus.BAD_REQUEST, {"error": "invalid_harness_request"}
                    )
                except OSError:
                    return self._json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {"error": "harness_persistence_unavailable"},
                    )
                except RuntimeError:
                    return self._json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {"error": "harness_runtime_failure"},
                    )
            if _is_tts_proxy_route(path):
                return self._proxy_tts("POST")
            if path in {
                "/api/project/current",
                "/api/project/save",
                "/api/project/load",
                "/api/project/delete",
            }:
                if vme_runtime is None:
                    return self._json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "VME project domain is not enabled"},
                    )
                try:
                    payload = self._request_vme_object()
                    if path == "/api/project/current":
                        project = payload.get("project")
                        if not isinstance(project, Mapping):
                            raise ValueError("project is required")
                        raw_token = payload.get("expected_change_token")
                        if raw_token is not None and not isinstance(raw_token, str):
                            raise ValueError("expected_change_token must be text")
                        result = vme_runtime.save_current(
                            project,
                            expected_change_token=raw_token,
                        )
                    elif path == "/api/project/save":
                        project = payload.get("project")
                        if not isinstance(project, Mapping):
                            raise ValueError("project is required")
                        name = payload.get("name", project.get("name"))
                        if not isinstance(name, str):
                            raise ValueError("name is required")
                        revision = payload.get("expected_revision")
                        if revision is not None and (
                            isinstance(revision, bool) or not isinstance(revision, int)
                        ):
                            raise ValueError("expected_revision must be an integer")
                        result = vme_runtime.save_named(
                            project,
                            name=name,
                            expected_revision=revision,
                        )
                    elif path == "/api/project/load":
                        name = payload.get("name")
                        if not isinstance(name, str):
                            raise ValueError("name is required")
                        result = vme_runtime.load_named(name)
                    else:
                        name = payload.get("name")
                        revision = payload.get("expected_revision")
                        confirmed = payload.get("confirm")
                        if not isinstance(name, str):
                            raise ValueError("name is required")
                        if isinstance(revision, bool) or not isinstance(revision, int):
                            raise ValueError("expected_revision is required")
                        if not isinstance(confirmed, bool):
                            raise ValueError("confirm must be boolean")
                        result = vme_runtime.delete_named(
                            name=name,
                            expected_revision=revision,
                            confirmed=confirmed,
                        )
                    return self._vme_json(HTTPStatus.OK, result)
                except VmeProjectConflictError as exc:
                    response: dict[str, object] = {
                        "error": "project_conflict",
                        "current_revision": exc.current_revision,
                    }
                    if exc.current_change_token is not None:
                        response["current_change_token"] = exc.current_change_token
                    return self._vme_json(HTTPStatus.CONFLICT, response)
                except FileNotFoundError:
                    return self._vme_json(
                        HTTPStatus.NOT_FOUND, {"error": "project_not_found"}
                    )
                except (
                    BoundedJsonError,
                    TypeError,
                    ValueError,
                    UnicodeError,
                    json.JSONDecodeError,
                ):
                    return self._vme_json(
                        HTTPStatus.BAD_REQUEST, {"error": "invalid_project_request"}
                    )
                except OSError:
                    return self._vme_json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {"error": "project_persistence_unavailable"},
                    )
            if path in {
                "/api/minimax_music3/load",
                "/api/minimax_music3/generate",
                "/api/minimax_music3/unload",
            }:
                if omni_runtime is None:
                    return self._json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "Omni engine is not enabled"},
                    )
                try:
                    payload = self._request_object()
                    if path.endswith("/load"):
                        result = omni_runtime.minimax_load(payload)
                    elif path.endswith("/generate"):
                        result = omni_runtime.minimax_generate(payload)
                    else:
                        if payload:
                            raise ValueError("unload request must be empty")
                        result = omni_runtime.minimax_unload()
                    return self._json(HTTPStatus.OK, result)
                except FileNotFoundError:
                    return self._json(
                        HTTPStatus.NOT_FOUND, {"error": "managed content not found"}
                    )
                except (TypeError, ValueError, UnicodeError, json.JSONDecodeError):
                    return self._json(
                        HTTPStatus.BAD_REQUEST, {"error": "invalid Omni request"}
                    )
                except RuntimeError:
                    return self._json(
                        HTTPStatus.CONFLICT, {"error": "Omni request rejected"}
                    )
            if path != "/api/update":
                return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            if not allow_projection_updates:
                return self._json(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    {"error": "read-only ingress"},
                )
            try:
                size = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                size = -1
            if size < 0 or size > MAX_REQUEST_BYTES:
                return self._json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"error": "request too large"},
                )
            try:
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError("incomplete request")
                payload = json.loads(raw.decode("utf-8"))
                if not isinstance(payload, Mapping):
                    raise ValueError("update must be an object")
                return self._json(HTTPStatus.OK, store.update(payload))
            except ProjectionEventRejected as exc:
                return self._json(
                    HTTPStatus.CONFLICT,
                    {"error": exc.status, "reason": exc.reason},
                )
            except (TypeError, ValueError, UnicodeError, json.JSONDecodeError):
                return self._json(
                    HTTPStatus.BAD_REQUEST, {"error": "invalid update"}
                )

        def do_HEAD(self) -> None:
            return self._json(
                HTTPStatus.METHOD_NOT_ALLOWED,
                {"error": "method not allowed"},
                write_body=False,
            )

        def _method_not_allowed(self) -> None:
            return self._json(
                HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method not allowed"}
            )

        def do_PUT(self) -> None:
            if not _request_target_within_limits(self.path):
                return self._json(
                    HTTPStatus.REQUEST_URI_TOO_LONG, {"error": "path too long"}
                )
            parsed_path = urlsplit(self.path)
            path = parsed_path.path
            if path.startswith("/v1/"):
                return self._method_not_allowed()
            if path.startswith(FIRST_PARTY_UI_SERVICE_PREFIX):
                return self._ui_api("PUT", parsed_path)
            if path.startswith("/api/v"):
                return self._remote_api("PUT", parsed_path)
            if not legacy_projection_enabled:
                return self._method_not_allowed()
            if not self._allow_legacy_request(mutation=True):
                return None
            if _is_tts_proxy_route(path):
                return self._proxy_tts("PUT")
            return self._method_not_allowed()

        def do_DELETE(self) -> None:
            if not _request_target_within_limits(self.path):
                return self._json(
                    HTTPStatus.REQUEST_URI_TOO_LONG, {"error": "path too long"}
                )
            parsed_path = urlsplit(self.path)
            path = parsed_path.path
            if path.startswith("/v1/"):
                return self._method_not_allowed()
            if path == FIRST_PARTY_UI_SESSION_PATH:
                return self._ui_session("DELETE", parsed_path)
            if path.startswith(FIRST_PARTY_UI_SERVICE_PREFIX):
                return self._ui_api("DELETE", parsed_path)
            if path.startswith("/api/v"):
                return self._remote_api("DELETE", parsed_path)
            if not legacy_projection_enabled:
                return self._method_not_allowed()
            if not self._allow_legacy_request(mutation=True):
                return None
            if _is_tts_proxy_route(path):
                return self._proxy_tts("DELETE")
            return self._method_not_allowed()

        def do_PATCH(self) -> None:
            if not _request_target_within_limits(self.path):
                return self._json(
                    HTTPStatus.REQUEST_URI_TOO_LONG, {"error": "path too long"}
                )
            parsed_path = urlsplit(self.path)
            if parsed_path.path.startswith("/v1/"):
                return self._method_not_allowed()
            if parsed_path.path.startswith(FIRST_PARTY_UI_SERVICE_PREFIX):
                return self._ui_api("PATCH", parsed_path)
            if parsed_path.path.startswith("/api/v"):
                return self._remote_api("PATCH", parsed_path)
            return self._method_not_allowed()

    close_callback_items: list[Callable[[], None]] = []
    if ui_session_authority is not None:
        close_callback_items.append(
            lambda: ui_session_authority.revoke_all(reason="server_close")
        )
    if remote_ingress_authority is not None:
        close_callback_items.append(
            remote_ingress_authority.cancel_active_requests
        )
    server = _BoundedThreadingHTTPServer(
        (host, port),
        Handler,
        tls_context=tls_context,
        close_callbacks=tuple(close_callback_items),
    )
    if ui_session_authority is not None and resolved_application_services is not None:
        bound_host, bound_port = server.server_address[:2]
        scheme = "https" if tls_context is not None else "http"
        formatted_bound = (
            f"[{bound_host}]"
            if ":" in bound_host and not bound_host.startswith("[")
            else bound_host
        )
        origin_aliases = (
            (f"{scheme}://localhost:{bound_port}",)
            if bound_host in {"127.0.0.1", "::1"}
            else ()
        )
        ui_adapter = FirstPartyUiHttpAdapter(
            resolved_application_services,
            ui_session_authority,
            f"{scheme}://{formatted_bound}:{bound_port}",
            origin_aliases=origin_aliases,
        )
        server.first_party_ui_session_authority = ui_session_authority
    return server


def _retained_source_notice(retained: Any) -> str | None:
    if not isinstance(retained, Mapping):
        return None
    refusal = retained.get("startup_refusal")
    if isinstance(refusal, str) and re.fullmatch(r"[ -~]{1,1024}", refusal):
        return refusal
    if retained.get("checkout_conflict") is not True:
        return None
    rows = retained.get("retained_differences", [])
    if not isinstance(rows, list) or len(rows) > 128 or any(not isinstance(row, dict) for row in rows):
        rows = []
    unchecked = sum(isinstance(row.get("reason"), str) and row["reason"].startswith("not compared:") for row in rows)
    count = len(rows) - unchecked
    qualifier = ""
    if "uncompared_total" in retained:
        total = retained.get("retained_total", count)
        if type(total) is int and count <= total <= 60000:
            count = total
        value = retained.get("uncompared_total", unchecked)
        if type(value) is int and 0 <= value <= 60000:
            unchecked = value
    elif retained.get("truncated"):
        qualifier = "At least "
    if count:
        noun, verb, applied = ("file", "differs", "was") if count == 1 else ("files", "differ", "were")
        message = f"{qualifier}{count} {noun} in your Agent Rocko folder {verb} from the installed app and {applied} not applied."
    else:
        message = "The folder changes conflict with the installed app and were not applied."
    message += " Details: guardian-state/application-source/retained-differences.json and retained-details.json."
    if unchecked:
        noun, verb = ("file", "was") if unchecked == 1 else ("files", "were")
        message += f" {unchecked} large optional {noun} {verb} not checked."
    if retained.get("installed_copy_archive") == "retained-installed-source.zip":
        message += " Exact installed copies for merging are in retained-installed-source.zip in that folder."
    return message


def make_server_from_checkpoint(
    checkpoint_path: str | Path,
    host: str = DEFAULT_AGENT_ROCKO_HOST,
    port: int = DEFAULT_AGENT_ROCKO_PORT,
    *,
    ui_owner_principal_id: str | None = None,
    allow_projection_updates: bool = False,
    shutdown_callback: Callable[[], None] | None = None,
    tts_runtime: _TtsRuntime | None = None,
    omni_runtime: _OmniRuntime | None = None,
    vme_runtime: _VmeRuntime | None = None,
    harness_runtime: _HarnessRuntime | None = None,
    harness_repository_root: str | Path | None = None,
    build_id: str | None = None,
    instance_id: str | None = None,
    application_services: ApplicationServiceRegistry | None = None,
    artifact_store: ProductArtifactStore | None = None,
    remote_ingress_authority: RemoteIngressAuthority | None = None,
    remote_ingress_policy: RemoteIngressBindPolicy | None = None,
    ui_session_audit_sink: Callable[[Mapping[str, Any]], None] | None = None,
    tls_context: ssl.SSLContext | None = None,
    connector_oauth_callback: Callable[[str, str, str], bool] | None = None,
    rocko_apps_host: Any | None = None,
) -> ThreadingHTTPServer:
    """Reconstruct the authoritative repository snapshot before serving it."""

    operation = RepositoryVerticalSliceOperation.reconstruct(checkpoint_path)
    return make_server(
        operation,
        host=host,
        port=port,
        ui_owner_principal_id=ui_owner_principal_id,
        allow_projection_updates=allow_projection_updates,
        shutdown_callback=shutdown_callback,
        tts_runtime=tts_runtime,
        omni_runtime=omni_runtime,
        vme_runtime=vme_runtime,
        harness_runtime=harness_runtime,
        harness_repository_root=harness_repository_root,
        build_id=build_id,
        instance_id=instance_id,
        application_services=application_services,
        artifact_store=artifact_store,
        remote_ingress_authority=remote_ingress_authority,
        remote_ingress_policy=remote_ingress_policy,
        ui_session_audit_sink=ui_session_audit_sink,
        tls_context=tls_context,
        connector_oauth_callback=connector_oauth_callback,
        rocko_apps_host=rocko_apps_host,
    )


ServedUIServer = make_server

__all__ = [
    "INGRESS_CONNECTION_TIMEOUT_SECONDS",
    "INGRESS_REQUEST_QUEUE_SIZE",
    "LEGACY_LOOPBACK_REQUEST_HEADER",
    "MAX_EVENT_BYTES",
    "MAX_EVENTS",
    "MAX_INGRESS_HANDLER_THREADS",
    "MAX_REQUEST_BYTES",
    "MAX_RESPONSE_BYTES",
    "MAX_VME_PROJECT_RESPONSE_BYTES",
    "ProjectionEventRejected",
    "ServedUIServer",
    "make_server",
    "make_server_from_checkpoint",
    "project_connection",
]
