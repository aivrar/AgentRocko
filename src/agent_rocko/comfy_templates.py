"""Bounded discovery of installed Comfy templates and declared model sources.

Reads distribution manifests, never imports template packages or executes graph
code. UI-format templates remain inspection-only; API graphs use normal analysis.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
from pathlib import Path, PurePosixPath
import re
import threading
import time
from urllib.parse import unquote, urlsplit

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .comfy_api import (
    MAX_COMFY_WORKFLOW_BYTES, _finite_json_bytes, _validate_json_shape,
    validate_comfy_api_workflow, ComfyWorkflowValidationError,
)
from .comfy_model_bindings import COMFY_MODEL_CATEGORIES
from .model_hub import _filename, _repository, hub_revision_ref

MAX_TEMPLATES = 4096
MAX_MANIFEST_FILES = 100_000
MAX_MODEL_HINTS = 512
_PACKAGE = re.compile(r'^comfyui-(?:workflow-templates|subgraph-blueprints)(?:-[a-z0-9]+)*$')


def model_source_hint(raw):
    """A declaration is a review hint, never an authenticated model identity."""
    if not isinstance(raw, dict):
        return None
    category = raw.get('directory', raw.get('save_path', ''))
    try:
        category = str(category).replace('\\', '/').split('/')[0]
        if category not in COMFY_MODEL_CATEGORIES:
            return None
        name = _filename(raw.get('filename') or raw.get('name'))
        url = raw.get('url')
        if not isinstance(url, str) or len(url) > 4096:
            return None
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.netloc != 'huggingface.co' or parsed.query or parsed.fragment:
            return None
        parts = parsed.path.strip('/').split('/')
        if len(parts) < 5 or parts[2] not in {'resolve', 'blob'}:
            return None
        repository = _repository('/'.join(unquote(p) for p in parts[:2]))
        revision = hub_revision_ref(unquote(parts[3]))
        filename = _filename('/'.join(unquote(p) for p in parts[4:]))
        if PurePosixPath(filename).name != PurePosixPath(name).name:
            return None
    except (TypeError, ValueError):
        return None
    return {'category': category, 'name': name, 'repository_id': repository,
            'revision': revision, 'filename': filename}


def declared_models(document):
    _validate_json_shape(document)
    pending, models, seen = [document], [], set()
    rejected = 0
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if isinstance(item.get('models'), list):
                for raw in item['models']:
                    hint = model_source_hint(raw)
                    if hint is None:
                        rejected += 1
                        continue
                    identity = json.dumps(hint, sort_keys=True)
                    if identity not in seen:
                        if len(models) >= MAX_MODEL_HINTS:
                            raise ValueError('Template exceeds its model declaration bound')
                        seen.add(identity)
                        models.append(hint)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return sorted(models, key=lambda row: (row['category'], row['name'], row['repository_id'])), rejected


class ComfyTemplateCatalog:
    def __init__(self, source_root: Path, *, distributions=importlib.metadata.distributions):
        self.source_root = Path(source_root).absolute()
        self._distributions = distributions
        self._lock = threading.Lock()
        self._expires = 0.0
        self._entries = {}
        self._skipped = 0

    @staticmethod
    def _safe_path(root, path):
        root, path = Path(root).absolute(), Path(path).absolute()
        if root.resolve() != root or path.resolve() != path or not path.is_relative_to(root):
            raise ValueError('Template location is not a managed regular path')
        if not path.is_file():
            raise ValueError('Template file is unavailable')
        return path

    def _inventory(self):
        with self._lock:
            if time.monotonic() < self._expires:
                return self._entries
            entries, scanned = {}, 0
            skipped = 0

            def add(source, root, path, package='', version=''):
                nonlocal skipped
                try:
                    path = self._safe_path(root, path)
                except (ValueError, OSError):
                    skipped += 1
                    return
                relative = path.relative_to(root).as_posix()
                if len(relative) > 1024 or len(package) > 256 or len(version) > 128:
                    raise ValueError('Template identity exceeds its bound')
                identity = hashlib.sha256(json.dumps([source, package, version, relative], separators=(',', ':')).encode()).hexdigest()
                if len(entries) >= MAX_TEMPLATES and identity not in entries:
                    raise ValueError('Installed template inventory exceeds its bound')
                entries[identity] = ({'template_id': identity, 'name': path.stem,
                                      'source': source, 'package': package, 'version': version}, root, path)

            root = self.source_root / 'blueprints'
            if root.exists():
                if root.resolve() != root:
                    raise ValueError('Blueprint root is not a managed directory')
                # Bundled blueprint names are flat. Do not recursively scan user trees.
                for path in root.iterdir():
                    scanned += 1
                    if scanned > MAX_MANIFEST_FILES:
                        raise ValueError('Template file inventory exceeds its bound')
                    if path.suffix.lower() == '.json':
                        add('blueprint', root, path)
            for count, dist in enumerate(self._distributions()):
                if count >= 2048:
                    raise ValueError('Installed distribution inventory exceeds its bound')
                package = re.sub(r'[-_.]+', '-', str(dist.metadata.get('Name', ''))).lower()
                if not _PACKAGE.fullmatch(package):
                    continue
                root = Path(dist.locate_file('')).absolute()
                for relative in dist.files or ():
                    scanned += 1
                    if scanned > MAX_MANIFEST_FILES:
                        raise ValueError('Template file inventory exceeds its bound')
                    parts = PurePosixPath(str(relative)).parts
                    if str(relative).endswith('.json') and {'templates', 'blueprints'} & set(parts):
                        add('package', root, Path(dist.locate_file(relative)), package, str(dist.version))
            self._entries, self._expires, self._skipped = entries, time.monotonic() + 30, skipped
            return entries

    def list(self, *, query='', after=None, limit=100):
        if not isinstance(query, str) or len(query) > 160 or any(ord(c) < 32 for c in query):
            raise ValueError('Template search is invalid')
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Template page limit is invalid')
        if after is not None and (not isinstance(after, str) or re.fullmatch('[a-f0-9]{64}', after) is None):
            raise ValueError('Template cursor is invalid')
        rows = [entry[0] for key, entry in sorted(self._inventory().items())
                if (after is None or key > after) and query.casefold() in (entry[0]['name'] + ' ' + entry[0]['package']).casefold()]
        page = rows[:limit]
        return {'templates': page, 'has_more': len(rows) > limit,
                'next_cursor': page[-1]['template_id'] if len(rows) > limit else None,
                'skipped_files': self._skipped, 'network_used': False, 'loads_weights': False}

    def get(self, template_id, *, include_document=False):
        if not isinstance(template_id, str) or re.fullmatch('[a-f0-9]{64}', template_id) is None:
            raise ValueError('Template identity is invalid')
        entry, root, path = self._inventory()[template_id]
        content = read_bounded_bytes(self._safe_path(root, path), max_bytes=MAX_COMFY_WORKFLOW_BYTES)
        document = loads_bounded_json(content, max_bytes=MAX_COMFY_WORKFLOW_BYTES)
        _validate_json_shape(document)
        _finite_json_bytes(document, maximum=MAX_COMFY_WORKFLOW_BYTES)
        models, rejected = declared_models(document)
        api_graph = False
        try:
            api_graph = validate_comfy_api_workflow(document).valid
        except (ComfyWorkflowValidationError, TypeError):
            pass
        if not api_graph:
            from .comfy_template_export import validate_ui_template
            validate_ui_template(document)
        result = {'template': entry, 'document_sha256': hashlib.sha256(content).hexdigest(),
                  'format': 'api' if api_graph else 'ui', 'models': models,
                  'unresolved_declarations': rejected, 'network_used': False,
                  'loads_weights': False}
        if include_document:
            result['document'] = document
        return result
