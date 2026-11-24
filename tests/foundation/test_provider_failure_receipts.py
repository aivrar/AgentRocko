"""Failure metadata is closed, bounded and independent of diagnostic text."""
import json

import pytest

from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderCleanupError, ModelProviderError
from agent_rocko.provider_failure_receipts import (
    PROVIDER_FAILURE_CODES, capture_provider_failure, restore_provider_failure,
)


@pytest.mark.parametrize("code", sorted(PROVIDER_FAILURE_CODES))
def test_all_supported_provider_codes_round_trip(code):
    error = ModelProviderError(code, "PRIVATE raw provider output", status_code=503, process_returncode=-9)
    facts = capture_provider_failure(error)
    error.status_code = 500
    restored = restore_provider_failure(facts)
    assert restored.code == code and restored.status_code == 503 and restored.process_returncode == -9
    assert "PRIVATE" not in str(restored) and "PRIVATE" not in json.dumps(facts)


@pytest.mark.parametrize("field,value", [
    ("code", "PRIVATE unknown"), ("code", []), ("code", True),
    ("status_code", True), ("status_code", "PRIVATE status"), ("status_code", 999),
    ("process_returncode", True), ("process_returncode", 2**32),
])
def test_modified_exception_fields_are_normalized_before_storage(field, value):
    error = ModelProviderError("timeout", "PRIVATE")
    setattr(error, field, value)
    facts = capture_provider_failure(error)
    assert facts[field] == ("provider_failed" if field == "code" else None)
    assert "PRIVATE" not in json.dumps(facts)
    restore_provider_failure(facts)


@pytest.mark.parametrize("field,value", [
    ("version", True), ("version", 2), ("category", "ExceptionFromText"),
    ("code", "unknown"), ("code", []), ("status_code", True),
    ("status_code", 600), ("process_returncode", -(2**31)-1),
    ("primary_failure", {}), ("extra", "field"),
])
def test_malformed_saved_metadata_rejects(field, value):
    facts = capture_provider_failure(ModelProviderError("timeout", "PRIVATE"))
    facts[field] = value
    with pytest.raises(ValueError):
        restore_provider_failure(facts)


def test_nested_cleanup_is_bounded_even_with_a_cycle():
    error = ModelProviderCleanupError("cli_cleanup_failed")
    error.primary_error = error
    facts = capture_provider_failure(error)
    assert len(json.dumps(facts)) < 1000
    restored = restore_provider_failure(facts)
    depth = 0
    while restored is not None:
        depth += 1
        assert restored.code == "cli_cleanup_failed"
        restored = restored.primary_error
    assert depth == 4
    facts["primary_failure"] = facts
    with pytest.raises(ValueError):
        restore_provider_failure(facts)


@pytest.mark.parametrize("failure,patch", [
    (ModelExecutionCancelled(), {"code": "timeout"}),
    (ModelExecutionCancelled(), {"status_code": 429}),
    (ModelProviderCleanupError("cli_cleanup_failed"), {"code": "timeout"}),
    (ModelProviderCleanupError("cli_cleanup_failed"), {"process_returncode": 1}),
])
def test_failure_categories_cannot_disagree_with_their_facts(failure, patch):
    facts = capture_provider_failure(failure)
    facts.update(patch)
    with pytest.raises(ValueError):
        restore_provider_failure(facts)
