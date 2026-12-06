"""Versioned object envelopes for known generic application-service tools.

This removes nested JSON encoding only. Service actions, pure input checks,
authorization and execution continue through their existing authorities.
"""

from collections.abc import Mapping
from dataclasses import replace
import hashlib
import json


def structured_payload_limit(capability_id, effect, *, discovery_version=0):
    # These are the existing generic string-envelope limits, not new grants.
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


def project_generic_input(tool):
    schema = tool.as_dict()["argument_schema"]
    if "payload_json" not in schema["properties"]:
        return tool
    if set(schema["properties"]) - {"payload_json", "deadline_seconds"}:
        raise ValueError("generic application envelope has unknown fields")
    old = schema["properties"].pop("payload_json")
    schema["properties"]["payload"] = {
        "type": "object",
        "additionalProperties": True,
        "maxProperties": 64,
        "properties": {},
        "required": [],
        "description": f"Exact application request object; AR serializes it. At most {old['maxLength']} serialized characters. Use the known action fields; do not put JSON text in this field.",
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
    description += " Supply payload as an object, not an encoded string. AR builds the JSON; normal validation and approval still apply."
    implementation = hashlib.sha256(
        json.dumps(
            {
                "base": tool.implementation_sha256,
                "structured_application_input": 1,
                "serialized_character_limit": old["maxLength"],
            },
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


def legacy_arguments(arguments, *, limit):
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
    if len(encoded) > limit:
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
    if not has_structured_payload(tool):
        return callback
    limit = structured_payload_limit(
        capability_id, tool.effect, discovery_version=discovery_version
    )

    def validate(arguments):
        normalized = legacy_arguments(arguments, limit=limit)
        if callback is not None:
            callback(normalized)

    return validate
