"""Typed package lifecycle requests on the existing component authority."""

from __future__ import annotations


def _text(description, maximum=192):
    return {"type": "string", "description": description, "minLength": 1, "maxLength": maximum}


def _ids(description):
    return {"type": "array", "description": description, "items": _text("Exact component ID."), "maxItems": 64}


def _object(properties, required):
    return {"type": "object", "additionalProperties": False, "properties": properties, "required": required}


_SELECTION = {
    "component_ids": _ids("Selected package IDs, for example vme.audio.soundfont. No unrelated packages."),
    "confirm_expensive": {"type": "boolean", "description": "Whether the user authorized the selected expensive packages; false by default."},
    "repair_components": _ids("Selected packages to repair; empty by default."),
}
_REFERENCE = {**_SELECTION, "review_sha256": _text("Exact review_sha256 from the current package review. Never invent this digest.", 64)}
_ACCEPTANCE = {
    "license_id": _text("License ID from required_license_acceptances, e.g. fluidr3mono-mit."),
    "sha256": _text("The corresponding digest from required_license_acceptances, accepted by the user.", 64),
}
_EFFECT = {
    "review_reference": _object(_REFERENCE, list(_REFERENCE)),
    "license_acceptances": {"type": "array", "items": _object(_ACCEPTANCE, list(_ACCEPTANCE)), "maxItems": 64,
                            "description": "One ID/digest pair for each license the user accepted; copy from the actual review."},
    "confirmed": {"type": "boolean", "enum": [True], "description": "Explicit confirmation of this reviewed step; exact tool approval is also required."},
    "operation_id": _text("Unique operation ID for this download or installation.", 128),
}

COMPONENT_TYPED_REQUESTS = {
    "application.components.review_installation": {
        "action": "pack_review", "effect": "read_only",
        "description": "Review optional package installation, download size, dependencies, license requirements, and blockers. Read-only: no approval or download. Use components.read availability to find exact package IDs first. Inspect availability and respect blockers; never promise installation when only some dependencies are ready. A python.* shared_dependency_activation_unavailable blocker means those shared Python libraries need a qualified runtime rebuild and activation, not install_package or invented UI steps. pack.lock_missing is a missing lock, not by itself a runtime rebuild. For a ready review, download_files then install_package using its compact review_reference and accepted license ID/digest pairs.",
        "schema": _object(_SELECTION, ["component_ids"]),
        "defaults": {"confirm_expensive": False, "repair_components": []},
    },
    "application.components.download_files": {
        "action": "pack_acquire", "effect": "external_effect",
        "description": "Download and verify only the files in an exact reviewed optional package. Reuses verified cached downloads. First review_installation and obtain the user's license acceptance. Copy the exact review reference and license ID/digest pairs. This does not install or load a model. Next call install_package. Requires exact approval.",
        "schema": _object({**_EFFECT, "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 1800}}, list(_EFFECT)),
        "defaults": {"timeout_seconds": 300},
    },
    "application.components.install_package": {
        "action": "pack_install", "effect": "external_effect",
        "description": "Install the exact reviewed optional package after downloading its files if required. Copy the same review_reference and accepted license ID/digest pairs used for download. Changed reviews are rejected before installation. Requires exact approval. After success call verify_package and report the receipt. Does not load a model.",
        "schema": _object(_EFFECT, list(_EFFECT)), "defaults": {},
    },
    "application.components.verify_package": {
        "action": "pack_verify", "effect": "read_only",
        "description": "Verify installed optional package files against their locked digests and report integrity and storage use. Read-only; no approval required. Call after install_package before claiming verified installation.",
        "schema": _object({"component_id": _text("Exact installed component ID.")}, ["component_id"]), "defaults": {},
    },
}


# New discovery only. Keep the earlier request bytes above immutable for replay.
COMPONENT_SETUP_TOOL_IDS = frozenset({
    "application.components.setup_start", "application.components.setup_status",
    "application.components.setup_list", "application.components.setup_cancel",
    "application.components.setup_remove",
})
COMPONENT_TYPED_REQUESTS.update({
    "application.components.setup_start": {
        "action": "setup_start", "effect": "external_effect",
        "description": "Start one bounded background download and installation of an exact reviewed optional package. First review_installation and obtain license acceptance; copy its review_reference and accepted license pairs. Requires exact approval. Returns a durable job ID promptly; setup continues beyond this chat turn, with its own one-hour deadline. Never loads models. Use setup_status for completion and cleanup; no automatic completion notification is promised. Reuse the same operation ID only for an identical retry.",
        "schema": _object(_EFFECT, list(_EFFECT)), "defaults": {},
    },
    "application.components.setup_status": {
        "action": "setup_status", "effect": "read_only",
        "description": "Read one background package setup. A returned job ID is not completion; inspect state, receipt_sha256 and cleanup. No downloads, installation or model loading.",
        "schema": _object({"job_id": _text("Exact component-setup job ID.",80)}, ["job_id"]), "defaults": {},
    },
    "application.components.setup_list": {
        "action": "setup_list", "effect": "read_only",
        "description": "List bounded package setup history and active work. No side effects. Inspect a selected job with setup_status.",
        "schema": _object({}, []), "defaults": {},
    },
    "application.components.setup_cancel": {
        "action": "setup_cancel", "effect": "external_effect",
        "description": "Request cancellation of this owner's exact background package setup. Wait for cleanup; verified downloads and committed packages remain. Requires exact approval.",
        "schema": _object({"job_id": _text("Exact owned setup ID.",80)}, ["job_id"]), "defaults": {},
    },
    "application.components.setup_remove": {
        "action": "setup_remove", "effect": "external_effect",
        "description": "Remove only a finished owned setup record after cleanup is confirmed. Requires its current revision and exact approval. Never removes installed packages or cached files.",
        "schema": _object({"job_id": _text("Exact owned setup ID.",80), "revision": {"type":"integer","minimum":1}}, ["job_id","revision"]), "defaults": {},
    },
})

# New discovery only, from version 93.
COMPONENT_CLI_UPDATE_TOOL_IDS = frozenset({"application.components.update_cli"})
COMPONENT_TYPED_REQUESTS.update({
    "application.components.update_cli": {
        "action": "runtime_cli_update", "effect": "external_effect",
        "description": "Install or update CLI runtimes, only when the user asks. A CLI that is not installed gets the current stable release; an installed one moves to it, or stays if already current. Requires exact approval. Returns a job ID promptly and the work continues in the background, with existing calls keeping their version. Follow it with components.read {\"action\":\"runtime_update_status\",\"job_id\":\"<id>\"}; {\"action\":\"runtime_updates\"} lists installed and latest versions. No sign-in or model call. Sign-in is a separate step.",
        "schema": _object({
            "component_ids": {"type": "array", "description": "CLIs to install or update: cli.codex, cli.grok, cli.antigravity, or cli.claude for the Claude SDK and its bundled CLI.",
                              "items": {"type": "string", "enum": ["cli.codex", "cli.grok", "cli.claude", "cli.antigravity"]}, "minItems": 1, "maxItems": 4, "uniqueItems": True},
            "confirmed": _EFFECT["confirmed"],
            "operation_id": _text("Unique operation ID for this install or update.", 128),
        }, ["component_ids", "confirmed", "operation_id"]), "defaults": {},
    },
})

# New discovery only, from version 94.
COMPONENT_CLI_SWITCH_BACK_TOOL_IDS = frozenset({"application.components.switch_back_cli"})
COMPONENT_TYPED_REQUESTS.update({
    "application.components.switch_back_cli": {
        "action": "runtime_cli_switch_back", "effect": "external_effect",
        "description": "Switch CLI runtimes back to their previous installed release, only when the user asks, for example after a bad update. No download. The old release is checked first, and the replaced one is kept so this can be undone. Requires exact approval. Returns a job ID promptly and existing calls keep their version. Follow it with components.read {\"action\":\"runtime_update_status\",\"job_id\":\"<id>\"}; {\"action\":\"runtime_updates\"} lists installed and previous versions under cli_releases.",
        "schema": _object({
            "component_ids": {"type": "array", "description": "CLIs to switch back: cli.codex, cli.grok, cli.antigravity, or cli.claude for the Claude SDK and its bundled CLI.",
                              "items": {"type": "string", "enum": ["cli.codex", "cli.grok", "cli.claude", "cli.antigravity"]}, "minItems": 1, "maxItems": 4, "uniqueItems": True},
            "confirmed": _EFFECT["confirmed"],
            "operation_id": _text("Unique operation ID for this switch.", 128),
        }, ["component_ids", "confirmed", "operation_id"]), "defaults": {},
    },
})
