"""Regenerate the reviewed full TQ behavior disposition ledger.

This is an intentionally explicit maintenance utility.  Every retained record
ID must occur in exactly one declaration below; there is no prefix, category,
or name-similarity fallback.  The generated ledger remains non-executing and
keeps the exact source snapshots already bound to the donor archives.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "config/product/harness-library/full-behavior-semantic-dispositions.json"


@dataclass(frozen=True)
class Decision:
    disposition: str
    state: str
    qualification: str
    target: str
    authorities: tuple[str, ...]
    gap: str | None
    basis: str


def decision(
    disposition: str,
    state: str,
    target: str,
    authorities: tuple[str, ...] = (),
    *,
    gap: str | None = None,
    basis: str,
) -> Decision:
    qualification = {
        "composed": "production_qualified",
        "conditionally_composed": "conditionally_qualified",
        "implementation_only": "implementation_present_uncomposed",
        "intentionally_rejected": "intentional_decision",
        "intentionally_retired": "intentional_decision",
        "missing": "adaptation_required",
        "partial": "adaptation_required",
    }[state]
    return Decision(
        disposition,
        state,
        qualification,
        target,
        tuple(sorted(set(authorities))),
        gap,
        basis,
    )


def main() -> None:
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    entries = ledger["entries"]
    source_ids = {entry["record_id"] for entry in entries}
    assigned: dict[str, Decision] = {}

    def assign(kind: str, ids: str, selected: Decision) -> None:
        prefix = "tool." if kind == "tool" else f"{kind}."
        for source_id in ids.split():
            record_id = prefix + source_id
            if record_id not in source_ids:
                raise RuntimeError(f"unknown retained record in decision map: {record_id}")
            if record_id in assigned:
                raise RuntimeError(f"duplicate retained record decision: {record_id}")
            assigned[record_id] = selected

    app_catalog = ("config/product/application-services.json",)
    browser = ("src/agent_rocko/browser_control.py", *app_catalog)
    canvas = (
        "src/agent_rocko/canvas_application_services.py",
        "src/agent_rocko/canvas_authority.py",
        *app_catalog,
    )
    comfy = (
        "src/agent_rocko/comfy_application_services.py",
        "src/agent_rocko/comfy_workflow_runtime.py",
        *app_catalog,
    )
    components = (
        "src/agent_rocko/component_application_services.py",
        "src/agent_rocko/optional_components.py",
        *app_catalog,
    )
    harness = (
        "src/agent_rocko/harness_routing.py",
        "src/agent_rocko/orchestrator_fabric.py",
        *app_catalog,
    )
    history = (
        "src/agent_rocko/context_checkpoint.py",
        "src/agent_rocko/historical_archive.py",
        *app_catalog,
    )
    inference = (
        "src/agent_rocko/inference_model_fleet.py",
        "src/agent_rocko/model_harness_runtime.py",
        *app_catalog,
    )
    repository = (
        "src/agent_rocko/mediated_tool_builtin.py",
        "src/agent_rocko/repository_vertical_slice.py",
    )
    self_build = (
        "src/agent_rocko/production_self_build.py",
        "src/agent_rocko/self_build_qualification.py",
        *app_catalog,
    )
    workspaces = (
        "src/agent_rocko/workspace_experiments.py",
        "src/agent_rocko/workspace_experiment_application_services.py",
        *app_catalog,
    )
    publications = (
        "src/agent_rocko/git_publication_authority.py",
        "src/agent_rocko/git_publication_application_services.py",
        "src/agent_rocko/mediated_git_publication.py",
        *app_catalog,
    )
    tts = ("src/agent_rocko/tts_application_services.py", *app_catalog)
    omni = ("src/agent_rocko/omni_application_services.py", *app_catalog)
    vme = (
        "src/agent_rocko/vme_application_services.py",
        "src/agent_rocko/vme_render_runtime.py",
        *app_catalog,
    )

    # Tools: unified application discovery and Canvas.
    assign(
        "tool",
        "app_capabilities_list app_mesh_summary",
        decision(
            "unify",
            "composed",
            "capabilities.discover and product.state replace sibling-app probing with one AR capability/state directory.",
            ("src/agent_rocko/product_application_services.py", *app_catalog),
            basis="The unified product exposes exact capability contracts and availability without launching or probing sibling distros.",
        ),
    )
    assign(
        "tool",
        "app_capability_select",
        decision(
            "retire",
            "intentionally_retired",
            "Direct selection of an AR capability by exact capability_id.",
            app_catalog,
            gap="The old sibling-app recommendation heuristic is deliberately absent because all four donors are one product.",
            basis="A unified product must route to typed capabilities rather than guess which sibling application should own a task.",
        ),
    )
    assign(
        "tool",
        "canvas_manifest_compile canvas_manifest_preview",
        decision(
            "adapt",
            "partial",
            "canvases.manage revision-checks typed Canvas entries but has no donor manifest compiler/preview facade.",
            canvas,
            gap="The exact donor display-manifest compiler and digest-only preview have not been adapted to the AR Canvas contract.",
            basis="AR owns typed Canvas state and revisions; only the donor convenience compiler remains unbound.",
        ),
    )
    assign(
        "tool",
        "canvas_open_artifact",
        decision(
            "unify",
            "partial",
            "canvases.manage can attach verified artifact references to a capsule Canvas.",
            canvas,
            gap="No one-call mediated projection yet converts an arbitrary workspace path into a verified artifact and Canvas attachment.",
            basis="AR deliberately separates artifact verification from Canvas mutation instead of trusting a local path string.",
        ),
    )
    assign(
        "tool",
        "canvas_open_local_url",
        decision(
            "adapt",
            "partial",
            "canvases.manage external_url references plus browser.control private_exact navigation.",
            (*canvas, *browser),
            gap="AR has no one-call gateway that proves a loopback application is AR-owned before attaching its URL to Canvas.",
            basis="The useful local-page display concept is retained, but process and URL ownership must remain explicit.",
        ),
    )

    # Tools: ComfyUI is optional but its AR runtime and workflow authorities are real.
    assign(
        "tool",
        "comfyui_status comfyui_instance",
        decision(
            "optional",
            "conditionally_composed",
            "comfy.manage owns exact private-instance discovery, lifecycle, status, nodes, and installed-model state.",
            comfy,
            basis="The behavior is production-composed when the qualified optional ComfyUI pack is installed.",
        ),
    )
    assign(
        "tool",
        "comfyui_compile",
        decision(
            "optional",
            "conditionally_composed",
            "comfy.workflows analyze/compile/catalog materialization uses the AR symbolic compiler and live schemas.",
            ("src/agent_rocko/comfy_symbolic_compiler.py", *comfy),
            basis="AR retained deterministic symbolic compilation and does not require models to hand-author transport JSON.",
        ),
    )
    assign(
        "tool",
        "comfyui_workflow",
        decision(
            "optional",
            "conditionally_composed",
            "comfy.workflows owns catalog revisions, submit, status, events, cancellation, and immutable outputs.",
            comfy,
            basis="The typed workflow service covers the donor saved-workflow intent when ComfyUI is installed.",
        ),
    )
    assign(
        "tool",
        "comfyui_execution",
        decision(
            "optional",
            "partial",
            "comfy.workflows owns submit, single-job status/events, and exact cancellation.",
            comfy,
            gap="Batch/all cancellation, bounded wait_job polling, queue/history enumeration and cleanup, interruption, and unload-model actions are not equivalent AR workflow actions.",
            basis="The core job boundary exists, but the broader donor execution-control matrix remains explicit work.",
        ),
    )
    assign(
        "tool",
        "comfyui_discovery comfyui_maintenance",
        decision(
            "optional",
            "partial",
            "comfy.manage discovery plus components.manage reviewed optional-component lifecycle.",
            (*comfy, *components),
            gap="Remote manager/Hugging Face searches and per-custom-node update, enable, disable, reinstall, fix, and uninstall semantics are not all present.",
            basis="AR has live node/model discovery and guarded pack lifecycle, but it does not overstate the donor's broader extension manager.",
        ),
    )
    assign(
        "tool",
        "comfyui_input comfyui_output comfyui_preview",
        decision(
            "optional",
            "partial",
            "comfy.workflows and artifacts.read/manage mediate verified inputs and immutable completed outputs.",
            (*comfy, "src/agent_rocko/product_artifacts.py"),
            gap="Dedicated staged-upload, live sampling-preview capture, and legacy output-directory inspection projections are not composed.",
            basis="AR preserves artifact safety and completed outputs while leaving donor convenience surfaces explicit as remaining work.",
        ),
    )

    # Tools: old sibling-app transports are removed; typed creator capabilities remain.
    assign(
        "tool",
        "creator_suite_request media_mesh_api_call",
        decision(
            "reject",
            "intentionally_rejected",
            "Exact typed application-service capability invocation through the one authenticated ingress or in-process registry.",
            ("src/agent_rocko/application_services.py", *app_catalog),
            gap="A generic route/method proxy is intentionally unavailable because it would bypass per-capability schemas, scopes, approvals, and receipts.",
            basis="Remote flexibility is preserved at the unified API; arbitrary donor endpoint relays are not a safe product authority.",
        ),
    )
    assign(
        "tool",
        "creator_suite_endpoints",
        decision(
            "unify",
            "partial",
            "capabilities.discover and contracts.read expose the exact unified creator contracts in stopped or ready states.",
            app_catalog,
            gap="The one AR contract directory covers TTS, Omni, Comfy, and VME but has no Media Buddy contract.",
            basis="The unified contract directory supersedes donor sibling discovery only for capabilities that are actually part of AR.",
        ),
    )
    assign(
        "tool",
        "suite_app_runtime",
        decision(
            "retire",
            "intentionally_retired",
            "components.manage and each private-worker lifecycle authority own optional creator runtimes inside one distro.",
            components,
            gap="Launching or pinning separate native donor applications is deliberately outside the unified Linux product architecture.",
            basis="AR owns private workers and shutdown as one product, so sibling native-window lifecycle is obsolete.",
        ),
    )
    assign(
        "tool",
        "media_mesh_status media_mesh_production_readiness",
        decision(
            "unify",
            "composed",
            "product.state, system.health, components.read, and resources.read provide one joined readiness view.",
            ("src/agent_rocko/application_readiness.py", "src/agent_rocko/product_state.py", *app_catalog),
            basis="AR reports real installed, runtime, resource, and capability state without probing separate apps.",
        ),
    )
    assign(
        "tool",
        "media_mesh_recipe media_mesh_video_plan",
        decision(
            "adapt",
            "partial",
            "orchestrators.plan and VME production preflight can produce typed no-effect creator plans.",
            ("src/agent_rocko/orchestrator_application_services.py", "src/agent_rocko/vme_production.py", *app_catalog),
            gap="The donor's exact cross-creator recipe and full brief-to-scene manifest planners are retained evidence but are not immutable published AR skills yet.",
            basis="Planning belongs to reviewed orchestration and typed VME preflight, not a mutable recipe runner.",
        ),
    )
    assign(
        "tool",
        "media_mesh_video_prepare video_editor",
        decision(
            "unify",
            "composed",
            "vme.projects, vme.timeline, vme.render, and vme.transcription form the canonical video assembly path.",
            vme,
            basis="AR transferred project, timeline, audio/caption, preflight, render, cancellation, and artifact ownership into typed services.",
        ),
    )
    assign(
        "tool",
        "media_mesh_make_video",
        decision(
            "adapt",
            "partial",
            "TTS, VME production/transcription/render, artifacts, resources, and orchestrator operations provide the required typed stages.",
            (*tts, *vme, *harness),
            gap="No immutable production skill currently owns the donor's complete brief-to-narration-to-project-to-render sequence and final TTS unload as one resumable operation.",
            basis="Every backend stage exists, but a set of building blocks is not mislabeled as the donor's coordinated one-call workflow.",
        ),
    )
    assign(
        "tool",
        "media_mesh_srt_to_text_clips",
        decision(
            "unify",
            "composed",
            "vme.transcription composes verified TTS timing into revision-checked subtitle clips.",
            ("src/agent_rocko/vme_transcription.py", *vme),
            basis="The transferred adapter uses the shared TTS authority rather than reparsing untrusted caption text in a bridge tool.",
        ),
    )
    assign(
        "tool",
        "media_mesh_omni_setup media_mesh_tts_setup",
        decision(
            "optional",
            "partial",
            "components.manage plus the exact Omni or TTS manage capability owns reviewed installation and runtime readiness.",
            (*components, *omni, *tts),
            gap="The complete blueprint/model download, sequential install, cancellation, and post-install immutable-rootfs reconciliation workflow is not equivalent yet.",
            basis="Heavy creator dependencies remain opt-in, and the current component boundary is recorded without overstating donor setup parity.",
        ),
    )
    assign(
        "tool",
        "omni_audio",
        decision(
            "optional",
            "partial",
            "omni.generate and vme.audio cover typed installed audio generation and AR-owned music/SFX recipes.",
            (*omni, "src/agent_rocko/vme_audio_generation.py", *app_catalog),
            gap="The complete donor Audio Lab ranking, scoring, inpainting, repaint, cover, conversion, sampler, and cleanup matrix is not exposed as one equivalent AR contract.",
            basis="Core audio generation is present, but the exact advanced donor surface must not be claimed wholesale.",
        ),
    )
    assign(
        "tool",
        "speech_media",
        decision(
            "optional",
            "conditionally_composed",
            "tts.manage, tts.synthesize, tts.transcribe, and media.audio are the shared speech boundary.",
            tts,
            basis="The TTS transfer retains engines, voices, dry-run, jobs, artifacts, transcription timing, recovery, and audio processing when packs are installed.",
        ),
    )
    assign(
        "tool",
        "video_media",
        decision(
            "optional",
            "partial",
            "omni.generate plus vme.projects/timeline/render provide typed generated-media and editing paths.",
            (*omni, *vme),
            gap="The donor's saved-provider xAI/OpenAI media-connection facade has no direct equivalent; generation must use configured AR engines/providers.",
            basis="AR preserves generated-media capability without retaining a separate VME provider-vault surface.",
        ),
    )
    assign(
        "tool",
        "real_media",
        decision(
            "optional",
            "missing",
            "A future provenance-preserving external stock-media acquisition capability feeding artifacts.manage.",
            gap="Media Buddy was not one of the four unified donor runtimes and AR has no provider search, quota, download, topic, or local-library authority for this behavior.",
            basis="The useful feature remains optional rather than being mislabeled as part of the current artifact or Omni services.",
        ),
    )

    # Tools: BraveAuto was a sibling integration. AR now owns browser control.
    assign(
        "tool",
        "braveauto_agent_chat braveauto_discover braveauto_ensure_app braveauto_llm_set braveauto_llm_status braveauto_llm_use_tq braveauto_n8n_start braveauto_status braveauto_tools_list",
        decision(
            "retire",
            "intentionally_retired",
            "AR-owned browser.control, model routes, and orchestrator services replace BraveAuto sibling discovery and control.",
            (*browser, *inference, *harness),
            gap="No BraveAuto or n8n sibling process is launched or adopted by Agent Rocko.",
            basis="The unified product must not retain a second automation agent, model selector, listener, or process owner.",
        ),
    )
    assign(
        "tool",
        "braveauto_tool_call",
        decision(
            "reject",
            "intentionally_rejected",
            "Exact browser.control actions and immutable mediated tools with closed schemas.",
            browser,
            gap="A generic call-by-name proxy with an allow_destructive switch is intentionally excluded from AR's authority model.",
            basis="Every action must retain its own scope, schema, approval, resource lease, and receipt.",
        ),
    )

    # Tools: exact browser behaviors, all conditional on the optional browser pack.
    assign(
        "tool",
        "browser_browse browser_click browser_fill_form browser_session_close browser_session_list browser_session_open browser_snapshot browser_screenshot browser_act browser_observe",
        decision(
            "optional",
            "conditionally_composed",
            "browser.control owns bounded sessions, navigation, semantic snapshots, confirmed interactions, screenshots, cleanup, and artifacts.",
            browser,
            basis="These donor intents map to explicit AR actions and are available only when the qualified browser component is installed.",
        ),
    )
    assign(
        "tool",
        "browser_extract browser_extract_html browser_layout_inspect browser_plan_compile browser_plan_preview browser_snapshot_load browser_snapshot_save browser_tab_close browser_tab_list browser_tab_open browser_tab_switch",
        decision(
            "optional",
            "partial",
            "Extend browser.control and artifact-backed Canvas state without adding another listener or browser owner.",
            browser,
            gap="The exact structured extraction, raw cleaned HTML, layout inspection, plan artifact, snapshot persistence, or multi-tab operation is not in the current six-action browser contract.",
            basis="The underlying owner-scoped browser exists, but these richer exact donor actions still require typed AR projections.",
        ),
    )
    assign(
        "tool",
        "browser_codegen_export browser_downloads_wait browser_har_export browser_journal_clear browser_journal_get browser_mobile_devices browser_mobile_emulate browser_route_block browser_route_list browser_route_unblock browser_trace_export browser_upload",
        decision(
            "optional",
            "missing",
            "Future bounded browser diagnostics, downloads/uploads, emulation, routing, trace, and code-generation extensions under browser.control.",
            browser,
            gap="The current AR browser driver deliberately has no typed contract for this exact advanced operation.",
            basis="These are useful optional extensions, but none is inferred from basic session/navigation support.",
        ),
    )
    assign(
        "tool",
        "browser_health_check",
        decision(
            "optional",
            "composed",
            "browser.control status reports dependency compatibility, availability, owned sessions, workers, and orphan counts.",
            browser,
            basis="The AR status action performs the required fail-fast readiness check without launching a test browser.",
        ),
    )
    assign(
        "tool",
        "browser_pixel_click browser_pixel_locate locate_element_in_screenshot",
        decision(
            "optional",
            "partial",
            "models.inference vision plus browser.control screenshot/interact is the intended typed pixel-grounding composition.",
            (*browser, *inference),
            gap="No production authority currently binds a vision coordinate result to a fresh screenshot identity and confirmed browser interaction.",
            basis="AR has both building blocks but not the donor's identity-bound locate-then-click adapter.",
        ),
    )
    assign(
        "tool",
        "workspace_preview_start workspace_preview_status workspace_preview_stop",
        decision(
            "adapt",
            "partial",
            "H4 candidate qualification and AR-owned private workers should own any bounded preview lifecycle.",
            self_build,
            gap="There is no general workspace preview-server capability with exact port leasing, ownership, status, and zero-survivor shutdown.",
            basis="A preview remains useful, but arbitrary workspace processes and extra public listeners are not inherited.",
        ),
    )

    # Tools: connectors remain explicit opt-in future capabilities.
    assign(
        "tool",
        "connector_account_health connector_list_accounts discord_get_channel discord_list_channel_messages discord_send_channel_message github_cancel_workflow github_comment_issue github_create_issue github_create_private_repository github_create_pull_request_review github_create_release github_dispatch_workflow github_get_content github_get_discussion github_get_issue github_get_notification_thread github_get_pull_request github_get_pull_request_checks github_get_repository github_get_workflow_job_logs github_list_branches github_list_code_scanning_alerts github_list_commits github_list_dependabot_alerts github_list_discussion_categories github_list_discussions github_list_issue_comments github_list_issues github_list_notifications github_list_pull_request_files github_list_pull_request_requested_reviewers github_list_pull_request_reviews github_list_pull_requests github_list_releases github_list_repositories github_list_secret_scanning_alerts github_list_workflow_jobs github_list_workflow_runs github_list_workflows github_mark_notification_thread_done github_mark_notification_thread_read github_mark_notifications_read github_mark_pull_request_ready github_merge_pull_request github_merge_pull_requests github_open_file_patch_pull_request github_open_pull_request github_publish_workspace_changes github_request_pull_request_reviewers github_rerun_workflow github_revert_pull_request_head_commit github_search_code github_update_issue github_update_pull_request github_update_pull_request_branch gmail_create_draft gmail_get_message gmail_search_messages gmail_send_draft outlook_create_draft outlook_get_message outlook_search_messages outlook_send_draft telegram_ack_updates_through telegram_get_chat telegram_peek_updates telegram_send_message x_create_post x_get_post x_search_recent_posts",
        decision(
            "optional",
            "missing",
            "Future opt-in connector capabilities with per-account vault identity, read/write separation, explicit scopes, approval, and receipts.",
            gap="AR currently has no production connector account/vault authority or typed GitHub, mail, Discord, Telegram, or X application service.",
            basis="Retained donor source is evidence only; credentials and external mutations cannot be enabled by copying tool names.",
        ),
    )

    # Tools: repository and self-build semantics.
    assign(
        "tool",
        "file_hash",
        decision(
            "unify",
            "composed",
            "repository.file_hash provides the bounded workspace-relative hash operation.",
            repository,
            basis="The AR mediated tool has a closed schema, workspace fence, bounded result, and read-only authority.",
        ),
    )
    assign(
        "tool",
        "grep_files search_files workspace_search",
        decision(
            "unify",
            "composed",
            "repository.search provides bounded literal or restricted-regex workspace search.",
            repository,
            basis="The AR search tool retains path fencing, file/result limits, stable reads, and no shell expansion.",
        ),
    )
    assign(
        "tool",
        "list_directory workspace_describe workspace_index workspace_inventory",
        decision(
            "unify",
            "partial",
            "repository.manifest exposes a bounded content-free workspace topology.",
            repository,
            gap="The donor's persistent semantic index and richer workspace summary fields are not all present in the stateless AR manifest.",
            basis="Current AR covers safe repository mapping without claiming donor indexing persistence or ranking.",
        ),
    )
    assign(
        "tool",
        "read_file workspace_read",
        decision(
            "unify",
            "composed",
            "repository.read_range provides bounded stable UTF-8 reads inside the assigned workspace.",
            repository,
            basis="Range reads replace unbounded full-file returns while preserving the useful read behavior.",
        ),
    )
    assign(
        "tool",
        "edit_file write_file write_files",
        decision(
            "adapt",
            "partial",
            "self_build.manage and sealed H4 candidate preparation replace direct mutation of the running repository.",
            (*self_build, "src/agent_rocko/mediated_self_build.py"),
            gap="Normal production routing does not expose a general direct-edit tool; candidate effects require an exact approved schema and qualification path.",
            basis="The capability intent is retained through transactional candidates, not donor-style mutable filesystem tools.",
        ),
    )
    assign(
        "tool",
        "worktree_diff worktree_list",
        decision(
            "unify",
            "composed",
            "workspaces.read lists content-addressed checkpoints and compares exact selected-path snapshots without exposing Git worktree lifecycle.",
            workspaces,
            basis="AR preserves the useful inventory and comparison behavior through immutable workspace experiment identities while keeping arbitrary Git worktree management retired.",
        ),
    )
    assign(
        "tool",
        "worktree_create worktree_remove",
        decision(
            "retire",
            "intentionally_retired",
            "SelfBuildWorkspaceAuthority creates and cleans exact isolated H4 candidates.",
            ("src/agent_rocko/self_build_workspace.py",),
            gap="Generic caller-chosen worktree lifecycle is deliberately absent.",
            basis="AR owns candidate paths, identity, cleanup, and promotion boundaries instead of exposing Git worktree primitives.",
        ),
    )
    assign(
        "tool",
        "worktree_shell",
        decision(
            "reject",
            "intentionally_rejected",
            "Exact reviewed candidate command IDs through MediatedCandidateCommandRunner.",
            ("src/agent_rocko/mediated_candidate_commands.py",),
            gap="An interactive or arbitrary shell rooted in a worktree is intentionally unavailable.",
            basis="Only pre-reviewed argv/cwd/resource envelopes may execute against sealed candidates.",
        ),
    )

    # Tools: fleet, memory, and model behavior.
    assign(
        "tool",
        "tq_config_compile tq_config_preview",
        decision(
            "retire",
            "intentionally_retired",
            "models.fleet typed presets, team plans, and exact route/component state replace TQ-specific configuration artifacts.",
            ("src/agent_rocko/inference_fleet_presets.py", "src/agent_rocko/inference_team_specs.py", *app_catalog),
            gap="The legacy TQ configuration document format is not part of the Agent Rocko product contract.",
            basis="AR stores one product's typed authorities rather than compiling a donor server configuration.",
        ),
    )
    assign(
        "tool",
        "auto_mode_classify",
        decision(
            "unify",
            "partial",
            "The immutable harness routing policy and reasoning allocation select exact AR roles and phases.",
            harness,
            gap="AR deliberately has no keyword/embedding donor-profile classifier or donor profile-name output.",
            basis="Routing is policy-bound and receipt-bearing; only the donor's heuristic suggestion surface is retired.",
        ),
    )
    assign(
        "tool",
        "knowledge_list knowledge_search memory_archival_search memory_block_get_by_id memory_block_list memory_block_read memory_episode_search memory_shared_read memory_shared_summary",
        decision(
            "unify",
            "partial",
            "history.read, checkpoint-aware context, event history, and learned-artifact authorities provide permission-scoped durable recall.",
            history,
            gap="The donor's exact knowledge/block/episode/shared-memory namespaces and response shapes are not exposed as aliases.",
            basis="AR preserves durable recall through canonical identities rather than copying overlapping memory stores.",
        ),
    )
    assign(
        "tool",
        "knowledge_add memory_archival_save memory_block_write memory_episode_save memory_shared_write",
        decision(
            "adapt",
            "partial",
            "Canonical harness events, context checkpoints, and independently qualified learned artifacts own durable writes.",
            (*history, "src/agent_rocko/learned_artifact_authority.py"),
            gap="No general model-callable memory mutation endpoint exists; writes remain owned by exact operation and learning authorities.",
            basis="AR prevents free-form memory poisoning while retaining verified checkpoint and learning paths.",
        ),
    )
    assign(
        "tool",
        "diary_read diary_write user_md_append user_md_read user_md_write",
        decision(
            "retire",
            "intentionally_retired",
            "Typed history, settings, checkpoints, and immutable artifacts replace mutable diary/USER.md memory files.",
            history,
            gap="No free-form Markdown file is treated as canonical runtime memory.",
            basis="Durable state requires identity, scope, revision, and evidence rather than ambient editable prompt text.",
        ),
    )
    assign(
        "tool",
        "model_query",
        decision(
            "unify",
            "composed",
            "models.inference invokes exact fixed or dynamically loaded model routes through canonical operations.",
            inference,
            basis="AR supports direct and remote inference without exposing private engine listeners.",
        ),
    )
    assign(
        "tool",
        "compare_models",
        decision(
            "adapt",
            "partial",
            "Benchmarked learning, offline policy simulation, and model qualification compare identity-bound candidate evidence.",
            ("src/agent_rocko/benchmarked_learning.py", "src/agent_rocko/policy_evaluation.py"),
            gap="There is no one-call donor-compatible arbitrary model comparison tool in production composition.",
            basis="AR comparison must use fixed datasets, routes, evidence, and promotion gates rather than an ad hoc prompt fan-out.",
        ),
    )

    # Tools: system observation and exact execution boundaries.
    assign(
        "tool",
        "check_gpus system_resource_snapshot",
        decision(
            "unify",
            "composed",
            "resources.read reports bounded host, GPU, lease, pressure, placement, and queue state.",
            ("src/agent_rocko/system_resource_observer.py", "src/agent_rocko/resource_authority.py", *app_catalog),
            basis="The AR read plane is content-free, bounded, and joined to owned resource state.",
        ),
    )
    assign(
        "tool",
        "list_presets",
        decision(
            "unify",
            "composed",
            "models.fleet presets lists versioned model-fleet presets with component truth.",
            ("src/agent_rocko/inference_fleet_presets.py", *app_catalog),
            basis="Preset discovery is part of the unified fleet capability.",
        ),
    )
    assign(
        "tool",
        "service_status system_health_snapshot",
        decision(
            "unify",
            "composed",
            "system.health and product.state expose product, dependency, build, readiness, and runtime state.",
            ("src/agent_rocko/product_state.py", *app_catalog),
            basis="One product health model replaces donor bridge-service probes.",
        ),
    )
    assign(
        "tool",
        "start_model_service stop_model_service",
        decision(
            "optional",
            "conditionally_composed",
            "models.fleet load/route_release transactionally owns optional engine and model route lifecycle.",
            inference,
            basis="The behavior is available only for installed qualified engine packs and always uses AR resource/process ownership.",
        ),
    )
    assign(
        "tool",
        "system_app_log_tail",
        decision(
            "unify",
            "composed",
            "logs.read queries bounded redacted operation and diagnostic records.",
            ("src/agent_rocko/log_application_services.py", "src/agent_rocko/operation_debug_log.py", *app_catalog),
            basis="AR's canonical log records replace direct sibling-app file tailing.",
        ),
    )
    assign(
        "tool",
        "system_cache_report system_download_status system_port_snapshot system_process_snapshot system_text_search",
        decision(
            "unify",
            "partial",
            "components.read, observability.read, resources.read, and repository.search expose bounded owned-state diagnostics.",
            ("src/agent_rocko/observability.py", "src/agent_rocko/component_application_services.py", *repository, *app_catalog),
            gap="AR does not provide the donor's broad host cache/download-directory, arbitrary port/process filter, or arbitrary allowed-directory text snapshot shapes.",
            basis="Owned product diagnostics are composed; broad host inspection is intentionally not inferred.",
        ),
    )
    assign(
        "tool",
        "system_local_ref_audit",
        decision(
            "unify",
            "composed",
            "repository.local_ref_audit validates bounded stable HTML/CSS/JavaScript references.",
            repository,
            basis="The transferred tool is explicit, workspace-fenced, and excludes cache/dependency trees.",
        ),
    )
    assign(
        "tool",
        "system_tool_inventory",
        decision(
            "unify",
            "composed",
            "implementation.read and capabilities.discover expose exact production tools and capabilities.",
            ("src/agent_rocko/implementation_graph.py", *app_catalog),
            basis="The self-model reports production composition separately from preserved donor evidence.",
        ),
    )
    assign(
        "tool",
        "system_workspace_manifest",
        decision(
            "unify",
            "composed",
            "repository.manifest returns a bounded content-free workspace manifest.",
            repository,
            basis="The AR implementation is the direct safe semantic successor.",
        ),
    )
    assign(
        "tool",
        "sandbox_run shell_exec",
        decision(
            "reject",
            "intentionally_rejected",
            "Reviewed immutable command IDs in sealed H4 candidate workspaces.",
            ("src/agent_rocko/mediated_candidate_commands.py",),
            gap="Model-supplied shell text, even inside a nominal sandbox, is intentionally not a generic production tool.",
            basis="AR binds executable, argv, cwd, timeout, resources, candidate identity, approval, and receipt before execution.",
        ),
    )
    assign(
        "tool",
        "clear_system_cache",
        decision(
            "reject",
            "intentionally_rejected",
            "Owned component unload and process/resource cleanup followed by normal kernel memory pressure.",
            ("src/agent_rocko/resource_shutdown.py",),
            gap="A model-callable global WSL page-cache drop is intentionally unavailable because it mutates host-wide performance state outside AR ownership.",
            basis="Resource recovery must release AR-owned workers and leases, not manipulate global kernel caches.",
        ),
    )
    assign(
        "tool",
        "now count_tokens_approx url_parse",
        decision(
            "retire",
            "intentionally_retired",
            "Host-supplied current-time context and ordinary bounded deterministic library functions.",
            gap="These tiny deterministic helpers do not justify separate model-callable product authorities or donor aliases.",
            basis="They remain implementation details when required, reducing tool-surface bloat without losing a product feature.",
        ),
    )

    # Tools: vision and web.
    assign(
        "tool",
        "describe_image scrape_page_visual",
        decision(
            "adapt",
            "partial",
            "models.inference with verified artifact content plus browser.control screenshots for page captures.",
            (*inference, *browser, "src/agent_rocko/product_artifacts.py"),
            gap="No dedicated vision-analysis service currently binds an image artifact and model capability to a typed description/OCR result.",
            basis="The building blocks exist but the exact evidence-bearing visual analysis adapter is not composed.",
        ),
    )
    assign(
        "tool",
        "image_validate read_image_as_base64",
        decision(
            "unify",
            "partial",
            "artifacts.manage verification and artifacts.content bounded ranges mediate immutable media bytes.",
            ("src/agent_rocko/product_artifacts.py", *app_catalog),
            gap="AR verifies identity and bounded content but does not reproduce the donor's arbitrary local image decode/dimension validation response.",
            basis="Media must enter the artifact authority before bytes are exposed; arbitrary path-to-base64 access is not retained.",
        ),
    )
    assign(
        "tool",
        "screenshot",
        decision(
            "optional",
            "conditionally_composed",
            "browser.control screenshot commits an owner-scoped browser capture as an immutable artifact.",
            browser,
            basis="AR supports product browser captures without a second unowned desktop screenshot tool.",
        ),
    )
    assign(
        "tool",
        "web_fetch",
        decision(
            "adapt",
            "implementation_only",
            "MediatedWebRequestRunner fetches only reviewed HTTPS target IDs with approval and H2 attribution.",
            ("src/agent_rocko/mediated_web_requests.py",),
            gap="The bounded web backend exists and is tested, but no normal production target catalog/route composes it.",
            basis="AR refuses arbitrary URL fetching and records the precise missing composition seam.",
        ),
    )
    assign(
        "tool",
        "web_search web_search_providers web_news_research",
        decision(
            "adapt",
            "missing",
            "Future reviewed search-provider capability returning source-attributed bounded results through the one ingress.",
            gap="AR has no production search-provider catalog, credentials/billing policy, query authority, or normalized result service.",
            basis="Browser navigation is not mislabeled as web/news search parity.",
        ),
    )
    assign(
        "tool",
        "download_file",
        decision(
            "adapt",
            "partial",
            "Reviewed native artifact acquisition and artifact verification for exact pinned download identities.",
            ("src/agent_rocko/native_artifact_acquisition.py", "src/agent_rocko/product_artifacts.py"),
            gap="There is no general model-callable arbitrary URL downloader; current acquisition is limited to reviewed component artifacts.",
            basis="Downloads require allowlisted origin, digest, byte limit, ownership, and immutable artifact identity.",
        ),
    )
    assign(
        "tool",
        "web_navigate_and_act web_session web_session_end",
        decision(
            "optional",
            "conditionally_composed",
            "browser.control sessions, navigation, snapshots, confirmed interactions, and close actions.",
            browser,
            basis="The stateful automation intent is present through explicit typed browser actions.",
        ),
    )
    assign(
        "tool",
        "web_login web_register",
        decision(
            "optional",
            "missing",
            "Future credential-vault-backed browser workflow with exact destination, field-disclosure approval, and account-creation policy.",
            gap="AR has browser form interaction but no credential vault, login recipe authority, or registration identity/consent workflow.",
            basis="Form controls alone do not establish safe authenticated-account automation.",
        ),
    )
    assign(
        "tool",
        "web_adapter_derive web_adapter_get web_adapter_list web_adapter_preview",
        decision(
            "adapt",
            "missing",
            "Future immutable qualified browser-workflow packages with versioned schemas and bounded previews.",
            gap="The donor adapter persistence/derivation catalog has not been transferred into AgentSkillPackageAuthority or browser.control.",
            basis="Reusable automation is valuable only after immutable publication, qualification, authority, and replay semantics exist.",
        ),
    )
    assign(
        "tool",
        "web_adapter_run",
        decision(
            "reject",
            "intentionally_rejected",
            "Execute only an immutable independently qualified browser skill through normal typed mediation.",
            ("src/agent_rocko/agent_skill_packages.py",),
            gap="A generic mutable saved-adapter executor is intentionally absent.",
            basis="AR rejects run-by-name recipes whose steps, authorities, and approval identities can drift after review.",
        ),
    )

    # Curated skills: exact workflow decisions.
    assign(
        "curated-skill",
        "bootstrap-private-github-repository inspect-github-ci inspect-github-communications inspect-github-security maintain-github-repository review-github-pull-request use-communications-connection use-github-connection use-mail-connection",
        decision(
            "optional",
            "missing",
            "Future immutable connector workflows over typed account-scoped GitHub, communications, and mail capabilities.",
            gap="Their required connector tools have no AR account/vault/application-service authority, so the workflows cannot be production-equivalent.",
            basis="The workflow intent is retained while credentials and external mutations remain disabled.",
        ),
    )
    assign(
        "curated-skill",
        "comfy-assess-status comfy-compile-workflow comfy-manage-instance comfy-manage-workflow",
        decision(
            "optional",
            "conditionally_composed",
            "Typed comfy.manage/comfy.workflows operations replace each fixed donor sequence when the Comfy pack is installed.",
            comfy,
            basis="These workflows have exact AR service equivalents and do not require a generic run_skill executor.",
        ),
    )
    assign(
        "curated-skill",
        "comfy-control-execution",
        decision(
            "optional",
            "partial",
            "Typed comfy.workflows status, events, and exact cancellation cover the core execution-control path.",
            comfy,
            gap="The workflow's queue/history, bounded wait, batch/all cancellation, clearing, interruption, cleanup, and unload semantics are not all present.",
            basis="The required comfyui_execution tool is only partially equivalent, so its curated workflow cannot be marked composed.",
        ),
    )
    assign(
        "curated-skill",
        "comfy-discover-assets comfy-maintain-installation comfy-manage-output comfy-stage-input comfy-watch-preview",
        decision(
            "optional",
            "partial",
            "Comfy discovery/workflows, optional components, and immutable artifacts provide the safe AR foundation.",
            (*comfy, *components, "src/agent_rocko/product_artifacts.py"),
            gap="At least one required donor operation in this exact workflow lacks an equivalent typed AR action.",
            basis="The decision is item-specific and preserves the workflow without overstating advanced discovery, maintenance, staging, output, or preview parity.",
        ),
    )
    assign(
        "curated-skill",
        "compile-video-project manage-video-editor-project",
        decision(
            "unify",
            "composed",
            "VME project, timeline, production preflight, render, and artifact authorities implement the workflow as typed operations.",
            vme,
            basis="AR transferred the sophisticated VME backend and replaces donor recipe dispatch with exact service actions.",
        ),
    )
    assign(
        "curated-skill",
        "create-or-transcribe-speech",
        decision(
            "optional",
            "conditionally_composed",
            "TTS manage/synthesize/transcribe and artifact verification implement the complete typed speech workflow.",
            tts,
            basis="The workflow is available when the selected optional TTS engine/model pack is qualified and installed.",
        ),
    )
    assign(
        "curated-skill",
        "create-video-media omni-create-audio",
        decision(
            "optional",
            "partial",
            "Omni generation, VME media/audio, and shared artifacts/resources are the canonical creator path.",
            (*omni, *vme),
            gap="The exact donor provider/action matrix is broader than the currently typed AR generation services.",
            basis="Core generation survives, but missing advanced operations are recorded instead of hidden behind a recipe name.",
        ),
    )
    assign(
        "curated-skill",
        "find-real-media operate-mediabuddy-endpoint",
        decision(
            "optional",
            "missing",
            "Future provenance-preserving stock-media provider capability and immutable acquisition workflow.",
            gap="AR has no Media Buddy runtime or equivalent provider-search/library authority.",
            basis="Media Buddy is not silently treated as one of the four integrated runtimes.",
        ),
    )
    assign(
        "curated-skill",
        "operate-omni-endpoint operate-tts-endpoint operate-video-editor-endpoint",
        decision(
            "reject",
            "intentionally_rejected",
            "Use exact typed Omni, TTS, and VME application capabilities directly.",
            (*omni, *tts, *vme),
            gap="Generic donor endpoint relay workflows are intentionally unavailable because they bypass the typed unified contracts.",
            basis="Technical depth remains remotely accessible through the one API without an arbitrary path/method escape hatch.",
        ),
    )
    assign(
        "curated-skill",
        "oversee-conversations",
        decision(
            "unify",
            "composed",
            "orchestrators.read/manage/chat plus operations.read/control expose bounded conversation and managed-work control.",
            ("src/agent_rocko/orchestrator_application_services.py", *app_catalog),
            basis="AR has durable capsule identity, owner scoping, mailboxes, steering, cancellation, and receipts.",
        ),
    )
    assign(
        "curated-skill",
        "manage-workspace-branch",
        decision(
            "retire",
            "intentionally_retired",
            "Sealed product self-build candidates replace the donor's general workspace_branch multiplexer.",
            self_build,
            gap="No general experiment checkpoint/materialize/compare/promote workflow is claimed.",
            basis="This follows the reviewed required-tool decision to retire workspace_branch while preserving exact H4 candidates.",
        ),
    )
    assign(
        "curated-skill",
        "review-workspace-promotion",
        decision(
            "unify",
            "composed",
            "workspaces.manage prepares an immutable selected-path promotion candidate and records one independent exact comparison-bound review.",
            workspaces,
            basis="The useful review workflow is production-composed without allowing the review service to apply or publish the candidate.",
        ),
    )
    assign(
        "curated-skill",
        "publish-approved-git-branch",
        decision(
            "unify",
            "conditionally_composed",
            "publications.manage prepares and independently reviews an exact selected-path Git plan; normal mediated tools perform commit, push, and remote verification after exact approval.",
            publications,
            basis="The workflow is production-composed when the source tree is a real Git worktree with a credential-free configured remote and an available Git executable.",
        ),
    )

    # Maintained skills: immutable concepts, never donor prompt assembly.
    assign(
        "maintained-skill",
        "github-actions-operations github-communications github-pull-request-lifecycle github-repository-maintenance github-security-triage inspect-connector-readiness use-communications-connection use-mail-connection",
        decision(
            "optional",
            "missing",
            "Future independently published immutable skills over typed connector capabilities.",
            gap="The required connector account/vault and service authorities are absent, so these donor instructions remain non-executing evidence.",
            basis="Skill preservation cannot enable credentials, tool aliases, routes, or external effects.",
        ),
    )
    assign(
        "maintained-skill",
        "api-contract-review code-change-boundary-review completion-gap-review exact-verification repository-reconnaissance safety-boundary-audit",
        decision(
            "adapt",
            "partial",
            "AR repository-analysis, independent-review, implementation graph, contracts, and qualification authorities cover the core review intent.",
            (*harness, "src/agent_rocko/implementation_graph.py", "src/agent_rocko/verification_authority.py"),
            gap="The exact retained skill instructions are not independently published, selected, or prompt-assembled in production routing.",
            basis="Current roles provide safe building blocks; exact immutable skill equivalence still requires publication and route binding.",
        ),
    )
    assign(
        "maintained-skill",
        "fleet-team-control",
        decision(
            "unify",
            "conditionally_composed",
            "models.fleet team_catalog/team_plan/team_apply/team_status/team_release implement the reviewed team lifecycle.",
            ("src/agent_rocko/inference_team_adoption.py", "src/agent_rocko/inference_team_specs.py", *app_catalog),
            basis="Planning is always available and adoption is conditional on compatible qualified routes and optional engines.",
        ),
    )
    assign(
        "maintained-skill",
        "reasoning-routing",
        decision(
            "unify",
            "composed",
            "Immutable harness phase routing and reasoning allocation preview select bounded roles, skills, models, and review shape.",
            (*harness, "src/agent_rocko/resource_concurrency_tuning.py"),
            basis="AR has deterministic policy and receipt-bearing route selection without importing donor prompt text.",
        ),
    )
    assign(
        "maintained-skill",
        "tq-self-development",
        decision(
            "unify",
            "partial",
            "self_build.manage drives approved sealed AR candidates through independent qualification, review, and guardian-owned promotion.",
            self_build,
            gap="The exact retained skill is not published/routed, and normal recursive model routing does not expose repository write effects.",
            basis="The robust transactional self-building authority exists while donor instructions and direct edits remain disabled.",
        ),
    )
    assign(
        "maintained-skill",
        "web-research-and-automation",
        decision(
            "adapt",
            "partial",
            "browser.control plus the implementation-only reviewed web backend provide bounded observation and exact approved actions.",
            (*browser, "src/agent_rocko/mediated_web_requests.py"),
            gap="Web search/news providers, full donor browser actions, and normal production web-research route composition are incomplete.",
            basis="The skill's safe method is retained conceptually, but its twelve donor tool names are not aliases or execution authority.",
        ),
    )

    # Profiles: map intent to AR roles/capabilities, not donor prompt activation.
    assign(
        "profile",
        "default orchestrator",
        decision(
            "unify",
            "partial",
            "orchestrator.primary through harness.chat/orchestrators.chat is the canonical general and CEO orchestration profile.",
            harness,
            gap="The donor profiles include web search/fetch, fleet, mutable skill, and broad specialist tool floors that are missing, intentionally rejected, or represented only by typed successors.",
            basis="The AR role is immutable and production-routed, but role composition does not imply every donor tool-floor behavior is equivalent.",
        ),
    )
    assign(
        "profile",
        "free-first-general free-first-coder",
        decision(
            "retire",
            "intentionally_retired",
            "Model cost/provider preference belongs to fleet route policy and presets, not a duplicate behavioral profile.",
            ("src/agent_rocko/inference_fleet_presets.py", "src/agent_rocko/model_route_execution.py"),
            gap="No profile name hard-codes free, Spark, OpenRouter, or provider fallback ordering.",
            basis="Separating role semantics from provider economics avoids duplicate prompts and stale provider policy.",
        ),
    )
    assign(
        "profile",
        "constitutional-test",
        decision(
            "retire",
            "intentionally_retired",
            "Project-native policy and qualification tests, not a production model profile.",
            ("src/agent_rocko/harness_routing.py",),
            gap="The donor record explicitly identifies itself as test-only and never auto-routed.",
            basis="Test fixtures do not belong in the production profile catalog.",
        ),
    )
    assign(
        "profile",
        "advisory-reviewer blackboard-synthesizer code-reviewer-peer critic-agent h7-debater i10-pre-mortem i15-auditor i15-planner i17-test-engineer i18-docs-gardener i19-meta-reviewer receipt-reviewer red-teamer-peer system1-fast system2-slow tool-reviewer-agent tot-judge",
        decision(
            "adapt",
            "partial",
            "reviewer.independent and bounded orchestrator delegation provide a safe generic review/reasoning substrate.",
            harness,
            gap="The exact one-shot debate, synthesis, pre-mortem, audit, test-design, narration, red-team, fast/slow, or judge prompt is not an immutable production role/skill route.",
            basis="AR can delegate and review, but it does not pretend one generic reviewer reproduces every donor reasoning protocol.",
        ),
    )
    assign(
        "profile",
        "cartographer code-reviewer integration-reviewer repository-architect security-auditor",
        decision(
            "unify",
            "partial",
            "worker.repository-analysis, worker.repository-tool, and reviewer.independent cover bounded inspection and independent evidence review.",
            (*harness, *repository),
            gap="Exact specialized prompt/routing semantics and, where applicable, authoritative external security lookup are not production-bound.",
            basis="Repository evidence access is composed while specialty-specific donor identity remains disabled.",
        ),
    )
    assign(
        "profile",
        "app-builder coder-worker coding-repair compact-coder-worker gameplay-engineer model-qualification-worker state-persistence-engineer test-engineer ui-ux-implementer verification-runner web-automation-builder",
        decision(
            "adapt",
            "partial",
            "Read-only repository workers plus approval-gated sealed self-build candidates and reviewed checks.",
            (*harness, *self_build),
            gap="The exact donor profile is not production-routed and recursive workers cannot directly edit files or execute arbitrary commands.",
            basis="AR preserves coding/verification intent through transactional authority instead of granting donor tool floors.",
        ),
    )
    assign(
        "profile",
        "browser-agent pixel-agent vision-agent",
        decision(
            "optional",
            "partial",
            "worker.browser-control, browser.control, models.inference, and artifact-backed screenshots form the safe specialist base.",
            (*harness, *browser, *inference),
            gap="Current recursive browser routing is observation-only and no exact vision/pixel specialist prompt binds fresh screenshot identity to an approved effect.",
            basis="Browser and model building blocks exist, but advanced donor profile parity is not overstated.",
        ),
    )
    assign(
        "profile",
        "communications-specialist github-specialist mail-specialist",
        decision(
            "optional",
            "missing",
            "Future connector-specific AR roles over account-scoped typed services.",
            gap="No production connector authority, service, skill, or route exists for the profile's required tool floor.",
            basis="A profile cannot be equivalent while its credentialed external capabilities are absent.",
        ),
    )
    assign(
        "profile",
        "audio-creator comfyui-specialist image-creator media-asset-specialist omni-technical-specialist real-media-specialist speech-specialist video-creator video-editor-specialist video-editor-technical-specialist",
        decision(
            "optional",
            "partial",
            "Typed TTS, Omni, Comfy, VME, artifact, and resource services plus the bounded creator-worker policy.",
            (*harness, *tts, *omni, *comfy, *vme),
            gap="The exact specialist role/prompt/tool-floor is not production-routed; real-media provider behavior is also absent.",
            basis="Sophisticated creator backends are present, but donor profile preservation alone does not bind or enable them.",
        ),
    )
    assign(
        "profile",
        "lead-teammate-lead",
        decision(
            "unify",
            "partial",
            "orchestrator.primary with durable operation DAG planning and bounded worker delegation.",
            harness,
            gap="The exact strict-JSON roster dispatcher prompt is not a distinct production role.",
            basis="CEO orchestration provides the functional substrate without duplicating a donor dispatcher identity.",
        ),
    )
    assign(
        "profile",
        "memory-keeper-agent i7-archivist i8-narrator",
        decision(
            "unify",
            "partial",
            "history.read, checkpoint-aware context, event history, and canonical log projections provide durable memory and factual narration inputs.",
            (*history, "src/agent_rocko/operation_debug_log.py"),
            gap="No dedicated production role may directly distill or mutate core memory, and the exact archivist/narrator prompts are not routed.",
            basis="AR retains canonical evidence while preventing free-form model-owned memory mutation.",
        ),
    )
    assign(
        "profile",
        "model-evaluator",
        decision(
            "adapt",
            "partial",
            "Offline policy simulation and benchmarked learning evaluate fixed model-route candidates without tool or learning leakage.",
            ("src/agent_rocko/offline_policy_simulator.py", "src/agent_rocko/benchmarked_learning.py"),
            gap="The exact donor isolated one-turn profile is not a separately exposed production route.",
            basis="Evaluation authority exists, but profile identity and prompt equivalence remain unbound.",
        ),
    )

    missing = sorted(source_ids - set(assigned))
    extra = sorted(set(assigned) - source_ids)
    if missing or extra:
        raise RuntimeError(f"decision coverage mismatch; missing={missing}; extra={extra}")

    rendered_entries = []
    for entry in entries:
        selected = assigned[entry["record_id"]]
        composed = selected.state in {"composed", "conditionally_composed"}
        rendered_entries.append(
            {
                "record_id": entry["record_id"],
                "kind": entry["kind"],
                "source_id": entry["source_id"],
                "source": entry["source"],
                "preliminary_disposition": selected.disposition,
                "semantic_target": selected.target,
                "production_equivalent_state": selected.state,
                "qualification_state": selected.qualification,
                "production_composed_equivalent": composed,
                "authority_paths": list(selected.authorities),
                "exact_gap": (
                    None
                    if selected.gap is None
                    else f"{entry['record_id']}: {selected.gap}"
                ),
                "decision_basis": (
                    f"Reviewed {entry['record_id']} against its exact retained source, "
                    f"declared dependencies, and current AR authorities. {selected.basis}"
                ),
                "donor_execution_enabled": False,
                "donor_routing_enabled": False,
                "donor_alias_added": False,
            }
        )

    output = {
        "schema_version": 2,
        "ledger_id": "agent-rocko.full-tq-behavior-semantic-dispositions/2",
        "recorded_at": "2026-08-31",
        "source_inventories": ledger["source_inventories"],
        "invariants": {
            "donor_aliases_added": False,
            "donor_execution_enabled": False,
            "donor_prompt_assembly_enabled": False,
            "donor_routing_enabled": False,
            "production_composition_changed_by_ledger": False,
            "semantic_decisions_enable_behavior": False,
        },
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
        "entries": rendered_entries,
    }
    LEDGER.write_text(
        json.dumps(output, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
