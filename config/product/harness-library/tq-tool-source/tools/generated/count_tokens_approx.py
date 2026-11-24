from agent.agent_tools import register_tool


@register_tool("count_tokens_approx", "Approximate token count for a string. Uses the rule-of-thumb that 1 token ≈ 4 chars for English text. Also reports word count and character count. This is an approximation, not a real tokenizer.", category="utilities")
def count_tokens_approx(text: str) -> dict:
    chars = len(text)
    words = len(text.split())
    # Rule-of-thumb: ~4 chars per token for English
    approx_tokens = max(1, chars // 4) if chars > 0 else 0

    return {
        "chars": chars,
        "words": words,
        "approx_tokens": approx_tokens,
    }
