"""Manager model declarations feed existing reviewed Hub acquisition, never pip or Manager execution."""
from __future__ import annotations

import hashlib
import json
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from .comfy_extension_catalog import (
    ComfyCatalogError, ComfyExtensionCatalog, MAX_ENTRIES, _decode, _text, _utf16_prefix,
)
from .comfy_model_bindings import COMFY_MODEL_CATEGORIES, COMFY_MODEL_EXTENSIONS
from .comfy_templates import model_source_hint
from .model_hub import _filename


def _snapshot(raw, *, check_active):
    document = _decode(raw)
    entries = document.get('models') if isinstance(document, dict) else None
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise ComfyCatalogError('Model catalog structure or entry count is invalid')
    rows = {}
    skipped = 0
    for item in entries:
        check_active()
        if not isinstance(item, dict):
            skipped += 1
            continue
        filename, destination, url = (item.get(key) for key in ('filename', 'save_path', 'url'))
        if (not isinstance(filename, str) or not 1 <= len(filename) <= 255
                or filename in {'.', '..'} or any(c in filename for c in '/\\:<>|?*"')
                or any(ord(c) < 32 or ord(c) == 127 for c in filename) or filename.endswith((' ', '.'))
                or not isinstance(destination, str) or not 1 <= len(destination) <= 512
                or not isinstance(url, str) or not 1 <= len(url) <= 4096 or any(ord(c) <= 32 or ord(c) == 127 for c in url)):
            skipped += 1
            continue
        parts = destination.replace('\\', '/').split('/')
        try:
            parsed = urlsplit(url)
            valid_url = parsed.scheme == 'https' and parsed.hostname and parsed.port in {None, 443} and not parsed.username and not parsed.password and not parsed.fragment
        except ValueError:
            valid_url = False
        if not valid_url or any(part in {'', '.', '..'} or ':' in part or any(ord(c) < 32 for c in part) for part in parts):
            skipped += 1
            continue
        category = {'clip': 'text_encoders', 'unet': 'diffusion_models'}.get(parts[0], parts[0])
        reason = ('This category needs manual loader review.' if category not in COMFY_MODEL_CATEGORIES
                  else 'Archive or file format needs a separate supported importer.' if PurePosixPath(filename).suffix.lower() not in COMFY_MODEL_EXTENSIONS else None)
        try:
            _filename(filename)
        except (TypeError, ValueError):
            reason = 'This filename is not supported by the model importer.'
        hint = model_source_hint({'filename':filename, 'save_path':category, 'url':url}) if reason is None else None
        source = ({'kind':'huggingface', **{k:hint[k] for k in ('repository_id','filename','revision')}} if hint else
                  {'kind':'direct_url','url':url,'filename':filename}) if reason is None else None
        row = {'name':_text(item.get('name'),240) or filename,'filename':filename,
               'category':category,'save_path':destination,'url':url,'base':_text(item.get('base'),120),
               'description':_text(item.get('description'),600),'size_hint':_text(item.get('size'),64),
               'review_source':source,'unsupported_reason':reason}
        key = hashlib.sha256(json.dumps(row, sort_keys=True, separators=(',',':')).encode()).hexdigest()
        rows[key] = {'catalog_key':key, **row}
    if not rows:
        raise ComfyCatalogError('Model catalog contains no safe model declarations')
    return {'revision':hashlib.sha256(raw).hexdigest(), 'rows':rows, 'skipped_entries':skipped,
            'source_sha256':{'model-list.json':hashlib.sha256(raw).hexdigest()}}


class ComfyModelCatalog(ComfyExtensionCatalog):
    """Reuse the existing bounded cache, refresh exclusion and failure cooldown."""
    files = ('model-list.json',)
    decode = staticmethod(_snapshot)
    label = 'Model'

    def search(self, query, *, category=None, refresh=False, limit=20, offset=0, check_active=lambda:None):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 256:
            raise ComfyCatalogError('Enter a model name, up to 256 characters')
        if category is not None and category not in COMFY_MODEL_CATEGORIES:
            raise ComfyCatalogError('Choose a supported model category')
        if (not isinstance(refresh,bool) or type(limit) is not int or not 1 <= limit <= 50
                or type(offset) is not int or not 0 <= offset <= MAX_ENTRIES):
            raise ComfyCatalogError('Model search bounds are invalid')
        value, stale, warning = self._current(refresh=refresh, check_active=check_active)
        needle = query.strip().casefold()
        matches = []
        for row in value['rows'].values():
            check_active()
            if (category is None or row['category'] == category) and any(needle in row[key].casefold() for key in ('name','filename','description','base','save_path')):
                matches.append(row)
        matches.sort(key=lambda row:(row['name'].casefold(),row['catalog_key']))
        page = [
            {**row, 'name': _utf16_prefix(row['name'], 240),
             'description': _utf16_prefix(row['description'], 600),
             'review_source': dict(row['review_source']) if row['review_source'] else None}
            for row in matches[offset:offset+limit]
        ]
        return {'query':query,'category':category,'catalog_revision':value['revision'],'source_sha256':dict(value['source_sha256']),
                'stale':stale,'warning':warning,'skipped_entries':value['skipped_entries'],
                'total_matches':len(matches),'entries':page,'offset':offset,'has_more':offset+len(page)<len(matches),
                'effects':{'downloads_files':False,'binds_models':False}}
