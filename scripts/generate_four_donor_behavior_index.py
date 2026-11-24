"""Generate the hash-bound four-donor behavioral decision index.

The declarations below are deliberately item-specific.  The generator reads
donor evidence only as data, statically parses the Linux VME tool catalog, and
fails if the reviewed inventory changes.  It never imports donor modules,
executes donor helpers, activates prompts, or changes production routing.
"""

# ruff: noqa: E402

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_rocko.donor_feature_dispositions import DonorFeatureDispositionLedger
from agent_rocko.donor_source_archive import DonorSourceArchive
from agent_rocko.harness_behavior_dispositions import (
    HarnessBehaviorDispositionLedger,
)
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import (
    specialist_read_projection_inventory,
)


OUTPUT = ROOT / "config/product/four-donor-behavior-dispositions.json"
TQ_ROOT = ROOT / "config/product/harness-library"
TQ_LEDGER = TQ_ROOT / "full-behavior-semantic-dispositions.json"
ARCHIVE_ROOT = ROOT / "config/product/donor-source"
ARCHIVE_MANIFEST = ARCHIVE_ROOT / "source-manifests.json"
FEATURE_MANIFEST = ARCHIVE_ROOT / "feature-dispositions.json"
VME_TOOL_SOURCE = ARCHIVE_ROOT / "vme-backend/bridge_orchestrator_tools.py"
APPLICATION_CATALOG = ROOT / "config/product/application-services.json"

QUALIFICATION_BY_STATE = {
    "composed": "production_qualified",
    "conditionally_composed": "conditionally_qualified",
    "implementation_only": "implementation_present_uncomposed",
    "intentionally_rejected": "intentional_decision",
    "intentionally_retired": "intentional_decision",
    "missing": "adaptation_required",
    "partial": "adaptation_required",
}


@dataclass(frozen=True)
class Decision:
    disposition: str
    state: str
    target: str
    authorities: tuple[str, ...]
    gap: str | None
    basis: str


def decision(
    disposition: str,
    state: str,
    target: str,
    authorities: tuple[str, ...],
    *,
    gap: str | None,
    basis: str,
) -> Decision:
    return Decision(
        disposition=disposition,
        state=state,
        target=target,
        authorities=tuple(sorted(set(authorities))),
        gap=gap,
        basis=basis,
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _line_set_sha256(values: list[str]) -> str:
    digest = hashlib.sha256()
    for value in sorted(values):
        digest.update(value.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _frontmatter(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---":
        raise RuntimeError(f"missing frontmatter: {path}")
    result: dict[str, str] = {}
    for line in lines[1:]:
        if line == "---":
            break
        key, separator, value = line.partition(":")
        if separator:
            result[key.strip()] = value.strip()
    if not result.get("description") and not result.get("summary"):
        raise RuntimeError(f"missing frontmatter description: {path}")
    return result


def _vme_tool_catalog(path: Path) -> dict[str, dict[str, Any]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    values: list[ast.expr] = []
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "TOOL_DEFINITIONS"
        ):
            values.append(node.value)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "TOOL_DEFINITIONS"
            for target in node.targets
        ):
            values.append(node.value)
    if len(values) != 1 or not isinstance(values[0], ast.Dict):
        raise RuntimeError("Linux VME TOOL_DEFINITIONS must be one static dictionary")
    catalog: dict[str, dict[str, Any]] = {}
    for key_node, value_node in zip(values[0].keys, values[0].values, strict=True):
        if not isinstance(key_node, ast.Constant) or not isinstance(key_node.value, str):
            raise RuntimeError("Linux VME tool IDs must be static strings")
        if not isinstance(value_node, ast.Dict):
            raise RuntimeError("Linux VME tool definitions must be static dictionaries")
        fields: dict[str, Any] = {}
        for field_node, item_node in zip(
            value_node.keys, value_node.values, strict=True
        ):
            if not isinstance(field_node, ast.Constant) or not isinstance(
                field_node.value, str
            ):
                continue
            if field_node.value == "input_schema":
                continue
            try:
                fields[field_node.value] = ast.literal_eval(item_node)
            except (ValueError, TypeError):
                continue
        if key_node.value in catalog:
            raise RuntimeError(f"duplicate Linux VME tool ID: {key_node.value}")
        if not isinstance(fields.get("description"), str):
            raise RuntimeError(f"Linux VME tool lacks a description: {key_node.value}")
        catalog[key_node.value] = fields
    return catalog


TTS_PACKAGE_PATHS = (
    "use-tts-server/SKILL.md",
    "use-tts-server/agents/openai.yaml",
    "use-tts-server/references/api.md",
    "use-tts-server/references/models.md",
    "use-tts-server/references/safety.md",
    "use-tts-server/scripts/tts_api.py",
)

OMNI_PACKAGE_PATHS = {
    "omni-audio-api-skill-package": (
        "omni-audio-api/SKILL.md",
        "omni-audio-api/agents/openai.yaml",
        "omni-audio-api/references/minimax-music3.md",
        "omni-audio-api/scripts/omni_audio_api.py",
    ),
    "omni-capability-audit-skill-package": (
        "omni-capability-audit/SKILL.md",
        "omni-capability-audit/agents/openai.yaml",
        "omni-capability-audit/references/audit-runbook.md",
    ),
    "omni-comfy-api-skill-package": (
        "omni-comfy-api/SKILL.md",
        "omni-comfy-api/agents/openai.yaml",
        "omni-comfy-api/references/lifecycle-and-updates.md",
        "omni-comfy-api/references/models-and-nodes.md",
        "omni-comfy-api/references/workflows-and-gpus.md",
        "omni-comfy-api/scripts/omni_comfy_api.py",
    ),
    "omni-comfy-testing-skill-package": (
        "omni-comfy-testing/SKILL.md",
        "omni-comfy-testing/agents/openai.yaml",
        "omni-comfy-testing/references/capability-runbook.md",
        "omni-comfy-testing/references/model-matrix.md",
    ),
    "omni-gpu-orchestration-skill-package": (
        "omni-gpu-orchestration/SKILL.md",
        "omni-gpu-orchestration/agents/openai.yaml",
        "omni-gpu-orchestration/references/placement-strategies.md",
    ),
    "omni-model-api-skill-package": (
        "omni-model-api/SKILL.md",
        "omni-model-api/agents/openai.yaml",
    ),
}

OMNI_CHAT_PATHS = (
    "chat_sessions.py",
    "omni_worker.py",
    "routers/chat_sessions_routes.py",
    "routers/workers.py",
)

VME_PROMPT_PATHS = (
    "critic_validator.md",
    "effects_designer.md",
    "gpu_model_operator.md",
    "local_endpoint_operator.md",
    "music_video_planner.md",
    "omni_media_generator.md",
    "timeline_json_builder.md",
    "tts_script_writer.md",
    "video_director.md",
)

APP = ("config/product/application-services.json",)
ROUTING = (
    "src/agent_rocko/harness_routing.py",
    "src/agent_rocko/mediated_application_services.py",
)
TTS = (*APP, "src/agent_rocko/tts_application_services.py")
OMNI = (*APP, "src/agent_rocko/omni_application_services.py")
COMFY = (
    *APP,
    "src/agent_rocko/comfy_application_services.py",
    "src/agent_rocko/comfy_workflow_runtime.py",
)
VME = (*APP, "src/agent_rocko/vme_application_services.py")
VME_RENDER = (*VME, "src/agent_rocko/vme_render_runtime.py")
RESOURCES = (
    *APP,
    "src/agent_rocko/global_resource_broker.py",
    "src/agent_rocko/resource_authority.py",
)
ORCHESTRATION = (
    *APP,
    *ROUTING,
    "src/agent_rocko/orchestrator_application_services.py",
)


PACKAGE_DECISIONS = {
    "tts.skill-package.use-tts-server": decision(
        "adapt",
        "composed",
        "creative.tts-operation is the AR-owned speech-operation skill over tts.manage, tts.synthesize, tts.transcribe, immutable artifacts, and the single authenticated ingress.",
        (*TTS, *ROUTING),
        gap=None,
        basis="The reviewed native skill carries discovery, schema/voice selection, dry-run, job/output verification, chunk edit/recovery, subtitle, resource, and cleanup rules. It uses the tts.observe read plane and returns effects to the master approval boundary; donor port/path/helper assumptions remain correctly inert.",
    ),
    "omni.skill-package.omni-audio-api": decision(
        "adapt",
        "conditionally_composed",
        "creative.omni-audio is the typed AR Omni-audio skill over omni.manage, omni.generate, artifacts, operations, and qualified optional engine packs.",
        (*OMNI, *ROUTING),
        gap=None,
        basis="The reviewed native skill distinguishes engine families and covers schema/readiness, placement, LoRA, generation, artifact verification, composition handoff, timeout recovery, and exact cleanup. Execution truth remains conditional on each optional engine pack rather than on the old gateway.",
    ),
    "omni.skill-package.omni-capability-audit": decision(
        "adapt",
        "composed",
        "creative.omni-capability-audit provides bounded independent review over implementation truth, operations, logs, resources, catalogs, artifacts, and qualification receipts.",
        (*ROUTING, "src/agent_rocko/orchestrator_application_services.py"),
        gap=None,
        basis="The reviewed native skill preserves the donor runbook's staged state distinctions, one-family/one-frontier discipline, evidence requirements, defect ownership, and cleanup proof under reviewer.independent without granting effect authority.",
    ),
    "omni.skill-package.omni-comfy-api": decision(
        "adapt",
        "conditionally_composed",
        "creative.comfy-operation is the AR Comfy operation skill over comfy.manage, comfy.workflows, component transactions, resources, and immutable artifacts.",
        (*COMFY, *ROUTING),
        gap=None,
        basis="The reviewed native skill covers exact workflow discovery/materialization/compile, dependency and placement gates, model/node/instance effects through master approval, output verification, timeout recovery, and exact cleanup. Runtime use remains conditional on a qualified Comfy pack.",
    ),
    "omni.skill-package.omni-comfy-testing": decision(
        "adapt",
        "conditionally_composed",
        "creative.comfy-qualification is the evidence-bearing AR Comfy qualification skill over workflow, model, node, artifact, resource, and cleanup authorities.",
        (*COMFY, *ROUTING),
        gap=None,
        basis="The reviewed native skill requires exact fixtures/dependencies, compile and placement gates, bounded smoke/quality/frontier progression, objective plus perceptual evidence, classification, and cleanup. Actual cases remain conditional on installed packs and do not reuse donor results as current proof.",
    ),
    "omni.skill-package.omni-gpu-orchestration": decision(
        "unify",
        "composed",
        "creative.gpu-placement converges placement guidance into the single H2 resource broker, engine analyzers, model fleet, and creator observation route.",
        (*OMNI, *RESOURCES, *ROUTING),
        gap=None,
        basis="The reviewed native skill explicitly distinguishes single GPU, component placement, staged execution, compatible sharding, parallel workers, and bounded CPU offload, with fresh-state admission, host-memory gates, post-load verification, and exact cleanup. No second scheduler is introduced.",
    ),
    "omni.skill-package.omni-model-api": decision(
        "adapt",
        "conditionally_composed",
        "creative.omni-model is the AR standalone-multimodal-model skill over omni.manage, omni.generate, resources, operations, and immutable artifacts.",
        (*OMNI, *RESOURCES, *ROUTING),
        gap=None,
        basis="The reviewed native skill covers live modality/readiness truth, no-weight analysis, supported placement/sharding/offload, exact lifecycle, timeout reconciliation, result verification, and cleanup. Execution remains conditional on the independently qualified pack for the selected family.",
    ),
    "omni.chat.sessions-and-model-playground": decision(
        "unify",
        "conditionally_composed",
        "Direct model testing uses the labeled Models Playground; agentic creator assistance uses durable creator sub-orchestrators and creative.omni-model/creative.omni-audio planning routes.",
        (
            *OMNI,
            *ORCHESTRATION,
            "src/agent_rocko/conversation_authority.py",
            "src/agent_rocko/model_harness_runtime.py",
        ),
        gap=None,
        basis="AR intentionally separates stateless direct inference from durable agent conversations: Models Playground uses models.inference/OpenAI-compatible routing, while creator capsules own resume, stream, cancel, history, context, and selected Omni planning skills. Availability remains conditional on the selected model or engine route.",
    ),
}


VME_TOOL_DECISIONS = {
    "project.catalog": decision(
        "unify",
        "composed",
        "vme.projects?action=capabilities and vme.timeline?action=capabilities expose the current schema-bound project editing catalog.",
        VME,
        gap=None,
        basis="AR's typed VME capability documents replace the donor catalog without importing its bridge route.",
    ),
    "project.validate": decision(
        "unify",
        "composed",
        "Use VME project production_preview plus revisioned timeline preview and render preflight for AR-owned project validation.",
        VME,
        gap=None,
        basis="AR deliberately replaces arbitrary whole-project normalization with schema-bound production, timeline, and render previews against owned documents. This preserves useful validation while rejecting unknown-field and raw-source bypasses.",
    ),
    "project.patch.preview": decision(
        "retire",
        "intentionally_retired",
        "Replace generic JSON-pointer patch previews with schema-bound vme.timeline typed commands and revision checks.",
        VME,
        gap="The generic donor JSON-pointer patch surface is intentionally retired; no production alias or arbitrary patch executor will be added.",
        basis="Typed commands preserve useful preview behavior while preventing unknown paths, broad replacement, and schema-bypass mutations.",
    ),
    "project.clips.add.preview": decision(
        "unify",
        "composed",
        "vme.timeline?action=preview with typed clip commands performs non-writing clip-add previews against an exact project revision.",
        VME,
        gap=None,
        basis="The AR timeline authority supplies stable IDs, artifact references, validation, and conflict fencing rather than accepting donor raw paths.",
    ),
    "media.refs": decision(
        "unify",
        "composed",
        "artifacts.read plus vme.projects load expose authorized immutable media references and project bindings.",
        (*APP, "src/agent_rocko/product_application_services.py", *VME),
        gap=None,
        basis="AR replaces process-local path references with verified artifact identities available through the unified API.",
    ),
    "tts.dryrun": decision(
        "optional",
        "conditionally_composed",
        "tts.synthesize?action=dry_run estimates an exact TTS request without generating media when the selected engine contract is available.",
        TTS,
        gap=None,
        basis="The typed no-effect plan is production-composed; actual model availability remains an explicit optional-component condition.",
    ),
    "tts.status": decision(
        "unify",
        "composed",
        "tts.manage setup_status, status, environment, workers, and diagnostics expose bounded current TTS readiness.",
        TTS,
        gap=None,
        basis="AR owns current readiness through one typed service rather than the donor editor-companion bridge.",
    ),
    "tts.providers": decision(
        "unify",
        "composed",
        "creative.tts-operation composes provider, model, voice, parameter, readiness, and fallback truth from tts.manage and scoped settings.",
        (*TTS, "src/agent_rocko/settings_application_services.py"),
        gap=None,
        basis="AR's authoritative catalog, model capabilities/voices, setup status, environment, and scoped settings provide the complete semantic decision without reviving an editor-local companion response shape.",
    ),
    "tts.defaults": decision(
        "unify",
        "composed",
        "creative.tts-operation and vme.tts-narration-plan resolve effective TTS defaults through scoped settings, engine schemas, and project context.",
        (*TTS, "src/agent_rocko/settings_application_services.py", *VME),
        gap=None,
        basis="The native skills define project context then scoped settings then explicit engine-schema defaults, preserving a deterministic resolution order without creating a second VME-local settings authority.",
    ),
    "tts.models": decision(
        "unify",
        "composed",
        "tts.manage?action=catalog lists bounded engine/model contracts and current availability.",
        TTS,
        gap=None,
        basis="AR's catalog is the canonical replacement for companion and provider model enumeration.",
    ),
    "tts.voices": decision(
        "unify",
        "composed",
        "tts.manage?action=voices exposes current bounded voice records through the unified service.",
        TTS,
        gap=None,
        basis="The current TTS service preserves voice discovery without donor route execution.",
    ),
    "tts.schema": decision(
        "unify",
        "composed",
        "tts.manage?action=catalog and contracts.read expose exact current request schemas for all engines.",
        TTS,
        gap=None,
        basis="AR generated contracts and engine schemas supersede the donor schema route.",
    ),
    "tts.model.capabilities": decision(
        "unify",
        "composed",
        "tts.manage?action=model_capabilities returns exact capabilities for one selected model.",
        TTS,
        gap=None,
        basis="The AR action is a direct typed semantic replacement.",
    ),
    "tts.model.voices": decision(
        "unify",
        "composed",
        "tts.manage?action=model_voices returns exact voices for one selected model.",
        TTS,
        gap=None,
        basis="The AR action is a direct typed semantic replacement.",
    ),
    "tts.jobs": decision(
        "unify",
        "composed",
        "tts.manage?action=jobs lists bounded TTS jobs and normalized lifecycle state.",
        TTS,
        gap=None,
        basis="AR owns durable job projection and filtering rather than proxying donor memory state.",
    ),
    "tts.job.status": decision(
        "unify",
        "composed",
        "tts.manage?action=job reads one exact TTS job through the unified service.",
        TTS,
        gap=None,
        basis="The AR job identity and operation projection fully replace the donor job lookup.",
    ),
    "tts.generate.plan": decision(
        "optional",
        "conditionally_composed",
        "tts.synthesize?action=dry_run normalizes a generation request without starting work for a selected available engine.",
        TTS,
        gap=None,
        basis="Planning is composed and effect-free; executable generation remains conditional on a qualified installed engine.",
    ),
    "tts.timeline.generate.plan": decision(
        "unify",
        "composed",
        "vme.tts-narration-plan composes TTS dry-run, immutable output/timing artifacts, subtitles, and revisioned timeline preview for project-aware narration.",
        (*TTS, *VME, "src/agent_rocko/vme_transcription.py"),
        gap=None,
        basis="The reviewed native skill carries text/spoken separation, clip identity, defaults, duration segmentation, SRT policy, provider warnings, artifact verification, and typed preview while keeping each authority independently callable and observable.",
    ),
    "tts.assets.audit": decision(
        "unify",
        "composed",
        "creative.tts-operation uses TTS job manifests/verification, caller-scoped artifact inventory, and VME project references for generated-speech asset audits.",
        (*TTS, "src/agent_rocko/product_application_services.py", *VME),
        gap=None,
        basis="Missing output is established by job verification, project membership by immutable artifact references, and unreferenced caller-owned media by the curation/read plane. AR intentionally has no external raw-path class because such assets are not admitted.",
    ),
    "creator_suite.companions": decision(
        "unify",
        "composed",
        "capabilities.discover, components.read, system.health, and engine catalogs expose one product's optional creator capabilities.",
        (*APP, "src/agent_rocko/component_application_services.py"),
        gap=None,
        basis="Separate companion topology is superseded by unified AR capability and component truth while preserving optionality.",
    ),
    "tts.devices": decision(
        "unify",
        "composed",
        "tts.manage?action=devices and resources.read expose live bounded TTS and GPU capacity observations.",
        (*TTS, *RESOURCES),
        gap=None,
        basis="AR reads current device state through the singular resource plane.",
    ),
    "tts.gpu.place": decision(
        "unify",
        "composed",
        "creative.gpu-placement plans TTS placement through the global resource broker using exact estimates, reserves, leases, host headroom, and current devices.",
        (*TTS, *RESOURCES),
        gap=None,
        basis="The reviewed native skill preserves smallest-safe-fit selection and fresh-state checks while refusing arbitrary unsupported estimates; actual admission remains owned by the broker at approved load time.",
    ),
    "tts.model.manage": decision(
        "optional",
        "conditionally_composed",
        "tts.manage load, unload, and scale actions own confirmed worker/model lifecycle with H2 admission and cleanup.",
        (*TTS, *RESOURCES),
        gap=None,
        basis="Lifecycle semantics are production-composed and approval-bearing; runnable weight operations remain conditional on a qualified installed engine.",
    ),
    "omni.status": decision(
        "unify",
        "composed",
        "omni.manage?action=runtime_status reports current private Omni runtime readiness.",
        OMNI,
        gap=None,
        basis="AR's private-worker supervisor replaces the donor companion probe.",
    ),
    "omni.capabilities": decision(
        "unify",
        "composed",
        "omni.manage catalog/engine and omni.generate schema expose current engine and request capability truth.",
        OMNI,
        gap=None,
        basis="The 12-family AR catalog and typed schemas replace the donor capability and model endpoints.",
    ),
    "omni.workflows": decision(
        "optional",
        "conditionally_composed",
        "comfy.workflows catalog_list and catalog_search enumerate saved workflows when the optional Comfy component is available.",
        COMFY,
        gap=None,
        basis="The catalog semantics are composed; access to live Comfy content is an explicit optional dependency condition.",
    ),
    "omni.outputs": decision(
        "unify",
        "composed",
        "Expose generated Omni results through operations.read and caller-scoped immutable media/artifact curation rather than a donor output-directory browser.",
        (*OMNI, "src/agent_rocko/product_application_services.py"),
        gap=None,
        basis="Every admitted Omni result is operation-bound and imported into the canonical artifact/media plane with kind and media type. Retained donor directories are intentionally not a second output authority and therefore require no parity browser.",
    ),
    "omni.outputs.import.plan": decision(
        "unify",
        "composed",
        "vme.timeline?action=preview accepts verified artifact identities and previews timeline media commands without writing.",
        VME,
        gap=None,
        basis="AR replaces trusted-output-root path checks with immutable artifact validation and revisioned typed commands.",
    ),
    "omni.jobs": decision(
        "unify",
        "composed",
        "operations.read plus omni.generate?action=operation expose bounded durable Omni operation state.",
        (*OMNI, "src/agent_rocko/product_application_services.py"),
        gap=None,
        basis="Unified durable operations supersede the donor in-memory job list.",
    ),
    "omni.comfy.instances": decision(
        "optional",
        "conditionally_composed",
        "comfy.manage?action=instances lists private managed Comfy instances when the optional component is installed.",
        COMFY,
        gap=None,
        basis="This is an exact bounded read projection with an explicit component-availability condition.",
    ),
    "omni.ace_step.status": decision(
        "optional",
        "conditionally_composed",
        "omni.manage engine/worker_status reports ACE-Step component and private-worker state.",
        OMNI,
        gap=None,
        basis="The generic manager preserves engine-specific status while installability remains optional.",
    ),
    "omni.audio_lab.status": decision(
        "optional",
        "conditionally_composed",
        "omni.manage engine/worker_status reports Audio Lab component and private-worker state.",
        OMNI,
        gap=None,
        basis="The generic manager preserves engine-specific status while installability remains optional.",
    ),
    "omni.workflow.run.plan": decision(
        "optional",
        "conditionally_composed",
        "comfy.workflows analyze and compile validate a workflow request without queueing it when Comfy is available.",
        COMFY,
        gap=None,
        basis="AR's compiler is the no-effect equivalent; execution remains separately approved and optional.",
    ),
    "omni.ace_step.generate.plan": decision(
        "optional",
        "conditionally_composed",
        "omni.generate?action=dry_run validates ACE-Step generation parameters without starting GPU work.",
        OMNI,
        gap=None,
        basis="Typed ACE-Step planning is composed while the weighted runtime remains an optional pack.",
    ),
    "omni.audio_lab.generate.plan": decision(
        "optional",
        "conditionally_composed",
        "omni.generate?action=dry_run validates Audio Lab generation parameters without starting GPU work.",
        OMNI,
        gap=None,
        basis="Typed Audio Lab planning is composed while the weighted runtime remains an optional pack.",
    ),
    "omni.devices": decision(
        "unify",
        "composed",
        "resources.read plus omni.manage worker observations expose live GPUs and current Omni/Comfy placements.",
        (*OMNI, *RESOURCES),
        gap=None,
        basis="AR's singular resource plane provides the current device and ownership truth.",
    ),
    "omni.gpu.place": decision(
        "unify",
        "composed",
        "omni.manage?action=analyze and the H2 resource broker compute fit against engine estimates, reserves, placement families, and current capacity.",
        (*OMNI, *RESOURCES),
        gap=None,
        basis="The AR placement analyzer is the production replacement and does not create a second scheduler.",
    ),
    "omni.model.manage": decision(
        "optional",
        "conditionally_composed",
        "omni.manage load/unload and private-worker lifecycle actions provide confirmed model control with resource admission.",
        (*OMNI, *RESOURCES),
        gap=None,
        basis="The 12-family manager is composed; actual weighted lifecycle remains conditional on each qualified optional pack.",
    ),
    "omni.generate": decision(
        "optional",
        "conditionally_composed",
        "omni.generate submits exact typed engine requests through durable operations and immutable artifact import.",
        OMNI,
        gap=None,
        basis="The effect path is production-composed and approval-bearing; engine availability remains an explicit optional condition.",
    ),
    "omni.job.cancel": decision(
        "optional",
        "conditionally_composed",
        "operations.control and Omni's normalized cancellation adapter cancel one exact caller-owned operation.",
        (*OMNI, "src/agent_rocko/control_application_services.py"),
        gap=None,
        basis="Cancellation ownership is unified and fenced; a target job exists only when its optional engine operation is active.",
    ),
    "tq_server.probe": decision(
        "retire",
        "intentionally_retired",
        "Use models.catalog, models.manage, models.fleet, and system.health for AR-owned route and fleet truth.",
        (*APP, "src/agent_rocko/inference_fleet_status.py"),
        gap="The separate TQ Server companion profile and probe route are intentionally retired in the unified AR distro.",
        basis="AR is the product and model server; reviving a donor companion dependency would duplicate authority and topology.",
    ),
    "audio.generate.plan": decision(
        "unify",
        "composed",
        "vme.audio?action=dry_run normalizes AR-owned music/SFX generation without producing an artifact.",
        (*VME, "src/agent_rocko/vme_audio_generation.py"),
        gap=None,
        basis="The deterministic CPU-first VME audio planner is the typed semantic replacement.",
    ),
    "beats.manual.preview": decision(
        "unify",
        "composed",
        "vme.beats?action=manual_preview exposes the deterministic manual-BPM beat-map builder as a bounded no-effect action.",
        (
            *VME,
            "src/vme_core/manual_beat_map.py",
        ),
        gap=None,
        basis="The native action strictly validates BPM, duration, offset, and event bounds, performs no process or write, and returns the donor-compatible manual_grid_v1 map semantics through the unified API and specialist read tool.",
    ),
    "beats.analyze.preview": decision(
        "unify",
        "composed",
        "vme.beats?action=dry_run analyzes one verified audio artifact into a deterministic beat-map plan without starting the durable job.",
        (*VME, "src/agent_rocko/vme_beat_analysis.py"),
        gap=None,
        basis="AR replaces donor local paths with artifact identity and a bounded analysis contract.",
    ),
    "beat_reactors.apply.preview": decision(
        "unify",
        "composed",
        "vme.timeline?action=preview validates revision-checked beat-source/reactor commands without saving.",
        (*VME, "src/agent_rocko/vme_ffmpeg_compiler.py"),
        gap=None,
        basis="Typed timeline preview plus the qualified reactor compiler replace the donor raw project preview.",
    ),
    "render.estimate": decision(
        "unify",
        "composed",
        "vme.timeline render_preflight and vme.render analyze return bounded render readiness and estimates without launching FFmpeg.",
        VME_RENDER,
        gap=None,
        basis="The AR render contract and compiler preflight are the direct no-effect replacement.",
    ),
}


PROMPT_DECISIONS = {
    "critic_validator": decision(
        "adapt",
        "composed",
        "vme.critic-review is the VME-aware independent review skill under reviewer.independent with exact project, resource, artifact, preview, and render evidence.",
        (*VME, *ROUTING),
        gap=None,
        basis="The reviewed native skill preserves asset/dependency, mutation-preview, timeline consistency, readiness, actionable finding, severity, correction, and residual-risk criteria without activating the donor prompt or granting effect authority.",
    ),
    "effects_designer": decision(
        "adapt",
        "composed",
        "vme.effects-design is the bounded native effects skill over current effect, keyframe, transition, beat-reactor, and render capabilities.",
        (*VME, *ROUTING, "src/agent_rocko/vme_ffmpeg_compiler.py"),
        gap=None,
        basis="The reviewed skill requires exact IDs, scopes, parameters, bounds, easing, beat trigger/response details, reversibility, render-only disclosure, and visual-intensity warnings while rejecting unsupported filters and targets.",
    ),
    "gpu_model_operator": decision(
        "adapt",
        "composed",
        "creative.gpu-placement provides effect-separated GPU/model planning using live resources, placement analysis, and master-approved lifecycle actions.",
        (*RESOURCES, *OMNI, *TTS, *ROUTING),
        gap=None,
        basis="The reviewed skill requires live UUID/device and host facts, exact estimates, reserves, supported strategy selection, fresh admission, post-load verification, timeout handling, and exact task-owned cleanup; lifecycle effects remain at the master boundary.",
    ),
    "local_endpoint_operator": decision(
        "adapt",
        "composed",
        "vme.local-endpoint-diagnostics is the native local-route diagnostics skill over models.fleet, inference contracts, and current route fingerprints.",
        (*APP, *ROUTING, "src/agent_rocko/inference_fleet_status.py"),
        gap=None,
        basis="The reviewed skill carries live fingerprint/lifecycle/capacity/context/modality/tool checks, retry-safe warnings, local validation, context reserve, and credential/private-endpoint exclusions without starting a model merely to probe it.",
    ),
    "music_video_planner": decision(
        "adapt",
        "composed",
        "vme.music-video-plan is the native planning skill over audio artifacts, manual/artifact beat analysis, reactors, timeline preview, and render preflight.",
        (*VME, *ROUTING, "src/agent_rocko/vme_beat_analysis.py"),
        gap=None,
        basis="The reviewed skill preserves primary-audio selection, placement/normalization, BPM/offset/division/attack/release, feasible cuts, typed reactors, staged operation separation, and missing-audio/timing warnings.",
    ),
    "omni_media_generator": decision(
        "adapt",
        "conditionally_composed",
        "vme.omni-media-plan is the creator specialist skill that plans Omni/Comfy generation, observes optional readiness, and hands immutable artifacts to VME.",
        (*OMNI, *COMFY, *ORCHESTRATION),
        gap=None,
        basis="The reviewed skill binds prompt/negative prompt, size/duration, seed, output, named workflow/capability, dry-run/compile, readiness warnings, immutable artifact verification, and revisioned VME preview. Execution remains conditional on optional packs.",
    ),
    "timeline_json_builder": decision(
        "reject",
        "intentionally_rejected",
        "Use schema-bound VME timeline commands with stable identities, exact allowed fields, revision fencing, and no arbitrary JSON fallback.",
        VME,
        gap="The prompt's generic JSON-patch surface and instruction to place unknown fields into a nearby metadata object are intentionally rejected as schema-bypass behavior.",
        basis="Useful timing/edit intent is already expressed through typed commands; activating this prompt would reintroduce precarious mutation and guessed schema semantics.",
    ),
    "tts_script_writer": decision(
        "adapt",
        "composed",
        "vme.tts-narration-plan is the native narration skill over TTS schemas, scoped defaults, timing/caption artifacts, transcription, and timeline preview.",
        (*TTS, *VME, *ROUTING),
        gap=None,
        basis="The reviewed skill preserves visible-versus-spoken text, clip identity, deterministic defaults, provider-specific params, availability warnings, duration segmentation, SRT/source-guided policy, artifact verification, and typed timeline preview.",
    ),
    "video_director": decision(
        "adapt",
        "composed",
        "vme.video-direction is the native direction skill over authorized project/media context, typed timeline plans, generation handoffs, and render preflight.",
        (*VME, *ORCHESTRATION),
        gap=None,
        basis="The reviewed skill preserves goal/project/media grounding, stable identities, concise operations, stage separation, missing-input/provider warnings, preview-before-confirmation, and output dimensions while rejecting raw patches, shell, and filesystem work.",
    ),
}


def _entry(
    *,
    record_id: str,
    donor: str,
    kind: str,
    description: str,
    payload_id: str,
    group_ids: tuple[str, ...],
    source_paths: tuple[str, ...],
    source_symbols: tuple[str, ...],
    selected: Decision,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "record_id": record_id,
        "donor": donor,
        "kind": kind,
        "description": description,
        "source_binding": {
            "payload_id": payload_id,
            "feature_disposition_group_ids": sorted(group_ids),
            "source_paths": sorted(source_paths),
            "source_symbols": sorted(source_symbols),
        },
        "preliminary_disposition": selected.disposition,
        "semantic_target": selected.target,
        "production_equivalent_state": selected.state,
        "qualification_state": QUALIFICATION_BY_STATE[selected.state],
        "production_composed_equivalent": selected.state
        in {"composed", "conditionally_composed"},
        "authority_paths": list(selected.authorities),
        "exact_gap": selected.gap,
        "decision_basis": selected.basis,
        "donor_alias_added": False,
        "donor_execution_enabled": False,
        "donor_prompt_assembly_enabled": False,
        "donor_routing_enabled": False,
    }


def _creative_entries(
    archive: DonorSourceArchive,
    dispositions: DonorFeatureDispositionLedger,
) -> list[dict[str, Any]]:
    groups = dispositions.group_map
    if tuple(groups["tts-donor-skill-package"].source_paths) != TTS_PACKAGE_PATHS:
        raise RuntimeError("TTS skill-package source scope drifted")
    for group_id, paths in OMNI_PACKAGE_PATHS.items():
        if tuple(groups[group_id].source_paths) != paths:
            raise RuntimeError(f"Omni skill-package source scope drifted: {group_id}")
    if tuple(groups["vme-linux-ai-role-prompts"].source_paths) != VME_PROMPT_PATHS:
        raise RuntimeError("Linux VME prompt source scope drifted")

    entries: list[dict[str, Any]] = []
    tts_frontmatter = _frontmatter(
        ARCHIVE_ROOT / "tts-skills/use-tts-server/SKILL.md"
    )
    entries.append(
        _entry(
            record_id="tts.skill-package.use-tts-server",
            donor="tts",
            kind="skill_package",
            description=tts_frontmatter["description"],
            payload_id="tts-skills",
            group_ids=("tts-donor-skill-package",),
            source_paths=TTS_PACKAGE_PATHS,
            source_symbols=(),
            selected=PACKAGE_DECISIONS["tts.skill-package.use-tts-server"],
        )
    )
    for group_id, paths in OMNI_PACKAGE_PATHS.items():
        package_name = paths[0].split("/", 1)[0]
        record_id = f"omni.skill-package.{package_name}"
        frontmatter = _frontmatter(ARCHIVE_ROOT / "omni-skills" / paths[0])
        entries.append(
            _entry(
                record_id=record_id,
                donor="omni",
                kind="skill_package",
                description=frontmatter["description"],
                payload_id="omni-skills",
                group_ids=(group_id,),
                source_paths=paths,
                source_symbols=(),
                selected=PACKAGE_DECISIONS[record_id],
            )
        )
    entries.append(
        _entry(
            record_id="omni.chat.sessions-and-model-playground",
            donor="omni",
            kind="chat_behavior",
            description="Stateful multi-turn Omni model chat, streaming and cancellation, OpenAI-compatible projection, and model-specific multimodal worker dispatch.",
            payload_id="omni-backend",
            group_ids=(
                "omni-control-authorities",
                "omni-chat-session-routes",
                "omni-engine-worker-source",
                "omni-worker-routes",
            ),
            source_paths=OMNI_CHAT_PATHS,
            source_symbols=(),
            selected=PACKAGE_DECISIONS[
                "omni.chat.sessions-and-model-playground"
            ],
        )
    )

    catalog = _vme_tool_catalog(VME_TOOL_SOURCE)
    if set(catalog) != set(VME_TOOL_DECISIONS):
        missing = sorted(set(catalog) - set(VME_TOOL_DECISIONS))
        surplus = sorted(set(VME_TOOL_DECISIONS) - set(catalog))
        raise RuntimeError(
            f"Linux VME tool decision coverage differs: missing={missing}, surplus={surplus}"
        )
    for tool_id, metadata in catalog.items():
        entries.append(
            _entry(
                record_id=f"vme-linux.tool.{tool_id}",
                donor="vme-linux",
                kind="orchestrator_tool",
                description=metadata["description"],
                payload_id="vme-backend",
                group_ids=("vme-ai-beats-models-providers-and-orchestration",),
                source_paths=("bridge_orchestrator_tools.py",),
                source_symbols=(tool_id,),
                selected=VME_TOOL_DECISIONS[tool_id],
            )
        )
    for source_path in VME_PROMPT_PATHS:
        frontmatter = _frontmatter(ARCHIVE_ROOT / "vme-ai-prompts" / source_path)
        prompt_id = frontmatter.get("id")
        if prompt_id != Path(source_path).stem or prompt_id not in PROMPT_DECISIONS:
            raise RuntimeError(f"Linux VME prompt identity drifted: {source_path}")
        entries.append(
            _entry(
                record_id=f"vme-linux.prompt.{prompt_id}",
                donor="vme-linux",
                kind="role_prompt",
                description=frontmatter["summary"],
                payload_id="vme-ai-prompts",
                group_ids=("vme-linux-ai-role-prompts",),
                source_paths=(source_path,),
                source_symbols=(),
                selected=PROMPT_DECISIONS[prompt_id],
            )
        )
    entries.sort(key=lambda item: item["record_id"])
    if len(entries) != 63 or len({item["record_id"] for item in entries}) != 63:
        raise RuntimeError("creative behavioral item coverage must be exactly 63")
    return entries


def _aggregate_truth(
    tq_ledger: HarnessBehaviorDispositionLedger,
    creative_entries: list[dict[str, Any]],
) -> dict[str, Any]:
    tq_summary = tq_ledger.summary()
    dispositions = Counter(tq_summary["preliminary_disposition_counts"])
    states = Counter(tq_summary["production_equivalent_state_counts"])
    qualifications = Counter(tq_summary["qualification_state_counts"])
    for entry in creative_entries:
        dispositions[entry["preliminary_disposition"]] += 1
        states[entry["production_equivalent_state"]] += 1
        qualifications[entry["qualification_state"]] += 1
    return {
        "semantic_item_count": len(tq_ledger.entries) + len(creative_entries),
        "tq_delegated_item_count": len(tq_ledger.entries),
        "creative_item_count": len(creative_entries),
        "donor_item_counts": {
            "omni": sum(item["donor"] == "omni" for item in creative_entries),
            "tq": len(tq_ledger.entries),
            "tts": sum(item["donor"] == "tts" for item in creative_entries),
            "vme-linux": sum(
                item["donor"] == "vme-linux" for item in creative_entries
            ),
        },
        "kind_counts": {
            **tq_summary["kind_counts"],
            **dict(
                sorted(Counter(item["kind"] for item in creative_entries).items())
            ),
        },
        "preliminary_disposition_counts": dict(sorted(dispositions.items())),
        "production_equivalent_state_counts": dict(sorted(states.items())),
        "qualification_state_counts": dict(sorted(qualifications.items())),
        "production_composed_equivalent_count": (
            tq_summary["production_composed_equivalent_count"]
            + sum(
                item["production_composed_equivalent"] for item in creative_entries
            )
        ),
        "production_gap_count": tq_summary["production_gap_count"]
        + sum(item["exact_gap"] is not None for item in creative_entries),
        "authority_bound_item_count": tq_summary["authority_bound_entry_count"]
        + sum(bool(item["authority_paths"]) for item in creative_entries),
    }


def build() -> dict[str, Any]:
    tq_ledger = HarnessBehaviorDispositionLedger(TQ_ROOT)
    archive = DonorSourceArchive(ARCHIVE_ROOT)
    dispositions = DonorFeatureDispositionLedger(archive)
    creative_entries = _creative_entries(archive, dispositions)
    policy = default_harness_routing_policy()
    projections = specialist_read_projection_inventory()
    tq_raw = json.loads(TQ_LEDGER.read_text(encoding="utf-8"))
    tq_profiles = [item for item in tq_ledger.entries if item.kind == "profile"]
    tq_skills = [
        item
        for item in tq_ledger.entries
        if item.kind in {"maintained_skill", "curated_skill"}
    ]
    vme_catalog = _vme_tool_catalog(VME_TOOL_SOURCE)
    relevant_payload_ids = (
        "omni-backend",
        "omni-skills",
        "tts-skills",
        "vme-ai-prompts",
        "vme-backend",
    )
    payloads = {
        payload_id: {
            "aggregate_sha256": archive.payload_map[payload_id].aggregate_sha256,
            "file_count": archive.payload_map[payload_id].file_count,
            "total_bytes": archive.payload_map[payload_id].total_bytes,
        }
        for payload_id in relevant_payload_ids
    }
    result = {
        "schema_version": 1,
        "index_id": "agent-rocko.four-donor-behavior-dispositions/1",
        "recorded_at": "2026-08-31",
        "allowed_preliminary_dispositions": [
            "adapt",
            "optional",
            "reject",
            "retire",
            "unify",
        ],
        "allowed_production_equivalent_states": [
            "composed",
            "conditionally_composed",
            "implementation_only",
            "intentionally_rejected",
            "intentionally_retired",
            "missing",
            "partial",
        ],
        "allowed_qualification_states": [
            "adaptation_required",
            "conditionally_qualified",
            "implementation_present_uncomposed",
            "intentional_decision",
            "production_qualified",
        ],
        "invariants": {
            "donor_aliases_added": False,
            "donor_execution_enabled": False,
            "donor_prompt_assembly_enabled": False,
            "donor_routing_enabled": False,
            "production_composition_changed_by_index": False,
            "semantic_decisions_enable_behavior": False,
            "windows_vme_included": False,
        },
        "source_authorities": {
            "tq_behavior_ledger": {
                "path": "config/product/harness-library/full-behavior-semantic-dispositions.json",
                "sha256": _sha256(TQ_LEDGER),
                "ledger_id": tq_raw["ledger_id"],
                "schema_version": tq_raw["schema_version"],
                "item_count": len(tq_ledger.entries),
                "record_ids_sha256": _line_set_sha256(
                    [item.record_id for item in tq_ledger.entries]
                ),
            },
            "creative_source_archive": {
                "path": "config/product/donor-source/source-manifests.json",
                "sha256": _sha256(ARCHIVE_MANIFEST),
                "archive_id": archive.manifest["archive_id"],
                "payload_count": len(archive.payloads),
                "file_count": archive.file_count,
                "relevant_payloads": payloads,
            },
            "creative_feature_dispositions": {
                "path": "config/product/donor-source/feature-dispositions.json",
                "sha256": _sha256(FEATURE_MANIFEST),
                "ledger_id": dispositions.manifest["ledger_id"],
                "group_count": len(dispositions.groups),
                "covered_file_count": dispositions.covered_file_count,
            },
            "linux_vme_tool_catalog": {
                "payload_id": "vme-backend",
                "source_path": "bridge_orchestrator_tools.py",
                "source_sha256": _sha256(VME_TOOL_SOURCE),
                "tool_count": len(vme_catalog),
                "tool_ids_sha256": _line_set_sha256(list(vme_catalog)),
                "tool_metadata_sha256": _canonical_sha256(vme_catalog),
                "repository_path_at_transfer": "E:/video-maker-editor",
            },
        },
        "production_basis": {
            "application_service_catalog_path": "config/product/application-services.json",
            "application_service_catalog_sha256": _sha256(APPLICATION_CATALOG),
            "harness_routing_policy_id": policy.policy_id,
            "harness_routing_policy_version": policy.version,
            "harness_routing_policy_sha256": policy.policy_sha256,
            "harness_role_count": len(policy.roles),
            "harness_skill_count": len(policy.skills),
            "harness_phase_count": len(policy.phase_routes),
            "specialist_read_projection_count": len(projections),
            "specialist_read_projection_sha256": _canonical_sha256(projections),
            "tq_profile_count": len(tq_profiles),
            "tq_profile_production_composed_equivalent_count": sum(
                item.production_composed_equivalent for item in tq_profiles
            ),
            "tq_skill_count": len(tq_skills),
            "tq_skill_production_composed_equivalent_count": sum(
                item.production_composed_equivalent for item in tq_skills
            ),
            "whole_donor_prompt_parity_inferred": False,
        },
        "scope": {
            "tq": {
                "semantic_item_count": 349,
                "delegated_by_exact_hash_reference": True,
            },
            "tts": {"skill_package_count": 1, "skill_package_file_count": 6},
            "omni": {
                "skill_package_count": 6,
                "skill_package_file_count": 22,
                "chat_behavior_count": 1,
                "chat_source_file_count": 4,
            },
            "vme_linux": {
                "orchestrator_tool_count": 46,
                "role_prompt_count": 9,
                "windows_vme_included": False,
            },
        },
        "aggregate_truth": _aggregate_truth(tq_ledger, creative_entries),
        "creative_entries": creative_entries,
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    raw = (json.dumps(build(), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_bytes() != raw:
            raise SystemExit("four-donor behavior index is not deterministic/current")
        return
    OUTPUT.write_bytes(raw)
    print(hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
