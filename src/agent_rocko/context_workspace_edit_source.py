"""Select exact historical source for a recorded edit, without reading files."""
import json

from .context_workspace_file import workspace_file_observation


_WRITES = frozenset({
    'application_workspaces_write_file', 'application_workspaces_replace_text',
    'application_workspaces_append_text', 'application_workspaces_create_file',
})


def affected_workspace_source(rows, base_count):
    """Return one older read for the last recognized successful copy write.

    The returned body is explicitly historical. A later read of that same copy
    and path suppresses this preference; ordinary fresh-result retention owns it.
    No source is reconstructed from patches or presented as current content.
    """
    reads = []
    latest_write = None
    for start in range(base_count, len(rows)):
        assistant = rows[start]
        if assistant.get('role') != 'assistant':
            continue
        for index, call in enumerate(assistant.get('tool_calls', ()), start + 1):
            if index >= len(rows):
                return None
            try:
                result = rows[index]
                if result['role'] != 'tool' or result['tool_call_id'] != call['id']:
                    return None
                name = call['function']['name']
                payload = json.loads(result['content'])
                if not isinstance(payload, dict) or payload.get('status') != 'succeeded':
                    continue
                wrapper = payload.get('result')
                args = json.loads(call['function']['arguments'])
                if not isinstance(args, dict):
                    continue
                if name == 'application_workspaces_file':
                    observed = workspace_file_observation(wrapper)
                    if observed is not None:
                        text, identity = observed
                        if all(identity[key] == args.get(key) for key in ('experiment_id', 'path')):
                            reads.append((index, call['id'], text, identity))
                    continue
                if name == 'application_workspaces_delete_file':
                    latest_write = None
                    continue
                if name not in _WRITES:
                    continue
                # A later unqualified effect cannot leave an older write selected.
                latest_write = None
                if not isinstance(wrapper, dict):
                    continue
                if (wrapper.get('ok') is not True or wrapper.get('status') != 200
                        or wrapper.get('capability_id') != 'workspaces.manage'):
                    continue
                body = wrapper.get('result')
                if not isinstance(body, dict):
                    continue
                digest = body.get('sha256')
                if (type(body.get('schema_version')) is not int or body['schema_version'] != 1
                        or body.get('deleted') is not False or body.get('source_modified') is not False
                        or not isinstance(digest, str) or len(digest) != 64
                        or any(c not in '0123456789abcdef' for c in digest)
                        or any(not isinstance(body.get(key), str) or not 1 <= len(body[key]) <= 1024
                               or body[key] != args.get(key) for key in ('experiment_id', 'path'))):
                    continue
                latest_write = (index, call['id'], body)
            except (KeyError, TypeError, ValueError):
                continue
    if latest_write is None:
        return None
    write_index, write_call, write = latest_write
    matching = [read for read in reads if all(read[3][key] == write[key] for key in ('experiment_id', 'path'))]
    if not matching or matching[-1][0] > write_index:
        return None
    _, read_call, text, identity = matching[-1]
    return read_call, {
        **identity, 'content': text, 'instruction_authority': False,
        'source_state': 'historical_read_before_later_edits',
        'later_saved_write': {'tool_call_id': write_call, 'sha256': write['sha256']},
        'notice': ('Historical exact read, not current file content. Later edit receipts remain separate; '
                   'obtain current content and hash before replacement.'),
    }
