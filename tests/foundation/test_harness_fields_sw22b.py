"""sw22b (the user's decision 8): sw22's real proof failed on field NAMES. Asked to set the copy-clearing days to 1,
Rocko read endpoints.status (only saved fields: project_copy_days was not there), met two Settings field refusals with
no pointer, and saved "project_copy_retention_days", refused with "unsupported fields or version". Now every Settings
refusal a model meets carries the pointer, the unknown-field refusal names the field and the allowed names, and
endpoints.status lists the allowed fields not saved yet."""
from __future__ import annotations

from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.endpoint_configuration_service import EndpointConfigurationManager, handle_endpoint_configuration
from agent_rocko.harness_settings import (
    OPTIONAL_FIELDS, PERSON_ONLY_SETTINGS, UNKNOWN_FIELDS_MESSAGE_CHARS, allowed_fields, defaults, normalize_settings,
)
from agent_rocko.provider_credentials import ProviderCredentialAuthority
from agent_rocko.settings_application_services import (
    HARNESS_SETTINGS_ELSEWHERE, build_settings_application_service_bindings,
)
from agent_rocko.settings_authority import SettingsAuthority
from agent_rocko.workspace_copy_retirement import PROJECT_COPY_DAYS_RANGE

SCOPES = ("settings:manage", "settings:read")


def _context(principal_id="alice", **kwargs):
    return ApplicationServiceContext("sw22b-request", ApplicationPrincipal.internal(principal_id, SCOPES), **kwargs)


def _model():  # A model's mediated call, as the host makes it.
    return _context("rocko-agent", operation_id="operation-1", mediated_workload_id="workload-1",
                    mediated_lease_id="lease-1", mediated_fencing_token=1)


def _refusal(call, *args):
    with pytest.raises(ApplicationServiceError) as refused:
        call(*args)
    return refused.value


def _settings(tmp_path):
    return {binding.capability_id: binding.handler
            for binding in build_settings_application_service_bindings(SettingsAuthority(tmp_path / "settings"))}


# (a') ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("capability", "payload"), [
    ("settings.read", {"action": "list", "scopes": ["user:alice"]}),  # What Rocko sent: a field the read lacks.
    ("settings.read", {"action": "effective"}),
    ("settings.read", {"view": "events", "scopes": ["user:alice"], "area": "x"}),  # A field the events view lacks.
    ("settings.read", {"scopes": ["user:alice"], "after_sequence": 1}),  # An events field on the effective view.
    ("settings.manage", {"action": "apply", "scope": "user:alice"}),  # The exact field set, short.
    ("settings.manage", ["not", "an", "object"]),
])
def test_every_field_refusal_of_the_settings_service_carries_the_pointer(tmp_path, capability, payload):
    refused = _refusal(_settings(tmp_path)[capability], _context(), payload)
    assert refused.code == "settings.invalid_request"
    assert HARNESS_SETTINGS_ELSEWHERE in refused.message  # Whole: the error keeps 1024 characters.


def test_the_pointer_names_the_unsaved_fields_and_keeps_its_save_words():
    for text in ("harness.unsaved_fields", "harness.saved.settings", "changed or added",
                 "A save that is refused names the allowed values, so read the refusal and save again",
                 "a wrong field name is refused with the allowed names"):
        assert text in HARNESS_SETTINGS_ELSEWHERE, text


# (b') ------------------------------------------------------------------------------------------------------------------

def test_the_allowed_fields_are_the_validators_own_two_sets():
    assert allowed_fields() == frozenset(defaults()) | OPTIONAL_FIELDS and "project_copy_days" in allowed_fields()


def test_an_unknown_field_is_named_with_the_closest_and_the_other_allowed_names_within_the_bound():
    with pytest.raises(ValueError) as refused:
        normalize_settings({**defaults(), "project_copy_retention_days": 1})
    message = str(refused.value)
    assert message.startswith("Harness settings have unsupported fields: project_copy_retention_days.")
    assert "Closest allowed: project_copy_days" in message
    assert len(message) <= UNKNOWN_FIELDS_MESSAGE_CHARS < 1024  # ApplicationServiceError keeps 1024.
    listed = message.split("Allowed fields not in this request: ", 1)[1]
    names = [name for name in listed.split("...")[0].rstrip(".").split(", ") if name]
    assert names == sorted(names) and set(names) <= OPTIONAL_FIELDS  # Sorted; never the ones already sent.
    if len(names) < len(OPTIONAL_FIELDS):
        assert listed.endswith("... (all of them: endpoints.status harness.unsaved_fields).")


def test_the_whole_list_when_it_fits_and_at_most_five_unknown_names():
    every = {name: None for name in allowed_fields()}
    with pytest.raises(ValueError) as refused:
        normalize_settings({**every, **{f"bad_{n}": 1 for n in range(7)}})
    message = str(refused.value)
    assert "bad_0, bad_1, bad_2, bad_3, bad_4 and 2 more." in message and "bad_5" not in message
    assert message.endswith("Allowed fields not in this request: none.")


@pytest.mark.parametrize(("value", "words"), [
    ({**defaults(), "schema_version": 2}, "Harness settings version is unsupported: schema_version must be 1"),
    ({"schema_version": 1}, "Harness settings must include background_slots, cli, provider_limits, schema_version; "
                            "missing: background_slots, cli, provider_limits"),
    ([], "Harness settings must be an object"),
])
def test_a_wrong_version_a_missing_field_and_a_non_object_say_so_plainly(value, words):
    with pytest.raises(ValueError) as refused:
        normalize_settings(value)
    assert str(refused.value) == words


# (c') and the path that failed, through the real services -----------------------------------------------------------

def test_a_model_sets_the_copy_days_by_the_path_that_failed_before(tmp_path):
    model = _model()
    refused = _refusal(_settings(tmp_path)["settings.read"], model, {"action": "list", "scopes": ["user:alice"]})
    assert "harness.unsaved_fields" in refused.message  # The first refusal Rocko met now points the way.

    endpoints = EndpointConfigurationManager(tmp_path / "endpoints",
                                             ProviderCredentialAuthority(tmp_path / "credentials"), provider_limits={})
    call = lambda payload: handle_endpoint_configuration(endpoints, model, payload)  # noqa: E731
    harness = call({"action": "endpoints.status"})["harness"]
    saved = harness["saved"]
    assert "project_copy_days" not in saved["settings"] and "project_copy_days" in harness["unsaved_fields"]
    assert harness["unsaved_fields"] == sorted(allowed_fields() - set(saved["settings"]))
    assert "at its default until saved" in harness["unsaved_fields_note"]

    def save(command_id, **fields):
        return call({"action": "endpoints.harness_save", "settings": {**saved["settings"], **fields},
                     "expected_revision": saved["revision"], "command_id": command_id})

    wrong_name = _refusal(lambda: save("copy-days-1", project_copy_retention_days=1))
    assert wrong_name.code == "models.endpoints.invalid_request"
    assert "project_copy_retention_days" in wrong_name.message and "Closest allowed: project_copy_days" in wrong_name.message
    assert len(wrong_name.message) < 1024 and wrong_name.message.endswith(".")  # Whole, not cut by the error.

    low, high = PROJECT_COPY_DAYS_RANGE
    too_many = _refusal(lambda: save("copy-days-2", project_copy_days=999))
    assert f"between {low} and {high}" in too_many.message

    applied = save("copy-days-3", project_copy_days=1)  # A live field: no restart (harness_settings_live).
    assert applied["apply_mode"] == "live" and applied["restart_fields"] == []
    after = call({"action": "endpoints.status"})["harness"]
    assert after["saved"]["settings"]["project_copy_days"] == 1 and after["saved"]["revision"] == saved["revision"] + 1
    assert "project_copy_days" not in after["unsaved_fields"]

    flip = {**after["saved"]["settings"], "safety_self_install": True}
    granted = replace(model, task_grant={"stream_id": "s", "event_id": "e", "event_hash": "a" * 64})
    plain = _refusal(lambda payload: handle_endpoint_configuration(endpoints, granted, payload),
                     {"action": "endpoints.harness_save", "settings": flip,
                      "expected_revision": after["saved"]["revision"], "command_id": "person-only-1"})
    assert plain.message == PERSON_ONLY_SETTINGS["safety_self_install"]  # setparity1: under a grant, plain.
