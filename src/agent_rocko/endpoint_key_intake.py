"""User-initiated local chat intake; a model never receives or imports the key."""
import json
import re
import stat
from pathlib import Path

from .application_services import ApplicationServiceError
from .hosted_providers import hosted_providers, provider_preset, normalize_hosted_endpoint, provider_for_endpoint
from .hugging_face_access import require_local_ui

MAX_BYTES = 48 * 1024

# One explicit whitespace class, identical to ui/endpoint-key-intake.js. It
# deliberately excludes C0 separators such as U+001C-U+001F and NUL.
_WS = ' \t\n\v\f\r\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'
_W = '[' + _WS + ']'
_TRAIL = '.,;:!?)]}'
_CUE = re.compile(r'(?i)\b(?:endpoint|base' + _W + r'+URL|API' + _W + r'+URL)' + _W + r'*(?:(?:is|at)' + _W + r'+|[:=]' + _W + r'*)?(https?://[^' + _WS + r'`"\'<>]+)')
_COLON = re.compile(r'(?i)\bAPI' + _W + r'+key' + _W + r'*:' + _W + r'*([^' + _WS + r'`"\']+)')
_NEW = re.compile(r'(?i)\bAPI' + _W + r'+key(?:' + _W + r'*=' + _W + r'*|' + _W + r'+is' + _W + r'+|' + _W + r'+(?!is(?:' + _W + r'|[:=]|\Z))(?!=))'
                  r'(?![=:]|https?://)([!#-&(-_a-~]+)(?![^' + _WS + r'])')

def _new_secret(match):
    token = match[1].rstrip(_TRAIL)
    if len(token) < 12 or not re.search(r'[A-Za-z]', token) or not re.search(r'[0-9]', token):
        return None
    return token

def _custom_secrets(source):
    """Return the endpoint cue and every accepted custom-endpoint key candidate."""
    cue = _CUE.search(source)
    if cue is None:
        return None, []
    found = [m[1] for m in _COLON.finditer(source)]
    found += [token for token in map(_new_secret, _NEW.finditer(source)) if token is not None]
    return cue, found

def import_chat_keys(manager, context, prompt):
    try:
        require_local_ui(context)
    except ApplicationServiceError:
        raise ApplicationServiceError(
            'models.endpoints.local_ui_required',
            'Manage endpoint API keys in the local app.',
            status=403,
        ) from None
    # Also reject a forged local principal on mediated/recursive calls.
    if getattr(context, 'mediated_workload_id', None) is not None:
        raise ApplicationServiceError('models.endpoints.local_ui_required', 'Key intake is a direct user action.', status=403)
    if not isinstance(prompt, str) or not 0 < len(prompt.encode()) <= MAX_BYTES:
        raise ValueError('Connection message must be at most 48 KiB')
    file_source = None
    file_match = re.search(r'(?im)^\s*API keys file:\s*(.+?)\s*$', prompt)
    if file_match:
        path = Path(file_match[1].strip('"\'' )).expanduser()
        # Windows paths handed to the Linux portable runtime use its mounted drive.
        if path.drive == '' and re.match(r'^[A-Za-z]:\\', str(path)):
            raw = str(path)
            path = Path('/mnt') / raw[0].lower() / raw[3:].replace('\\', '/')
        if not path.is_absolute():
            raise ValueError('API keys file must be an existing absolute file up to 48 KiB')
        try:
            meta = path.lstat()
        except OSError:
            raise ValueError('API keys file must be an existing absolute file up to 48 KiB') from None
        if (stat.S_ISLNK(meta.st_mode)
                or (getattr(meta, 'st_file_attributes', 0) & 0x400)
                or not stat.S_ISREG(meta.st_mode)
                or meta.st_size > MAX_BYTES):
            raise ValueError('API keys file must be an existing absolute file up to 48 KiB')
        with path.open('rb') as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError('API keys file exceeds 48 KiB')
        file_source = data.decode('utf-8-sig')
    # SEC-05: Always scan inline prompt keys even when API keys file: is present.
    scan_sources = (file_source, prompt) if file_source is not None else (prompt,)
    variables, assignments, file_only_vars = {}, {}, set()
    for idx, text_source in enumerate(scan_sources):
        for match in re.finditer(r'(?m)^[^\S\r\n]*(?:export[^\S\r\n]+)?([A-Z][A-Z0-9_]*)[^\S\r\n]*=[^\S\r\n]*([^\r\n]+)', text_source):
            val = match[2].strip().strip('"\'')
            variables[match[1]] = val
            assignments.setdefault(match[1], []).append(val)
            if file_source is not None and idx == 0:
                file_only_vars.add((match[1], val))
    endpoint_match, custom_found = None, []
    for text_source in scan_sources:
        cue, found = _custom_secrets(text_source)
        if found:
            if endpoint_match is None:
                endpoint_match = cue
            custom_found.extend(found)
    if custom_found:
        # Fail closed: every candidate, including repeated ones, must be one secret.
        candidates = set(custom_found)
        for row in hosted_providers():
            candidates.update(v for v in assignments.get(row['key_variable'], ()) if v)
            candidates.update(m[1] for m in re.finditer(
                r'(?i)\b' + re.escape(row['provider_id']) + r'\s+(?:API\s+)?key\s*:\s*([^\s`"\']+)', prompt))
        if len(candidates) > 1:
            raise ValueError('Multiple different API keys found; send one custom endpoint key at a time')
    selected, unavailable, retired_inline_secrets = [], [], []
    for row in hosted_providers():
        provider_values = [v for v in assignments.get(row['key_variable'], ()) if v]
        inline_labeled = [
            m[1] for m in re.finditer(
                r'(?i)\b' + re.escape(row['provider_id']) + r'\s+(?:API\s+)?key\s*:\s*([^\s`"\']+)',
                prompt,
            )
        ]
        provider_values.extend(inline_labeled)
        distinct = list(dict.fromkeys(provider_values))
        if len(distinct) > 1:
            raise ValueError(
                f"Multiple different {row['provider_id']} API keys found; send one key per provider at a time"
            )
        secret = distinct[0] if distinct else None
        if secret and not row['available']:
            from_file_only = (
                file_source is not None
                and not inline_labeled
                and (row['key_variable'], secret) in file_only_vars
                and secret not in prompt
            )
            if not from_file_only:
                raise ValueError('GitHub Models has retired; its key cannot enable inference')
            unavailable.append({'provider_id': row['provider_id'], 'reason': 'Service retired; key not imported.'})
            retired_inline_secrets.append(secret)
            continue
        if not secret:
            continue
        if len(secret) < 12 or len(secret) > 16384 or any(ord(c) < 33 or ord(c) >= 127 for c in secret):
            raise ValueError('An API key must be nonempty single-line text')
        preset = provider_preset(row['provider_id'], account_id=variables.get('CLOUDFLARE_ACCOUNT_ID', ''))
        selected.append((preset, secret))
    # A new compatible service needs no code or provider-specific SDK. Users
    # explicitly identify its origin; intake never guesses where to send a key.
    custom = {
        name: next(
            (m for text_source in scan_sources
             if (m := re.search(r'(?im)^\s*' + name + r':\s*(.+?)\s*$', text_source)) is not None),
            None,
        )
        for name in ('Provider', 'Endpoint', 'API key')
    }
    # A single explicit endpoint cue and key label may also appear in ordinary
    # prose. Do not treat a documentation link elsewhere as a credential target.
    if endpoint_match and custom_found:
        from .provider_credentials import normalize_provider, _bounded_secret
        endpoint = normalize_hosted_endpoint(endpoint_match[1].rstrip('.,;'))
        provider = normalize_provider(custom['Provider'][1].strip() if custom['Provider'] else provider_for_endpoint(endpoint))
        secret = _bounded_secret(custom_found[0])
        selected = [(preset, value) for preset, value in selected if value != secret]
        selected.append(({'provider_id': provider, 'endpoint': endpoint, 'key_variable': 'CUSTOM_API_KEY'}, secret))
    if not selected:
        raise ValueError('No supported key found. Use PROVIDER_API_KEY=value, Groq API key: value, or API keys file: /absolute/path.env')
    if any(any(ord(char) < 33 or ord(char) >= 127 for char in secret) for _, secret in selected):
        raise ValueError('An API key must be single-line HTTP header text')
    # Exact retries reuse an equal saved key. A different user-supplied account
    # gets its own reference, preserving every existing connection and version.
    existing = {row['credential_ref']: row for row in manager.credentials.list()}
    planned = []
    for row, secret in selected:
        if any(old['provider_id'] == row['provider_id'] and value == secret and old['endpoint'] == row['endpoint']
               for old, value, _, _ in planned):
            continue
        reference = next((ref for ref, saved in existing.items()
            if saved['provider'] == row['provider_id'] and saved['base_url'] == row['endpoint']
            and manager.credentials.get_for_endpoint(ref, provider=row['provider_id'], base_url=row['endpoint']) == secret), None)
        prior = existing.get(reference)
        if reference is None:
            used = set(existing) | {ref for _, _, ref, _ in planned}
            reference = next((row['provider_id'] + ':chat' + ('' if number == 1 else str(number))
                for number in range(1, 129) if row['provider_id'] + ':chat' + ('' if number == 1 else str(number)) not in used), None)
            if reference is None or len(used) >= 128:
                raise ValueError('The saved key limit is reached; remove an unused account in Connections')
        planned.append((row, secret, reference, prior))
    # SEC-05: Build and size-validate the scrubbed prompt (including notice & unavailable) BEFORE any vault writes.
    result, cleaned = [], prompt
    for row, secret, reference, _prior in planned:
        cleaned = re.sub(r'(?m)^[^\S\r\n]*(?:export[^\S\r\n]+)?' + re.escape(row['key_variable']) + r'[^\S\r\n]*=[^\S\r\n]*[^\r\n]+',
                         row['provider_id'] + ' saved credential: ' + reference, cleaned)
        cleaned = re.sub(r'(?i)\b' + re.escape(row['provider_id']) + r'\s+(?:API\s+)?key\s*:\s*' + re.escape(secret),
                         row['provider_id'] + ' saved credential: ' + reference, cleaned)
        if row['key_variable'] == 'CUSTOM_API_KEY':
            def rewrite_new(match, secret=secret, reference=reference):
                token = _new_secret(match)
                return match[0] if token != secret else 'Saved credential: ' + reference + match[1][len(token):]
            cleaned = _COLON.sub(lambda m, secret=secret, reference=reference: 'Saved credential: ' + reference if m[1] == secret else m[0], cleaned)
            cleaned = _NEW.sub(rewrite_new, cleaned)
        cleaned = cleaned.replace(secret, '[saved API key]')
        result.append({'provider_id': row['provider_id'], 'endpoint': row['endpoint'], 'credential_ref': reference})
    for secret in retired_inline_secrets:
        cleaned = cleaned.replace(secret, '[unavailable API key]')
    if file_match:
        cleaned = cleaned.replace(file_match[0], 'API keys imported from the user-selected file.')
    notice = '\n\n[Connection intake: keys saved in the encrypted vault before model dispatch. Use these credential references, never ask for the key again: '
    cleaned += notice + json.dumps(result, separators=(',', ':')) + '. Check the connection with endpoints.check before saving it or claiming readiness. Use its verified model; on failure follow its diagnosis and official docs instead of guessing. Save only the connections requested and preserve the current main model unless asked. Account balance is unknown until verified.]'
    if unavailable:
        cleaned += '\nUnavailable providers (not imported): ' + json.dumps(unavailable)
    if len(cleaned.encode('utf-8')) > MAX_BYTES:
        raise ValueError('Connection message exceeds its limit after intake')

    def check_active():
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError('models.endpoints.cancelled', 'Key intake cancelled.', status=409)
    for row, secret, reference, prior in planned:
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError('models.endpoints.cancelled', 'Key intake cancelled.', status=409)
        if prior is None:
            manager.credentials.save(row['provider_id'], reference.split(':', 1)[1], secret, base_url=row['endpoint'], expected_version=None, before_commit=check_active)
    return {'schema_version': 1, 'prompt': cleaned, 'credentials': result, 'secret_included': False, 'unavailable_providers': unavailable}
