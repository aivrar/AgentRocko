"""Public @lmstudio/sdk2.1 load fields, without free-form schema expansion."""

MANAGEMENT_SDK_VERSION = "2.1.0"


def integer(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


def text(limit):
    return {"type": "string", "maxLength": limit}


def false_or(schema):
    return {"anyOf": [{"enum": [False]}, schema]}


def object_fields(properties, required=()):
    return {"type": "object", "additionalProperties": False,
            "properties": properties, "required": list(required)}


EXTENDED_LLM_FIELDS = {
    "engineConfigFileContents": text(65536),
    "engineCwd": text(4096),
    "autoFit": {"type": "boolean"},
    "maxParallelPredictions": integer(1, 64),
    "useUnifiedKvCache": {"type": "boolean"},
    "physicalBatchSize": integer(1, 65536),
    "contextCheckpoints": integer(0, 64),
    "reasoningBudgetMessage": text(8192),
    "speculativeDraftMtp": {"type": "boolean"},
    "speculativeDraftSimple": {"type": "boolean"},
    "speculativeDraftModel": text(512),
    "speculativeDraftMaxTokens": integer(1, 1024),
    "speculativeDraftMinTokens": integer(1, 1024),
    "speculativeDraftMinContinueProbability": {"type": "number", "minimum": 0, "maximum": 1},
    "tryDirectIO": {"type": "boolean"},
    "lazyMode": {"enum": ["auto", "on", "off"]},
    "mlxDiskCache": {"type": "boolean"},
    "mlxKvCacheQuantization": false_or(object_fields({
        "enabled": {"type": "boolean"}, "bits": {"enum": [8, 6, 4, 3, 2]},
        "groupSize": {"enum": [32, 64, 128]}, "quantizedStart": integer(0, 2097152),
    }, ("enabled", "bits", "groupSize", "quantizedStart"))),
    "promptTemplate": object_fields({"type": {"enum": ["jinja"]},
        "jinjaPromptTemplate": object_fields({"template": text(65536)}, ("template",))},
        ("type", "jinjaPromptTemplate")),
    "llamaCppArgumentsOverride": object_fields({
        "enabled": {"type": "boolean"}, "excludeAllConfig": {"type": "boolean"},
        "disabledParameters": {"type": "array", "maxItems": 128, "items": text(256)},
        "overrideParameters": {"type": "array", "maxItems": 128,
            "items": object_fields({"key": text(256), "value": text(8192)}, ("key", "value"))},
    }, ("enabled", "excludeAllConfig", "disabledParameters", "overrideParameters")),
}


def has_engine_overrides(config):
    """Raw engine configuration can supersede the typed scheduling limits."""
    return bool(config.get("engineConfigFileContents") or
                config.get("llamaCppArgumentsOverride", {}).get("enabled"))


def context_matches(config, snapshot, model_type="llm"):
    applied = snapshot.get("load_config", {}).get("contextLength")
    # Python1.5 reports embedding context in get_load_config(), but does not
    # provide our extra LLM-only context_length field. Preserve those loads.
    actual = snapshot.get("context_length", applied if model_type == "embedding" else None)
    requested = config.get("contextLength")
    if type(actual) is not int or type(applied) is not int or applied != actual:
        return False
    if config.get("autoFit") is True and requested is None:
        return 512 <= actual <= 2097152
    if type(requested) is not int or not 512 <= actual <= requested:
        return False
    return actual == requested or config.get("autoFit") is True


def request_context_tokens(snapshot):
    """Budget simultaneous requests against the confirmed KV allocation mode.

    The public SDK guarantees the full configured window for each prediction
    only with separate caches. Shared/unspecified caches divide that arena
    conservatively; keep the raw context for instance identity/tokenization.
    """
    context = snapshot.get("context_length")
    config = snapshot.get("load_config", {})
    capacity = config.get("maxParallelPredictions", 1)
    if (type(context) is not int or type(capacity) is not int
            or not 512 <= context <= 2097152 or not 1 <= capacity <= 64):
        raise ValueError("LM Studio context or parallel readback is invalid")
    effective = context if config.get("useUnifiedKvCache") is False else context // capacity
    if effective < 512:
        raise ValueError("LM Studio has less than 512 tokens per concurrent prediction")
    return effective


def confirmed_capacity(config, snapshot):
    """Old/unspecified loads remain one-slot; explicit parallelism needs proof."""
    requested = config.get("maxParallelPredictions", 1)
    if requested == 1:
        return 1
    actual = snapshot.get("load_config", {}).get("maxParallelPredictions")
    if type(actual) is not int or actual != requested:
        raise RuntimeError("LM Studio did not confirm the requested parallel capacity")
    return actual
