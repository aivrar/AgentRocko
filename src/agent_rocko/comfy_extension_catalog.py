"""Bounded read-only Manager registry discovery; registry claims are not trust.

No extension is imported or installed by searching. The snapshot identity covers
both the repository list and the node mapping, unlike a title-only identifier.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import ssl
import threading
import time
from urllib.parse import urlsplit

from .model_hub_download_worker import DownloadRejected, _PinnedHttpsConnection, _public_https_url
from .log_failure_note import note_failure

BASE = 'https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main/'
FILES = ('custom-node-list.json', 'extension-node-map.json')
MAX_BYTES = 16 * 1024 * 1024
MAX_ENTRIES = 12_000
MAX_NODE_NAMES = 200_000
TTL_SECONDS = 6 * 3600
FETCH_SECONDS = 25


class ComfyCatalogError(ValueError):
    """Registry discovery could not produce the requested bounded snapshot."""


def _fetch(filename, *, check_active, deadline):
    # Fixed public source, no credentials, proxy, arbitrary URL or redirects.
    url = BASE + filename
    host = urlsplit(url).hostname
    check_active()
    addresses = _public_https_url(url)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ComfyCatalogError('Extension catalog fetch timed out')
    connection = _PinnedHttpsConnection(host, public_addresses=addresses,
        context=ssl.create_default_context(), timeout=min(8.0, remaining / (len(addresses) + 1)))
    try:
        connection.request('GET', urlsplit(url).path, headers={
            'Accept': 'application/json', 'Accept-Encoding': 'identity',
            'User-Agent': 'AgentRocko/0.1 extension-catalog', 'Connection': 'close'})
        response = connection.getresponse()
        if response.status != 200 or response.getheader('Content-Encoding') not in (None, '', 'identity'):
            raise ComfyCatalogError('Extension catalog source is unavailable')
        length = response.getheader('Content-Length')
        if length is not None and (not length.isdecimal() or int(length) > MAX_BYTES):
            raise ComfyCatalogError('Extension catalog exceeds its byte limit')
        data = bytearray()
        while True:
            check_active()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ComfyCatalogError('Extension catalog fetch timed out')
            if connection.sock is not None:
                connection.sock.settimeout(min(8.0, remaining))
            chunk = response.read1(min(64 * 1024, MAX_BYTES + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ComfyCatalogError('Extension catalog exceeds its byte limit')
        return bytes(data)
    finally:
        connection.close()


def _text(value, maximum):
    return value[:maximum] if isinstance(value, str) else ''


def _utf16_prefix(value, maximum):
    units = 0
    for index, character in enumerate(value):
        units += 2 if ord(character) > 0xFFFF else 1
        if units > maximum:
            return value[:index]
    return value


def _repository(value):
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'https://github\.com/([A-Za-z0-9_.-]{1,100})/([A-Za-z0-9_.-]{1,104})/?', value.strip())
    if not match:
        return None
    owner, name = match.groups()
    name = name.removesuffix('.git')
    if owner in {'.', '..'} or name in {'', '.', '..'}:
        return None
    return f'https://github.com/{owner}/{name}'


def _decode(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise ComfyCatalogError('Extension catalog exceeds its byte limit')
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ComfyCatalogError('Extension catalog is not valid JSON') from exc


def _snapshot(list_bytes, map_bytes, *, check_active):
    listing, mapping = _decode(list_bytes), _decode(map_bytes)
    entries = listing.get('custom_nodes') if isinstance(listing, dict) else None
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES or not isinstance(mapping, dict) or len(mapping) > MAX_ENTRIES:
        raise ComfyCatalogError('Extension catalog structure or entry count is invalid')
    mapped = {}
    count = 0
    for key, value in mapping.items():
        check_active()
        repository = _repository(key)
        if not repository or not isinstance(value, list) or not value or not isinstance(value[0], list):
            continue
        names = []
        for name in value[0]:
            count += 1
            if count > MAX_NODE_NAMES:
                raise ComfyCatalogError('Extension catalog exceeds its node-name limit')
            if isinstance(name, str) and 0 < len(name) <= 240 and not any(ord(c) < 32 for c in name):
                names.append(name)
        if names:
            bucket = mapped.setdefault(repository.casefold(), {})
            for name in names:
                bucket.setdefault(name, None)
    rows = {}
    skipped = 0
    projected_names = 0
    for entry in entries:
        check_active()
        if not isinstance(entry, dict):
            skipped += 1
            continue
        files = entry.get('files', [])
        if not isinstance(files, list) or len(files) > 64:
            skipped += 1
            continue
        repository = _repository(files[0] if isinstance(files, list) and files else entry.get('reference'))
        if repository is None:
            skipped += 1
            continue
        key = hashlib.sha256(repository.casefold().encode()).hexdigest()
        if key in rows:
            skipped += 1
            continue
        aliases = dict.fromkeys(candidate.casefold() for item in [*files, entry.get('reference'), repository]
                                if (candidate := _repository(item)))
        names = tuple(dict.fromkeys(name for alias in aliases for name in mapped.get(alias, ())))
        projected_names += len(names)
        if projected_names > MAX_NODE_NAMES:
            raise ComfyCatalogError('Extension catalog exceeds its projected node-name limit')
        rows[key] = {
            'catalog_key': key, 'id': _text(entry.get('id'), 200),
            'title': _text(entry.get('title'), 240) or repository.rsplit('/', 1)[-1],
            'author': _text(entry.get('author'), 240), 'description': _text(entry.get('description'), 600),
            'repository': repository, 'install_type': _text(entry.get('install_type'), 64),
            'provided_nodes': names, 'provided_node_count': len(names),
        }
    if not rows:
        raise ComfyCatalogError('Extension catalog contains no supported repository records')
    digests = {name: hashlib.sha256(data).hexdigest() for name, data in zip(FILES, (list_bytes, map_bytes))}
    revision = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    return {'revision': revision, 'rows': rows, 'source_sha256': digests, 'skipped_entries': skipped}


class ComfyExtensionCatalog:
    """One bounded snapshot, lazy single-flight refresh and explicit stale state."""
    files = FILES
    decode = staticmethod(_snapshot)
    label = 'Extension'
    def __init__(self, *, fetch=_fetch, clock=time.monotonic):
        self._fetch = fetch
        self._clock = clock
        self._value = None
        self._fetched_at = 0.0
        self._retry_at = 0.0
        self._error = None
        self._lock = threading.Lock()

    def _current(self, *, refresh, check_active):
        check_active()
        now = self._clock()
        value = self._value
        if value is not None and not refresh and self._error is None and now - self._fetched_at < TTL_SECONDS:
            return value, False, None
        if now < self._retry_at or not self._lock.acquire(blocking=False):
            if value is not None:
                return value, True, self._error or 'Catalog refresh in progress'
            raise ComfyCatalogError(self._error or 'Catalog refresh in progress; try again shortly')
        try:
            deadline = time.monotonic() + FETCH_SECONDS
            raw = [self._fetch(name, check_active=check_active, deadline=deadline) for name in self.files]
            value = self.decode(*raw, check_active=check_active)
            check_active()
            self._value = value
            self._fetched_at = self._clock()
            self._error = None
            self._retry_at = 0.0
            return value, False, None
        except (OSError, http.client.HTTPException, DownloadRejected, ComfyCatalogError) as exc:
            note_failure("comfy.catalog_refresh_failed",
                         "A Comfy registry catalog could not be refreshed; the last saved copy is shown, or the request is refused when there is none.",
                         component="comfy_extension_catalog", error=exc, code="comfy.catalog_refresh_failed",
                         catalog=self.label, had_saved_copy=self._value is not None)
            self._error = str(exc) if isinstance(exc, ComfyCatalogError) else self.label+' catalog could not be reached'
            self._retry_at = self._clock() + 30
            if self._value is None:
                raise ComfyCatalogError(self._error) from None
            return self._value, True, self._error
        finally:
            self._lock.release()

    def search(self, query, *, node_class=None, refresh=False, limit=20, check_active=lambda: None):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 256:
            raise ComfyCatalogError('Enter an extension or node name, up to 256 characters')
        if node_class is not None and (not isinstance(node_class, str) or not 1 <= len(node_class) <= 240):
            raise ComfyCatalogError('Node class is invalid')
        if not isinstance(refresh, bool) or isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ComfyCatalogError('Extension search options are invalid')
        value, stale, warning = self._current(refresh=refresh, check_active=check_active)
        needle = query.strip().casefold()
        matches = []
        for row in value['rows'].values():
            check_active()
            declared = node_class is not None and node_class in row['provided_nodes']
            if node_class is not None:
                match = declared
            else:
                match = any(needle in row[field].casefold() for field in ('id', 'title', 'author', 'repository', 'description')) or any(needle in name.casefold() for name in row['provided_nodes'])
            if match:
                matches.append(row)
        matches.sort(key=lambda row: (row['title'].casefold(), row['catalog_key']))
        return {
            'catalog_revision': value['revision'], 'query': query, 'node_class': node_class,
            'stale': stale, 'warning': warning, 'total_matches': len(matches),
            'skipped_entries': value['skipped_entries'], 'source_sha256': dict(value['source_sha256']),
            'entries': [
                {**row,
                 'title': _utf16_prefix(row['title'], 240),
                 'description': _utf16_prefix(row['description'], 600),
                 'provided_nodes': [name for name in row['provided_nodes'][:50]
                                    if _utf16_prefix(name, 240) == name],
                 'declared_node_match': node_class is not None,
                 'installation_available': False}
                for row in matches[:limit]
            ],
            'has_more': len(matches) > limit, 'effects': {'installs_code': False, 'changes_dependencies': False},
        }
