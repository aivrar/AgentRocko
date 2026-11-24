"""Exact text views of saved workspace reads; never a filesystem read."""
from __future__ import annotations

import hashlib
import json


def workspace_file_observation(wrapper):
    """Recognize the successful typed workspace-file result, conservatively."""
    if (not isinstance(wrapper, dict) or wrapper.get('ok') is not True
            or wrapper.get('status') != 200 or wrapper.get('capability_id') != 'workspaces.read'):
        return None
    body = wrapper.get('result')
    if not isinstance(body, dict):
        return None
    text, digest = body.get('content'), body.get('sha256')
    if (body.get('exists') is not True or body.get('schema_version') != 1
            or not isinstance(text, str) or len(text.encode('utf8')) > 65536
            or not isinstance(digest, str) or len(digest) != 64
            or any(c not in '0123456789abcdef' for c in digest)
            or any(not isinstance(body.get(k), str) or not 1 <= len(body[k]) <= 1024
                   for k in ('experiment_id', 'path'))
            or type(body.get('full_content')) is not bool
            or type(body.get('start_line')) is not int or body['start_line'] < 1
            or type(body.get('total_lines')) is not int or body['total_lines'] < 0
            or type(body.get('size_bytes')) is not int or body['size_bytes'] < 0):
        return None
    raw = text.encode('utf8')
    content_sha = hashlib.sha256(raw).hexdigest()
    if body['full_content'] and (digest != content_sha or body['size_bytes'] != len(raw)):
        return None
    return text, {
        **{key: body[key] for key in ('experiment_id', 'path', 'sha256', 'start_line', 'total_lines', 'full_content')},
        'content_sha256': content_sha, 'archive_view': 'file_content',
    }


def archived_workspace_file(row):
    """Decode only a verified complete exchange of the known file-read tool."""
    try:
        exchange = json.loads(row['content'])
        call, result = exchange['tool_call'], exchange['tool_result']
        if (call['function']['name'] != 'application_workspaces_file'
                or call['id'] != row['tool_call_id'] or result['tool_call_id'] != call['id']):
            return None
        payload = json.loads(result['content'])
        if payload.get('status') != 'succeeded':
            return None
        return workspace_file_observation(payload.get('result'))
    except (KeyError, TypeError, ValueError):
        return None
