"""One idempotency-key contract across every creative operation authority."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

import agent_rocko.comfy_application_services as comfy_services
import agent_rocko.finished_media_application_services as finished_media_services
import agent_rocko.media_audio_application_services as media_audio_services
import agent_rocko.omni_application_services as omni_services
import agent_rocko.tts_application_services as tts_services
import agent_rocko.vme_audio_generation as vme_audio_services
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.product_operation_contracts import (
    normalize_product_idempotency_key,
)


ROOT = Path(__file__).resolve().parents[2]
CREATIVE_OPERATION_SCHEMAS = (
    "tts-application-operation.schema.json",
    "omni-application-operation.schema.json",
    "vme-audio-operation.schema.json",
    "media-audio-operation.schema.json",
    "comfy-workflow-operation.schema.json",
    "finished-media-operation.schema.json",
)


def _tts(value):
    return tts_services._product_idempotency_key(value)


def _omni(value):
    return omni_services._idempotency_key({"idempotency_key": value})


def _vme_audio(value):
    return vme_audio_services._idempotency_key(value)


def _media_audio(value):
    return media_audio_services._idempotency_key(value)


def _comfy(value):
    return comfy_services._idempotency_key({"idempotency_key": value})


def _finished_media(value):
    return finished_media_services._idempotency_key({"idempotency_key": value})


CREATIVE_INGRESS_CASES = (
    ("tts", _tts, "tts.invalid_request"),
    ("omni", _omni, "omni.invalid_request"),
    ("vme_audio", _vme_audio, "vme.audio.invalid_request"),
    ("media_audio", _media_audio, "media.audio.invalid_request"),
    ("comfy", _comfy, "comfy.invalid_request"),
    ("finished_media", _finished_media, "media.invalid_request"),
)


def test_shared_product_idempotency_validator_is_byte_bounded_and_surrogate_safe():
    ascii_boundary = "a" * 256
    unicode_boundary = "\u00e9" * 128
    readable_unicode = "repeat request / caf\u00e9 \u2116 1"

    assert normalize_product_idempotency_key(ascii_boundary) == ascii_boundary
    assert normalize_product_idempotency_key(unicode_boundary) == unicode_boundary
    assert normalize_product_idempotency_key(readable_unicode) == readable_unicode

    for rejected in (
        None,
        "",
        "line\nbreak",
        "hidden\x00value",
        "delete\x7fvalue",
        "\ud800",
        "a" * 257,
        "\u00e9" * 129,
    ):
        with pytest.raises(ValueError, match="control-free text"):
            normalize_product_idempotency_key(rejected)


@pytest.mark.parametrize(
    "_name,validator,error_code",
    CREATIVE_INGRESS_CASES,
    ids=[item[0] for item in CREATIVE_INGRESS_CASES],
)
def test_all_creative_ingress_paths_use_shared_idempotency_contract(
    _name, validator, error_code
):
    accepted = "same request / caf\u00e9 \u2116 1"
    assert validator(accepted) == accepted
    assert validator("\u00e9" * 128) == "\u00e9" * 128

    for rejected in ("line\nbreak", "\ud800", "a" * 257, "\u00e9" * 129):
        with pytest.raises(ApplicationServiceError) as captured:
            validator(rejected)
        assert captured.value.code == error_code


@pytest.mark.parametrize("schema_name", CREATIVE_OPERATION_SCHEMAS)
def test_all_creative_operation_schemas_allow_unicode_and_reject_ascii_controls(
    schema_name,
):
    schema = json.loads(
        (ROOT / "contracts" / "product" / schema_name).read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    idempotency_schema = {
        "$schema": schema["$schema"],
        "$defs": schema.get("$defs", {}),
        **schema["properties"]["idempotency_key"],
    }
    validator = Draft202012Validator(idempotency_schema)

    assert validator.is_valid("same request / caf\u00e9 \u2116 1")
    assert validator.is_valid("a" * 256)
    for rejected in ("", "line\nbreak", "hidden\x00value", "delete\x7fvalue", "a" * 257):
        assert not validator.is_valid(rejected)
