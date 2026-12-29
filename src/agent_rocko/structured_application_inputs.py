"""Versioned object envelopes for known generic application-service tools.

This removes nested JSON encoding only. Service actions, pure input checks,
authorization and execution continue through their existing authorities.
"""

from collections.abc import Mapping
from dataclasses import replace
import hashlib
import json


VME_LARGE_PAYLOAD_CAPABILITIES = frozenset({"vme.projects", "vme.timeline"})
VME_LARGE_PAYLOAD_DISCOVERY = 143
VME_LARGE_PAYLOAD_BYTES = 49152
APPS_LARGE_PAYLOAD_CAPABILITIES = frozenset({"apps.actions"})
APPS_LARGE_PAYLOAD_DISCOVERY = 145
APPS_LARGE_PAYLOAD_BYTES = 49152


def uses_utf8_byte_payload_limit(capability_id, *, discovery_version=0):
    return (
        (
            capability_id in VME_LARGE_PAYLOAD_CAPABILITIES
            and discovery_version >= VME_LARGE_PAYLOAD_DISCOVERY
        )
        or (
            capability_id in APPS_LARGE_PAYLOAD_CAPABILITIES
            and discovery_version >= APPS_LARGE_PAYLOAD_DISCOVERY
        )
    )


def structured_payload_limit(capability_id, effect, *, discovery_version=0):
    # These are the existing generic string-envelope limits, not new grants.
    if uses_utf8_byte_payload_limit(capability_id, discovery_version=discovery_version):
        return (
            APPS_LARGE_PAYLOAD_BYTES
            if capability_id in APPS_LARGE_PAYLOAD_CAPABILITIES
            else VME_LARGE_PAYLOAD_BYTES
        )
    return (
        32768
        if capability_id == "orchestrators.read"
        or (capability_id == "self_build.manage" and effect == "external_effect")
        or (capability_id == "connectors.invoke" and effect == "external_effect" and discovery_version >= 139)
        else 4096
    )


def has_structured_payload(tool):
    return (
        "payload" in tool.argument_schema["properties"]
        and "payload_json" not in tool.argument_schema["properties"]
    )


def project_generic_input(tool, *, utf8_byte_limit=False):
    schema = tool.as_dict()["argument_schema"]
    if "payload_json" not in schema["properties"]:
        return tool
    if set(schema["properties"]) - {"payload_json", "deadline_seconds"}:
        raise ValueError("generic application envelope has unknown fields")
    old = schema["properties"].pop("payload_json")
    unit = "serialized UTF-8 bytes" if utf8_byte_limit else "serialized characters"
    schema["properties"]["payload"] = {
        "type": "object",
        "additionalProperties": True,
        "maxProperties": 64,
        "properties": {},
        "required": [],
        "description": f"Exact application request object; AR serializes it. At most {old['maxLength']} {unit}. Use the known action fields; do not put JSON text in this field.",
    }
    schema["required"] = [
        "payload" if field == "payload_json" else field for field in schema["required"]
    ]
    version = tool.version.split(".")
    version[-1] = str(int(version[-1]) + 1)
    description = (
        tool.description.replace("payload_json", "payload")
        .replace("as a JSON object string", "as a JSON object")
        .replace("JSON string", "JSON object")
    )
    if utf8_byte_limit:
        description += (
            f" Supply payload as an object, not an encoded string (at most {old['maxLength']} "
            "serialized UTF-8 bytes). AR builds the JSON; normal validation and approval still apply."
        )
        hash_payload = {
            "base": tool.implementation_sha256,
            "structured_application_input": 1,
            "serialized_utf8_byte_limit": old["maxLength"],
        }
    else:
        description += " Supply payload as an object, not an encoded string. AR builds the JSON; normal validation and approval still apply."
        hash_payload = {
            "base": tool.implementation_sha256,
            "structured_application_input": 1,
            "serialized_character_limit": old["maxLength"],
        }
    implementation = hashlib.sha256(
        json.dumps(
            hash_payload,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return replace(
        tool,
        version=".".join(version),
        description=description,
        argument_schema=schema,
        implementation_sha256=implementation,
    )


def legacy_arguments(arguments, *, limit, utf8_byte_limit=False):
    if (
        not isinstance(arguments, Mapping)
        or "payload" not in arguments
        or set(arguments) - {"payload", "deadline_seconds"}
        or not isinstance(arguments["payload"], Mapping)
    ):
        raise ValueError(
            "application payload must be one request object with no mixed envelope"
        )

    def plain(value):
        if isinstance(value, Mapping):
            return {key: plain(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [plain(item) for item in value]
        return value

    encoded = json.dumps(
        plain(arguments["payload"]),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    if utf8_byte_limit:
        encoded_bytes = len(encoded.encode("utf-8"))
        if encoded_bytes > limit:
            raise ValueError(
                f"application request is {encoded_bytes} serialized UTF-8 bytes; "
                f"this tool's limit is {limit} UTF-8 bytes"
            )
    elif len(encoded) > limit:
        raise ValueError(f"application request is {len(encoded)} serialized characters; "
                         f"this tool's limit is {limit}")  # Source205
    return {
        "payload_json": encoded,
        **(
            {"deadline_seconds": arguments["deadline_seconds"]}
            if "deadline_seconds" in arguments
            else {}
        ),
    }


def wrap_validator(tool, callback, *, capability_id, discovery_version=0):
    utf8_byte_limit = uses_utf8_byte_payload_limit(
        capability_id, discovery_version=discovery_version
    )
    limit = structured_payload_limit(
        capability_id, tool.effect, discovery_version=discovery_version
    )
    if not has_structured_payload(tool):
        if not utf8_byte_limit:
            return callback

        def validate_legacy(arguments):
            raw = arguments.get("payload_json")
            if isinstance(raw, str):
                raw_bytes = len(raw.encode("utf-8"))
                if raw_bytes > limit:
                    raise ValueError(
                        f"application request is {raw_bytes} UTF-8 bytes; "
                        f"this tool's limit is {limit} UTF-8 bytes"
                    )
            if callback is not None:
                callback(arguments)

        return validate_legacy

    def validate(arguments):
        normalized = legacy_arguments(
            arguments, limit=limit, utf8_byte_limit=utf8_byte_limit
        )
        if callback is not None:
            callback(normalized)

    return validate
