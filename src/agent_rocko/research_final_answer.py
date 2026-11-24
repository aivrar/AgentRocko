"""Recognize whole, unquoted call-template output; never execute or repair it."""

import json
import re
from collections.abc import Collection


def is_textual_tool_call(content: str, tool_names: Collection[str]) -> bool:
    """Only closed template blocks with a known host tool name qualify.

    Prose, quotations, fenced examples, arbitrary XML/JSON and unknown names do
    not qualify. Call arguments are never interpreted or turned into authority.
    The caller must additionally enforce the saved phase and response contract.
    """
    remaining = content.strip()
    count = 0
    while remaining.startswith("<tool_call>"):
        end = remaining.find("</tool_call>", len("<tool_call>"))
        if end == -1:
            return False
        body = remaining[len("<tool_call>"):end].strip()
        function = re.match(r"<function=([A-Za-z0-9_.-]+)>", body)
        if function is not None and body.endswith("</function>"):
            name = function.group(1)
        else:
            try:
                value = json.loads(body)
            except (ValueError, RecursionError):
                return False
            if (not isinstance(value, dict) or set(value) != {"name", "arguments"}
                    or not isinstance(value["arguments"], dict)):
                return False
            name = value["name"]
        if not isinstance(name, str) or name not in tool_names:
            return False
        count += 1
        remaining = remaining[end + len("</tool_call>"):].strip()
    return count > 0 and not remaining
