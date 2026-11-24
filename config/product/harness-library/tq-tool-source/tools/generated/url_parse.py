from agent.agent_tools import register_tool
from urllib.parse import urlsplit, parse_qs


@register_tool("url_parse", "Parse a URL into its components using urllib.parse. Returns scheme, netloc, host, port, path, query, fragment, and flattened query_params.", category="utilities")
def url_parse(url: str) -> dict:
    if not url or not isinstance(url, str):
        return {"error": "Invalid URL: must be a non-empty string"}

    try:
        parts = urlsplit(url)

        host = parts.hostname or ""
        port = parts.port  # None if not specified

        # Flatten query_params: single-value lists become scalars
        raw_params = parse_qs(parts.query, keep_blank_values=True)
        query_params = {k: v[0] if len(v) == 1 else v for k, v in raw_params.items()}

        return {
            "scheme": parts.scheme,
            "netloc": parts.netloc,
            "host": host,
            "port": port,
            "path": parts.path,
            "query": parts.query,
            "fragment": parts.fragment,
            "query_params": query_params,
        }
    except Exception as e:
        return {"error": f"Failed to parse URL: {e}"}
