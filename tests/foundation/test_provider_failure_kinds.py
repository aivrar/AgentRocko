"""A CLI exit status must not masquerade as an HTTP rejection."""
import sys
from types import SimpleNamespace

import pytest

import agent_rocko.native_cli_provider as native
from agent_rocko.model_provider import ModelProviderError
from .test_native_cli_provider import _captured, _request


@pytest.mark.parametrize("adapter_type", [native.CodexCliModelAdapter, native.GrokCliModelAdapter])
@pytest.mark.parametrize("returncode", [429, -15, 0xC0000005])
def test_cli_exit_keeps_its_domain_and_is_never_replayed(tmp_path, monkeypatch, adapter_type, returncode):
    requests = []
    def execute(*args, **kwargs):
        requests.append((args, kwargs))
        return _captured(b"", stderr=b"private diagnostic", returncode=returncode)
    monkeypatch.setattr(native, "_run_bounded_process", execute)
    adapter = adapter_type(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError) as error:
        adapter.execute(_request())
    assert error.value.code == "cli_exit_error"
    assert error.value.status_code is None and error.value.process_returncode == returncode
    assert "private diagnostic" not in str(error.value) and len(requests) == 1


def test_path_translation_exit_is_not_an_http_status(tmp_path, monkeypatch):
    monkeypatch.setattr(native.subprocess, "run", lambda *args, **kwargs:
                        SimpleNamespace(returncode=17, stdout=b"", stderr=b"private path"))
    with pytest.raises(ModelProviderError) as error:
        native._wsl_windows_path(tmp_path / "prompt")
    assert error.value.code == "cli_path_translation_failed"
    assert error.value.status_code is None and error.value.process_returncode == 17
    assert "private path" not in str(error.value)


def test_http_failure_retains_its_existing_status_contract():
    error = ModelProviderError("http_error", "request rejected", status_code=429)
    assert error.status_code == 429 and error.process_returncode is None


@pytest.mark.parametrize("value", [True, "17", [], -2 ** 31 - 1, 2 ** 32])
def test_invalid_process_status_is_rejected(value):
    with pytest.raises(ValueError, match="process_returncode"):
        ModelProviderError("cli_exit_error", "failed", process_returncode=value)
