"""What the runner fits, the CLI accepts: the two size checks have to agree."""
import pytest

from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, ModelRoute
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.native_cli_provider import GrokCliModelAdapter, PROMPT_TEXT_TOKENS

ROUTE = ModelRoute('xai.grok-cli', 'https://x.ai/cli', 'grok-4.7', 'remote_allowed')


class ReachedTheCall(Exception):
    pass


def adapter(limit):
    cli = GrokCliModelAdapter.__new__(GrokCliModelAdapter)
    cli.route = ROUTE
    cli.context_tokens = limit
    cli.managed_cli_state_root = None  # As __init__ sets it for a CLI AR does not manage.

    def reached(_prompt):
        raise ReachedTheCall
    cli._prompt_file = reached
    return cli


def sized(tokens):
    """A request the runner's own measure puts at exactly this many tokens."""
    def request(filler):
        return ModelRequest('gate', (ModelMessage('system', 'Rules.'), ModelMessage('user', 'x' * filler)),
                            max_output_tokens=512, stream=False)
    measure = lambda item: estimate_http_context_tokens(encode_http_model_request(ROUTE, item), item.max_output_tokens)
    filler = 1
    filler += (tokens - measure(request(filler))) * 3
    item = request(filler)
    assert measure(item) == tokens
    return item


def run(cli, item):
    cli._execute_pinned(item, cancellation=None, on_stream_event=None, process_observer=None)


def test_a_turn_at_the_runners_limit_reaches_the_call():
    with pytest.raises(ReachedTheCall):
        run(adapter(8192), sized(8192))


def test_a_call_stopped_before_the_cli_starts_deletes_no_conversation(monkeypatch):
    # Source182 triage: Source173 had the CLI delete the conversation after every call, even one stopped before
    # the CLI started, so a refusal launched the binary for nothing.
    from agent_rocko import native_cli_provider as native
    deletes = []
    monkeypatch.setattr(native.GrokCliModelAdapter, '_delete_session', lambda self, *args: deletes.append(args) or True)
    with pytest.raises(ReachedTheCall):
        run(adapter(8192), sized(8192))
    assert deletes == []


def test_a_failed_conversation_delete_never_replaces_the_calls_own_error(monkeypatch, tmp_path):
    import sys
    from agent_rocko import native_cli_provider as native
    def broken(self, *args):
        raise RuntimeError('delete broke')
    def launched(*args, **kwargs):
        raise ModelProviderError('compatibility_probe', 'the call failed on its own')
    monkeypatch.setattr(native.GrokCliModelAdapter, '_delete_session', broken)
    monkeypatch.setattr(native, '_run_bounded_process', launched)
    cli = GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError, match='the call failed on its own'):
        cli.execute(ModelRequest('gate', (ModelMessage('user', 'Hi.'),), stream=False))


def test_a_turn_well_past_it_is_refused_with_its_numbers():
    item = sized(8192 + PROMPT_TEXT_TOKENS + 512)
    with pytest.raises(ModelProviderError) as refused:
        run(adapter(8192), item)
    assert refused.value.code == 'context_budget_exhausted'
    assert 'of 8192 tokens' in str(refused.value)
