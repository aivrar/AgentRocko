"""Output allowances and transcript text for orchestrator chat and notification turns."""

import json
import re

from .model_provider import ModelProviderError, ModelResponseObservation

MESSAGE_BYTES = 48 * 1024
MAX_REPLY_TOKENS = 32768
HOST_RECORD_PREFIX = "Host record for this turn: "


def output_limit(executor):
    value = getattr(executor, "model_output_tokens", None)
    return min(value, MAX_REPLY_TOKENS) if type(value) is int and value > 0 else MAX_REPLY_TOKENS


def usable_partial(result, request):
    return bool(result.content.strip()) and not result.tool_calls and not request.require_json_object


def truncated_exchange(error, request):
    if error.code == "output_budget_exhausted":
        return True
    observed = error.response_observation
    return (isinstance(observed, ModelResponseObservation) and observed.request_id == request.request_id
            and observed.finish_reason == "length" and error.code in {
                "invalid_response", "invalid_tool_protocol", "invalid_json_output",
                "unauthorized_tool_call", "unsupported_tool_calls",
            })


def changed_output_limit():
    message = "The model's output limit changed while this request was paused. Please send the request again."
    error = ModelProviderError("output_limit_changed", message)
    error.chat_budget_message = message
    return error


def budget_failure(asked, thinking=None):
    message = f"The model reached its output limit with no usable answer after being asked for {asked} reply tokens."
    if type(thinking) is int:
        message += f" It reported {thinking} thinking tokens."
    message += ' Adjust the "Chat output limit" setting or choose a model with a larger output limit.'
    error = ModelProviderError("output_budget_exhausted", message)
    error.chat_budget_message = message
    return error


def limit_notice(tokens):
    return f'The model stopped at its output limit of {tokens} tokens. You can say "continue".'


def fit_message(content, limit_tokens=None, *, json_budget=64 * 1024, archive_note="", prior_archive_failure=False):
    """Fit UTF-8 and the actual space available for the escaped JSON string."""
    def fits(text):
        return (len(text.encode("utf-8")) <= MESSAGE_BYTES
                and len(json.dumps(text, ensure_ascii=False).encode("utf-8")) <= json_budget)

    ending = limit_notice(limit_tokens) if limit_tokens is not None else ""
    marker = "\n\n" + HOST_RECORD_PREFIX
    answer, separator, record = content.rpartition(marker)
    if not separator or "\n" in record:
        answer, record = content, ""

    def marked(prefix, note):
        line = " ".join(part for part in (record, note, ending) if part)
        return prefix + marker + line if line else prefix

    text = marked(answer, "") if ending else content
    if fits(text):
        return text, False
    total = len(answer.encode("utf-8"))
    if prior_archive_failure:
        previous = re.search(r"The answer was longer than one message can hold\. (\d+) UTF-8 bytes were left out\. "
                             r"The full text could not be kept\.$", record)
        if previous:
            total += int(previous[1])
            record = record[:previous.start()].rstrip()
            archive_note = "The full text could not be kept."

    def preview(prefix):
        omitted = total - len(prefix.encode("utf-8"))
        return marked(prefix, f"The answer was longer than one message can hold. {omitted} UTF-8 bytes were left out."
                      + (" " + archive_note if archive_note else ""))

    if not fits(preview("")):
        # A marker in model text can introduce an arbitrarily long apparent host line.
        answer, record = content, ""
        total = len(answer.encode("utf-8"))
    low, high = 0, min(len(answer), MESSAGE_BYTES)
    while low < high:
        mid = (low + high + 1) // 2
        if fits(preview(answer[:mid])):
            low = mid
        else:
            high = mid - 1
    return preview(answer[:low]), True
