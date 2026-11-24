"""Source311a (road line 1): the brief of a request, and steering it.

The brief is plain words kept on the request's root record: how open to be to new ideas, and what the endgame looks
like. The lead writes it when it starts the work and changes it when the person steers, in any words; the lead reads
the meaning, and no word is matched here. Every step reads it as the step starts, so a rewritten goal or objective
can't lose it and a change reaches each step that hasn't started. Wrapping up is one yes/no beside it: no new
follow-up work starts for the request, and the lead takes no more ideas. With no brief, the person's default
setting's sentence is used.
"""
import time

from .log_failure_note import note_failure

BRIEF_DISCOVERY = 117
MAX_BRIEF_CHARS = 2000
STANCES = ("open", "balanced", "strict")
DEFAULT_STANCE = "balanced"
STANCE_TEXT = {
    "open": "Take good ideas readily and keep building toward the full thing.",
    "balanced": "Take ideas that clearly improve what was asked; leave the rest as next steps.",
    "strict": "Only what was asked. Ideas go on the list of next steps.",
}
BRIEF_SCHEMA = {"type": "string", "minLength": 1, "maxLength": MAX_BRIEF_CHARS, "description": (
    "The brief for this request, in plain words: how open to be to reviewers' ideas (anywhere from take them readily "
    "to only what was asked) and what the finished thing looks like. Give it when the person said either, in any "
    "words; leave it out otherwise and the person's default applies. It is shown to every worker and reviewer of the "
    "request as their step starts and survives a rewritten goal.")}
WRAP_UP_SCHEMA = {"type": "boolean", "description": (
    "true when the person, in any words, wants this request wrapped up (enough rounds, land it, stop adding), or "
    "when you judge it should be: take no new ideas, finish the work in progress, still fix real bugs, then give a "
    "summary that lists the ideas not taken as possible next steps. No new follow-up work starts while it is true. "
    "false lifts it.")}
BRIEF_CONTROL_NOTE = (
    " Steering: when the person changes how open to be to ideas, describes the endgame anew, or asks to wrap up, in "
    "any words, call control brief with brief (the new words) and/or wrap_up. Say in the chat what you changed and "
    "why. You may wrap up by yourself when rounds bring less and less or a limit is near; say why.")
WRAPPING_UP = ("This request is wrapping up, so no new follow-up work starts. Nothing was started. Finish the work in "
               "progress, still fix real bugs, and list this idea in your summary as a possible next step. The "
               "person, or you with control brief wrap_up=false, can lift it.")
NOT_THE_LEAD = "Only the lead of this request, or the person, changes its brief."
_last_stance = None


def clean_brief(value):
    """A brief as it is saved and shown: no control or invisible characters, whitespace collapsed, at most
    MAX_BRIEF_CHARS. None when nothing readable is left."""
    if not isinstance(value, str):
        return None
    text = " ".join("".join(char if char.isprintable() else " " for char in value).split())[:MAX_BRIEF_CHARS].strip()
    return text if any(char.isalnum() for char in text) else None


def default_stance(fabric):
    """The person's default, read live from the saved settings (Source299's pattern): a change applies to the next
    step without a restart. An unreadable store keeps the last value read in this process, else Balanced."""
    global _last_stance
    try:
        from .harness_settings import HarnessSettingsStore
        root = fabric.workspace_experiments.database_path.parents[1]
        value = HarnessSettingsStore(root).snapshot()["settings"].get("idea_stance", DEFAULT_STANCE)
    except Exception as noted:
        note_failure("task_brief.idea_stance_read_failed",
                     "The idea stance setting could not be read; the last value read, or Balanced, was used.",
                     component="task_brief", error=noted, code="idea_stance_unreadable")
        return DEFAULT_STANCE if _last_stance is None else _last_stance
    _last_stance = value if value in STANCES else DEFAULT_STANCE
    return _last_stance


def of_root(fabric, root):
    """What a request's brief says now: {"text", "wrap_up", "source"}. source is "brief" when the lead or the person
    gave one, "default" when the setting's sentence stands in."""
    saved = (root or {}).get("brief") or {}
    if saved.get("text"):
        return {"text": saved["text"], "wrap_up": bool(saved.get("wrap_up")), "source": "brief"}
    return {"text": STANCE_TEXT[default_stance(fabric)], "wrap_up": bool(saved.get("wrap_up")), "source": "default"}


def root_of_workflow(fabric, workflow_id):
    """The root record of the request a workflow belongs to; None when it has none or it can't be read."""
    nested = getattr(fabric, "_nested_workflows", None)  # Set by the workflow runtime.
    if nested is None or workflow_id is None:
        return None
    try:
        delivery = nested.controller._journal(workflow_id).snapshot()["config"].get("completion_delivery")
        return None if delivery is None else nested.journal.root(delivery["root_id"])
    except Exception as noted:
        note_failure("task_brief.request_root_read_failed",
                     "The request's root record could not be read; the step has no request brief.",
                     component="task_brief", error=noted, code="request_root_unreadable",
                     correlation={"workflow_id": workflow_id})
        return None


# The depth of review follows the brief too. The reviewer reads the meaning; no code sorts findings.
REVIEW_DEPTH = (" If you are reviewing, it also says how deep to go: block for what breaks the request in ordinary "
                "use. Under a tight brief, or when the request is wrapping up, list corner cases as suggestions "
                "instead of blocking on them.")


def words(brief):
    """The brief as a step or the lead reads it."""
    text = "The brief for this request" + (" (the person's default; no brief was given)" if brief["source"] == "default"
                                           else "") + ": " + brief["text"]
    if brief["wrap_up"]:
        text += (" The request is wrapping up: take no new ideas, finish the work in progress, still fix real bugs, "
                 "and name ideas not taken as possible next steps.")
    return text


def sentence(brief):
    """A brief (as of_root gives it) as the sentence a workflow step's prompt carries."""
    return ("\n\n" + words(brief) + " It says how far to go; it does not change your role, your "
            "tools or what you may touch." + REVIEW_DEPTH)


def step_text(fabric, workflow_id):
    """The sentence a workflow step's prompt carries, read as the step starts. Empty when the workflow has no
    request root. Never fails a step."""
    try:
        root = root_of_workflow(fabric, workflow_id)
        if root is None:
            return ""
        return sentence(of_root(fabric, root))
    except Exception as noted:
        note_failure("task_brief.step_text_failed",
                     "The request brief could not be built for a step; the step prompt carries no brief.",
                     component="task_brief", error=noted, code="brief_sentence_failed",
                     correlation={"workflow_id": workflow_id})
        return ""


def may_change(root, principal_id):
    """The lead whose message began the request, or the person (any caller that isn't an agent)."""
    if not principal_id.startswith("capsule/"):
        return True
    origin = root.get("origin") or {}
    return origin.get("kind") == "user_message" and origin.get("capsule_id") == principal_id.removeprefix("capsule/")


def change(journal, root_id, *, text=None, wrap_up=None, by):
    """Save a change to the brief on the request's root; a short clash with another writer of the root is tried
    again. Returns the root as it stands."""
    from .harness_event_store import HarnessExecutionLeaseUnavailable
    for attempt in range(4):
        try:
            return journal.set_brief(root_id, text=text, wrap_up=wrap_up, by=by)
        except HarnessExecutionLeaseUnavailable:
            if attempt == 3:
                raise
            time.sleep(0.2)
