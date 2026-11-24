"""Small provider directory; account entitlement is never inferred from it."""
from urllib.parse import urlsplit

# URLs and formats are provider contracts, not model-name guesses. Accounts,
# prices and limits can change; live responses and user choices remain decisive.
_PROVIDERS = (
    ('groq', 'Groq', 'https://api.groq.com/openai/v1', 'GROQ_API_KEY', 'https://console.groq.com/settings/limits'),
    ('cloudflare', 'Cloudflare Workers AI', 'https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1', 'CLOUDFLARE_API_TOKEN', 'https://dash.cloudflare.com/'),
    ('cohere', 'Cohere', 'https://api.cohere.com/compatibility/v1', 'COHERE_API_KEY', 'https://dashboard.cohere.com/'),
    ('nvidia', 'NVIDIA Build', 'https://integrate.api.nvidia.com/v1', 'NVIDIA_API_KEY', 'https://build.nvidia.com/'),
    ('gemini', 'Google Gemini', 'https://generativelanguage.googleapis.com/v1beta/openai', 'GEMINI_API_KEY', 'https://aistudio.google.com/usage'),
    ('github', 'GitHub Models (retired)', 'https://models.github.ai/inference', 'GITHUB_MODELS_TOKEN', 'https://docs.github.com/en/github-models'),
    ('sambanova', 'SambaNova', 'https://api.sambanova.ai/v1', 'SAMBANOVA_API_KEY', 'https://cloud.sambanova.ai/'),
    ('huggingface', 'Hugging Face', 'https://router.huggingface.co/v1', 'HF_TOKEN', 'https://huggingface.co/settings/billing'),
    ('mistral', 'Mistral', 'https://api.mistral.ai/v1', 'MISTRAL_API_KEY', 'https://admin.mistral.ai/plateforme/limits'),
    ('opencode', 'OpenCode Zen', 'https://opencode.ai/zen/v1', 'OPENCODE_API_KEY', 'https://opencode.ai/'),
    ('openrouter', 'OpenRouter', 'https://openrouter.ai/api/v1', 'OPENROUTER_API_KEY', 'https://openrouter.ai/settings/credits'),
    ('deepseek', 'DeepSeek', 'https://api.deepseek.com/v1', 'DEEPSEEK_API_KEY', 'https://platform.deepseek.com/usage'),
)

_DOCUMENTATION = {
    'groq': 'https://console.groq.com/docs/openai',
    'cloudflare': 'https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/',
    'cohere': 'https://docs.cohere.com/docs/compatibility-api',
    'nvidia': 'https://docs.api.nvidia.com/nim/reference/llm-apis',
    'gemini': 'https://ai.google.dev/gemini-api/docs/openai',
    'github': 'https://docs.github.com/en/github-models',
    'sambanova': 'https://docs.sambanova.ai/cloud/docs/get-started/overview',
    'huggingface': 'https://huggingface.co/docs/inference-providers/en/tasks/chat-completion',
    'mistral': 'https://docs.mistral.ai/api/',
    'opencode': 'https://opencode.ai/docs/zen/',
    'openrouter': 'https://openrouter.ai/docs/quickstart',
    'deepseek': 'https://api-docs.deepseek.com/',
}


def normalize_hosted_endpoint(endpoint):
    """Accept a base or full compatible call URL, never change its origin."""
    from .provider_credentials import normalize_base_url
    base = normalize_base_url(endpoint)
    for suffix in ('/chat/completions', '/models'):
        if base.endswith(suffix):
            base = base[:-len(suffix)]
            break
    return normalize_base_url(base)


def provider_for_endpoint(endpoint):
    parsed = urlsplit(endpoint)
    if parsed.netloc == 'api.cohere.ai':
        return 'cohere'
    for provider, _, base, _, _ in _PROVIDERS:
        if parsed.netloc == urlsplit(base).netloc:
            return provider
    # A grouping label for an explicitly supplied URL, never an API guess.
    return (parsed.hostname or '').lower()[:64]


def _saved_balance(provider_id):
    """Source332a (item 2): the balance AR last read for this provider (account_facts), with its time; else unknown."""
    try:
        from .account_facts import balance, refused_by
        row = balance(provider_id)
    except Exception:
        row = None
    if row is None:
        return {'status': 'unknown', 'remaining': None}
    # Review F4: a check that failed after the last reading makes it unknown; the account saying it cannot make calls
    # with funds left is said as that, not as zero.
    status = ('unknown' if 'failed_at' in row else
              {'balance': 'at_zero', 'not_available': 'not_available'}.get(refused_by(row), 'checked'))
    return {'status': status,
            'remaining': ', '.join(f"{item['total']} {item['currency']}" for item in row['balances']),
            'checked_at_unix': round(row['observed_at'])}


def hosted_providers():
    return [{'provider_id': p, 'name': name, 'endpoint': endpoint, 'key_variable': key,
             'usage_url': dashboard, 'documentation_url': _DOCUMENTATION[p],
             'balance': _saved_balance(p),
             'available': p != 'github',
             'note': ('Service retired; do not use as a backup.' if p == 'github' else
                      'Free accounts currently have no included inference credits.' if p == 'huggingface' else
                      'Free-tier API calls are restricted to OpenCode; do not assume this key enables free inference in another app.' if p == 'opencode' else
                      'Account limits and model access require verification; a model list is not proof of inference access.')}
            for p, name, endpoint, key, dashboard in _PROVIDERS]

def provider_preset(provider, *, account_id=''):
    row = next((row for row in hosted_providers() if row['provider_id'] == provider), None)
    if row is None or not row['available']:
        raise ValueError('Choose an available hosted provider or configure a custom API in Connections')
    if provider == 'cloudflare':
        import re
        if not re.fullmatch('[0-9a-fA-F]{32}', account_id):
            raise ValueError('Cloudflare requires its 32-character account ID')
        row['endpoint'] = row['endpoint'].replace('{account_id}', account_id)
    return row

def inventory_target(route):
    """Native inventories on the SAME origin as the credential-bound API."""
    parsed = urlsplit(route.endpoint)
    origin = f'{parsed.scheme}://{parsed.netloc}'
    path = parsed.path.rstrip('/')
    if origin == 'https://generativelanguage.googleapis.com' and path == '/v1beta/openai':
        return '/v1beta/models?pageSize=1000', 'gemini'
    if origin in ('https://api.cohere.com', 'https://api.cohere.ai') and path == '/compatibility/v1':
        return '/v1/models?page_size=1000', 'cohere'
    if origin == 'https://api.cloudflare.com' and path.startswith('/client/v4/accounts/') and path.endswith('/ai/v1'):
        return path[:-3] + '/models/search?per_page=100', 'cloudflare'
    return path + '/models', 'openai'

def inventory_rows(value, dialect):
    if dialect == 'openai':
        return value.get('data') if isinstance(value, dict) else None
    if not isinstance(value, dict):
        return None
    rows = value.get({'gemini': 'models', 'cohere': 'models', 'cloudflare': 'result'}[dialect])
    if not isinstance(rows, list):
        return None
    result = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        # Only chat-capable inventory entries, never embeddings/audio/image jobs.
        if dialect == 'gemini' and 'generateContent' not in row.get('supportedGenerationMethods', []):
            continue
        if dialect == 'cohere' and 'chat' not in row.get('endpoints', []):
            continue
        if dialect == 'cloudflare' and (row.get('task') or {}).get('name') != 'Text Generation':
            continue
        name = row.get('name')
        if dialect == 'gemini' and isinstance(name, str):
            name = name.removeprefix('models/')
        normalized = {**row, 'id': name}
        if dialect == 'gemini':
            normalized['context_length'] = row.get('inputTokenLimit')
            normalized['max_output_tokens'] = row.get('outputTokenLimit')
        if dialect == 'cloudflare':
            for prop in row.get('properties', []):
                if prop.get('property_id') == 'context_window':
                    try:
                        normalized['context_length'] = int(prop['value'])
                    except (TypeError, ValueError, KeyError):
                        pass
        result.append(normalized)
    return result
