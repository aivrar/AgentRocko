"""The orchestrators.read actions, in one table (Source286).

The published contract enum (api_contracts) and the capabilities answer are made from this table, and catalog search
will read its summaries. A test compares it both ways with the handler chain in
orchestrator_application_services.read, so an action that is handled but not listed (`examples` was, until now) or
listed but not handled fails the build. Summaries are in the words a person would use. people_only actions answer a
person only (`_local_user`), so the capabilities answer leaves them out for an agent capsule.
Special cases added: none."""
from __future__ import annotations

from typing import NamedTuple


class ReadAction(NamedTuple):
    name: str
    summary: str
    people_only: bool = False


# Order: the published enum's order before Source286, with `examples` added last.
READ_ACTIONS = (
    ReadAction("capabilities", "list the read actions this service answers, and how to preview a workflow's context"),
    ReadAction("skill_catalog", "the skills an agent capsule can use"),
    ReadAction("skill_candidates", "skill candidates waiting for review, searchable and paged"),
    ReadAction("skill_candidate", "one skill candidate, by its exact package_id"),
    ReadAction("skill_suite_run", "one saved skill suite run: its gate, results and statistical verdict, by run_id; "
                                  "read only, from the host's own records"),
    ReadAction("skill_artifact_state", "one skill artifact's host-recorded status, qualification, canary results and "
                                       "current publication, by artifact_id; read only"),
    ReadAction("capsule", "one agent capsule: its identity, or its full record"),
    ReadAction("inbox", "the messages in an agent capsule's mailbox, newest last, paged"),
    ReadAction("operation", "one operation's state, with pages of its output"),
    ReadAction("operations", "the operations an agent capsule has run, paged"),
    ReadAction("workflow", "one workflow's state and runtime"),
    ReadAction("workflows", "the workflows an owner has, or a capsule's own"),
    ReadAction("workflow_directory", "browse the workflows you may see, paged"),
    ReadAction("output", "the output one workload of an operation produced, paged"),
    ReadAction("assignment", "what one workload of an operation was asked to do, paged"),
    ReadAction("output_evidence", "the evidence recorded for one workload's output"),
    ReadAction("workflow_builds", "a workflow's build authorization: which builds it may run"),
    ReadAction("chat_work_activity", "what a chat is doing now, with the delegated workflow work it started"),
    ReadAction("overview", "a chat's control overview: its running and recent operations"),
    ReadAction("routing", "which model routes an agent capsule's saved routing policy uses, and whether it needs a rebind"),
    ReadAction("model_selection", "the model chosen for an agent capsule, and why"),
    ReadAction("snapshot", "the whole agent graph at a glance: capsules, goals and schedules"),
    ReadAction("transcript", "a chat's messages, paged"),
    ReadAction("chat_activity", "what a chat is doing now: its active requests"),
    ReadAction("saved_chat_activity", "the saved activity record of one past chat request"),
    ReadAction("campaign", "a workflow's continuing campaign"),
    ReadAction("conversation", "a chat's branches and where each one forks"),
    ReadAction("profiles", "saved agent profiles (presets)"),
    ReadAction("storage", "storage use: the agent graph's retention and the harness evidence store's capacity"),
    ReadAction("retention_preview", "storage cleanup preview: what a cleanup could free (unnamed evidence, old "
                                    "whole-file copies), read only; start=true runs one in the background"),
    ReadAction("workflow_draft", "a workflow's unsaved revision draft"),
    ReadAction("workload_context", "preview a planned workflow's phase tools, first context and recovery choices, "
                                   "with no model call"),
    ReadAction("projects", "your projects"),
    ReadAction("project_agents", "the agents bound to one project"),
    ReadAction("workspace_tasks", "workspace task permissions for an agent capsule", people_only=True),
    ReadAction("execution_grants", "task execution grants for an agent capsule", people_only=True),
    ReadAction("failure_cases", "admitted failure cases, development or held-out, paged; never their fixture bytes",
               people_only=True),
    ReadAction("examples", "worked example requests for a service (orchestrators.manage unless capability_id names "
                           "another)"),
    ReadAction("pending_approvals", "the approval cards waiting now across your chats: which chat and request, "
                                    "held or paused", people_only=True),
    ReadAction("capsule_directory", "browse agent capsules you may see, filtered by kind, status or parent, paged"),
    ReadAction("role_links", "active two-way inter-role communication links (no message content)"),
    ReadAction("ecosystem_packs_list", "list native optional ecosystem packs and their local readiness"),
)
ORCHESTRATOR_READ_ACTIONS = tuple(action.name for action in READ_ACTIONS)
PEOPLE_ONLY_READ_ACTIONS = frozenset(action.name for action in READ_ACTIONS if action.people_only)
READ_ACTION_SUMMARIES = {action.name: action.summary for action in READ_ACTIONS}
HISTORY_READ_ACTIONS = (
    "capabilities",
    "recall",
    "refresh",
    "search",
    "status",
    "verify",
    "search_execution",
    "recall_execution",
    "refresh_execution",
    "execution_status",
    "memory_search",
    "memory_get",
    "memory_usage",
    "memory_cleanup_preview",
    "memory_cleanup_policy",
    "shared_lessons_search",
    "shared_lessons_facets",
    "shared_lessons_policy",
    "mine_skills",
    "distill_skills_preview",
    "role_packs_list",
    "role_packs_seasoning",
    "role_packs_search_github",
)


def visible_read_actions(principal_id: str) -> list[str]:
    """The actions the capabilities answer names to this caller: an agent capsule is not told about people-only ones,
    since naming them costs it a refused round."""
    agent = principal_id.startswith("capsule/")
    return [name for name in ORCHESTRATOR_READ_ACTIONS if not (agent and name in PEOPLE_ONLY_READ_ACTIONS)]
