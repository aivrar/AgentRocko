"""User-initiated local chat intake; a model never receives or imports the key."""
import re
from pathlib import Path

from .application_services import ApplicationServiceError
from .hosted_providers import hosted_providers, provider_preset, normalize_hosted_endpoint, provider_for_endpoint
from .hugging_face_access import require_local_ui

MAX_BYTES = 48 * 1024

def import_chat_keys(manager, context, prompt):
    require_local_ui(context)
    # Also reject a forged local principal on mediated/recursive calls.
    if getattr(context, 'mediated_workload_id', None) is not None:
        raise ApplicationServiceError('models.endpoints.local_ui_required', 'Key intake is a direct user action.', status=403)
    if not isinstance(prompt, str) or not 0 < len(prompt.encode()) <= MAX_BYTES:
        raise ValueError('Connection message must be at most 48 KiB')
    source = prompt
    file_match = re.search(r'(?im)^\s*API keys file:\s*(.+?)\s*$', prompt)
    if file_match:
        path = Path(file_match[1].strip('"\'' )).expanduser()
        # Windows paths handed to the Linux portable runtime use its mounted drive.
        if path.drive == '' and re.match(r'^[A-Za-z]:\\', str(path)):
            raw = str(path)
            path = Path('/mnt') / raw[0].lower() / raw[3:].replace('\\', '/')
        if not path.is_absolute() or not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise ValueError('API keys file must be an existing absolute file up to 48 KiB')
        with path.open('rb') as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError('API keys file exceeds 48 KiB')
        source = data.decode('utf-8-sig')
    variables = {}
    for match in re.finditer(r'(?m)^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*([^\r\n]+)', source):
        variables[match[1]] = match[2].strip().strip('"\'')
    selected, unavailable = [], []
    for row in hosted_providers():
        secret = variables.get(row['key_variable'])
        if not secret and not file_match:
            match = re.search(r'(?i)\b' + re.escape(row['provider_id']) + r'\s+(?:API\s+)?key\s*:\s*([^\s`"\']+)', prompt)
            secret = None if match is None else match[1]
        if secret and not row['available']:
            if not file_match:
                raise ValueError('GitHub Models has retired; its key cannot enable inference')
            unavailable.append({'provider_id':row['provider_id'], 'reason':'Service retired; key not imported.'})
            continue
        if not secret:
            continue
        if len(secret) < 12 or len(secret) > 16384 or any(ord(c) < 33 for c in secret):
            raise ValueError('An API key must be nonempty single-line text')
        preset = provider_preset(row['provider_id'], account_id=variables.get('CLOUDFLARE_ACCOUNT_ID', ''))
        selected.append((preset, secret))
    # A new compatible service needs no code or provider-specific SDK. Users
    # explicitly identify its origin; intake never guesses where to send a key.
    custom = {name: re.search(r'(?im)^\s*' + name + r':\s*(.+?)\s*$', source)
              for name in ('Provider', 'Endpoint', 'API key')}
    # A single explicit endpoint cue and key label may also appear in ordinary
    # prose. Do not treat a documentation link elsewhere as a credential target.
    endpoint_match = re.search(r'(?i)\b(?:endpoint|base\s+URL|API\s+URL)\s*(?:(?:is|at)\s+|[:=]\s*)?(https?://[^\s`"\'<>]+)', source)
    key_matches = list(re.finditer(r'(?i)\bAPI\s+key\s*:\s*([^\s`"\']+)', source))
    if endpoint_match and len(key_matches) == 1:
        from .provider_credentials import normalize_provider, _bounded_secret
        endpoint = normalize_hosted_endpoint(endpoint_match[1].rstrip('.,;'))
        provider = normalize_provider(custom['Provider'][1].strip() if custom['Provider'] else provider_for_endpoint(endpoint))
        secret = _bounded_secret(key_matches[0][1])
        selected = [(preset, value) for preset, value in selected if value != secret]
        selected.append(({'provider_id':provider, 'endpoint':endpoint, 'key_variable':'CUSTOM_API_KEY'},secret))
    if not selected:
        raise ValueError('No supported key found. Use PROVIDER_API_KEY=value, Groq API key: value, or API keys file: /absolute/path.env')
    if any(any(ord(char)<33 or ord(char)==127 for char in secret) for _,secret in selected):
        raise ValueError('An API key must be single-line HTTP header text')
    # Exact retries reuse an equal saved key. A different user-supplied account
    # gets its own reference, preserving every existing connection and version.
    existing = {row['credential_ref']: row for row in manager.credentials.list()}
    planned = []
    for row, secret in selected:
        if any(old['provider_id']==row['provider_id'] and value==secret and old['endpoint']==row['endpoint']
               for old,value,_,_ in planned):
            continue
        reference = next((ref for ref, saved in existing.items()
            if saved['provider']==row['provider_id'] and saved['base_url']==row['endpoint']
            and manager.credentials.get_for_endpoint(ref,provider=row['provider_id'],base_url=row['endpoint'])==secret),None)
        prior = existing.get(reference)
        if reference is None:
            used=set(existing)|{ref for _,_,ref,_ in planned}
            reference=next((row['provider_id']+':chat'+('' if number==1 else str(number))
                for number in range(1,129) if row['provider_id']+':chat'+('' if number==1 else str(number)) not in used),None)
            if reference is None or len(used)>=128:
                raise ValueError('The saved key limit is reached; remove an unused account in Connections')
        planned.append((row, secret, reference, prior))
    result, cleaned = [], prompt
    def check_active():
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError('models.endpoints.cancelled', 'Key intake cancelled.', status=409)
    for row, secret, reference, prior in planned:
        if context.cancelled() or context.deadline_expired():
            raise ApplicationServiceError('models.endpoints.cancelled', 'Key intake cancelled.', status=409)
        if prior is None:
            manager.credentials.save(row['provider_id'], reference.split(':',1)[1], secret, base_url=row['endpoint'], expected_version=None, before_commit=check_active)
        cleaned = re.sub(r'(?m)^\s*(?:export\s+)?' + re.escape(row['key_variable']) + r'\s*=\s*[^\r\n]+',
                         row['provider_id'] + ' saved credential: ' + reference, cleaned)
        cleaned = re.sub(r'(?i)\b' + re.escape(row['provider_id']) + r'\s+(?:API\s+)?key\s*:\s*' + re.escape(secret),
                         row['provider_id'] + ' saved credential: ' + reference, cleaned)
        cleaned = re.sub(r'(?im)^\s*API key:\s*' + re.escape(secret) + r'\s*$',
                         'Saved credential: ' + reference, cleaned)
        cleaned = re.sub(r'(?i)\bAPI\s+key\s*:\s*' + re.escape(secret),
                         'Saved credential: ' + reference, cleaned)
        cleaned = cleaned.replace(secret, '[saved API key]')
        result.append({'provider_id': row['provider_id'], 'endpoint': row['endpoint'], 'credential_ref': reference})
    if file_match:
        cleaned = cleaned.replace(file_match[0], 'API keys imported from the user-selected file.')
    notice = '\n\n[Connection intake: keys saved in the encrypted vault before model dispatch. Use these credential references, never ask for the key again: '
    import json
    cleaned += notice + json.dumps(result, separators=(',', ':')) + '. Check the connection with endpoints.check before saving it or claiming readiness. Use its verified model; on failure follow its diagnosis and official docs instead of guessing. Save only the connections requested and preserve the current main model unless asked. Account balance is unknown until verified.]'
    if len(cleaned.encode()) > MAX_BYTES:
        raise ValueError('Connection message exceeds its limit after intake')
    if unavailable:
        cleaned += '\nUnavailable providers (not imported): ' + json.dumps(unavailable)
    return {'schema_version': 1, 'prompt': cleaned, 'credentials': result, 'secret_included': False, 'unavailable_providers':unavailable}
