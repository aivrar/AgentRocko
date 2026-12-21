"""What an owner's turn really did, from the host's receipts and workflow state, never from the model's words.

P93: with only reply text in its history, a model wrote "queued ... as workflow `x`" twice, and nothing had started. So
every owner reply carries a line the host writes from its own receipts, which reaches the person and the next turn's
history in any language. Claim words only decide whether the model gets one chance to correct itself. The record
doesn't depend on them.
"""
import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import replace

from .chat_reply import HOST_RECORD_PREFIX
from .model_provider import MAX_MODEL_CONTENT_CHARS
from .self_build_task_tools import TASK_BUILD_EFFECT_TOOLS
from .workspace_task_tools import WORKSPACE_EFFECT_TOOLS

_CREATE = "application.orchestrators.create_workflow"
_RUN = "application.orchestrators.run_workflow"
_PENDING_DISPATCH = {
    "queued": "queued for dispatch",
    "queued_for_restart": "queued for dispatch after restart",
    "scheduled": "scheduled for a future start",
    "waiting_message": "waiting for its trigger message",
}
_START_CHANGE = "application.orchestrators.start_change"
_TESTS = "application.workspaces.run_tests"
_MANAGE = "application.workspaces.manage"
_APPLICATION_UPDATE = "application.self_build.application_update"
_ARTIFACT_ID = re.compile(r"sha256:[0-9a-f]{64}")
_MODEL_WRITTEN = re.compile(r"^\W*Host record for this turn:.*$\n?", re.M | re.I)
_CLAIM = re.compile(r"\b(?:queued|now running|running in the background|will run in the background|i will report|"
                    r"i'll report|i've started|i have started|kicked off)\b", re.I)
_NAMED = re.compile(r"\bworkflow\s+[`'\"]([A-Za-z0-9][A-Za-z0-9._:-]{0,127})[`'\"]", re.I)


# Source313a: a turn whose every tool call went to a tool declared read-only, with no work on the host's record.
# What the lead is told once before its answer goes out, the sentence the person reads above an answer the lead
# could no longer act on, and the saved mark of the telling. Both say only what that fact proves.
NO_WORK_NOTE = (
    "Host record: this turn only looked things up. It started no workflow and changed nothing. If your answer "
    "reports work as done, that work was done earlier, not now. Either say so plainly (which request it "
    "was, and when) and show it as earlier work, or start the work now. Any tool the catalog (tool.catalog_page) "
    "lists for you is yours to use: load it with tool.schema by its exact tool_id and call it. Say a tool is not "
    "available to you only after a call to it was refused, and quote that refusal. "  # sw26
    "If your answer does not report work as done "
    "(it answers a question, or says what is waiting on the person or was refused), send it again as it is.")
NOTHING_RAN = ("This turn only looked things up: it started no workflow and changed nothing. If the answer below "
               "reports finished work, that work is from earlier.")
NO_WORK_EVENT = "mediated_model_turn.no_work_reminder"
_UPDATE_TURN = "application-update-"
# How a workflow was accepted, when the reply must say so: G4 (Source160) and the fast path (Source196).
_ACCEPTED_AS = {
    "reviews_accepted_untested": "was accepted on reviewer approval; it ran no test stage of its own",
    "host_test_accepted_unreviewed": "was accepted on its own passing test with no separate reviewer, as a small change",
}
_UPDATE_DONE = {
    "completed": "the application update this task requested was installed (source {revision}) and Rocko restarted to run it",
    "rolled_back": "the application update this task requested was rolled back, so the previous version is running",
    "cancelled": "the application update this task requested was cancelled and not applied",
}


def update_result(request):
    """Source155: the update a host notice turn reports, from the host's own notice text, or None."""
    request_id = getattr(request, "request_id", None)
    if not isinstance(request_id, str) or not request_id.startswith(_UPDATE_TURN):
        return None
    from .application_source_update import EVENT
    from .harness_context import WORKFLOW_NOTIFICATION_PREFIX
    for message in getattr(request, "messages", ()):
        text = message.content.removeprefix(WORKFLOW_NOTIFICATION_PREFIX)
        if _UPDATE_TURN + hashlib.sha256(text.encode("utf-8")).hexdigest() != request_id:
            continue
        try:
            value = json.loads(text)
        except ValueError:
            return None
        update = value.get("update") if isinstance(value, Mapping) and value.get("origin") == EVENT else None
        return update if isinstance(update, Mapping) and update.get("state") in _UPDATE_DONE else None
    return None


_COMPLETION_TURN = "workflow-completion-"


def completion_result(request):
    """G4 (Source160): the workflow completion a host notice turn reports, from the host's own notice, or None."""
    request_id = getattr(request, "request_id", None)
    if not isinstance(request_id, str) or not request_id.startswith(_COMPLETION_TURN):
        return None
    from .harness_context import WORKFLOW_NOTIFICATION_PREFIX
    from .workflow_completion_notice import _canonical
    for message in getattr(request, "messages", ()):
        try:
            value = json.loads(message.content.removeprefix(WORKFLOW_NOTIFICATION_PREFIX))
        except ValueError:
            continue
        if not isinstance(value, Mapping) or value.get("origin") != "workflow.completion":
            continue
        source, completion = value.get("source"), value.get("completion")
        if not isinstance(source, Mapping) or not isinstance(completion, Mapping):
            continue
        identity = _canonical([source.get("stream_id"), source.get("event_id"), source.get("event_hash")])
        if _COMPLETION_TURN + hashlib.sha256(identity.encode("utf-8")).hexdigest() == request_id:
            return completion
    return None


def _patch_part(patch):
    """Source186: where the project's patch is, what it holds, and how to apply it."""
    files = [str(row.get("path")) for row in patch.get("files", ()) if isinstance(row, Mapping)]
    named = ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
    if patch.get("patch_path"):
        text = (f"saved this project's changes as a patch ({len(files)} file{'' if len(files) == 1 else 's'}: "
                f"{named}): {patch['patch_path']}; to apply it, in the folder the project's files came from run git "
                "apply --check with that file, then git apply (or patch -p1 -i); only AR's copy was changed")
    else:
        text = "changed only pictures in this project; only AR's copy was changed"  # picfix1
    # picfix1: pictures are not in a text patch. Fix round (2, 3): every picture is named, each with what to do: its
    # link, its deletion, or that it could not be saved and is still in AR's copy. No count bound here: pictures are
    # bounded by the copy's scan (MAX_WORKSPACE_SNAPSHOT_FILES) and the turn's text by its own record.
    pictures = [row for row in patch.get("pictures", ()) if isinstance(row, Mapping)]
    if pictures:
        def said(row):
            if row.get("change") == "deleted":
                return f"{row.get('path')} is deleted (remove it by hand)"
            if isinstance(row.get("artifact_id"), str) and _ARTIFACT_ID.fullmatch(row["artifact_id"]):
                return f"{row.get('path')} at {artifact_link(row['artifact_id'])}"
            return f"{row.get('path')} could not be saved with a link; it is still in AR's copy at that path"
        one = len(pictures) == 1
        text += ((f"; {len(pictures)} changed picture{'' if one else 's'} {'is' if one else 'are'} not in the patch, "
                  "take each with it: " if patch.get("patch_path")
                  else f"; the changed picture{'' if one else 's'}: ")
                 + "; ".join(said(row) for row in pictures))
    left = patch.get("left_out_count") if isinstance(patch.get("left_out_count"), int) else 0
    if left:
        shown = ", ".join(f"{row.get('path')} ({row.get('reason')})" for row in list(patch.get("left_out", ()))[:3]
                          if isinstance(row, Mapping))
        text += f"; {left} file{'' if left == 1 else 's'} left out of the patch: {shown}" + (" and more" if left > 3 else "")
    # Source210 (F3): the changed files as they are now, each with a link the person opens.
    saved = [row for row in patch.get("snapshots", ()) if isinstance(row, Mapping)
             and isinstance(row.get("artifact_id"), str) and _ARTIFACT_ID.fullmatch(row["artifact_id"])]
    if saved:
        text += "; to read a changed file as it is now, open " + ", ".join(
            f"{row.get('path')} at {artifact_link(row['artifact_id'])}" for row in saved[:5])
    failed = patch.get("snapshot_errors")
    if isinstance(failed, (list, tuple)) and failed:
        text += (f"; a readable copy of {len(failed)} changed file{'' if len(failed) == 1 else 's'} could not be "
                 "saved, but the patch holds the change")
    if patch.get("git_folder") and patch.get("capsule_id"):
        # Source192: the files came from a git repo the person listed, so a branch there is the other hand-off.
        text += (f"; the files came from the git repo at {patch['git_folder']}, so Rocko can also write these changes "
                 f"to a new branch there if the person asks: workspaces.manage write_back_prepare with capsule_id "
                 f"{patch['capsule_id']}, then the write_back it returns, which waits for the person's approval; their "
                 "working files and current branch stay as they are")
    return text


def _payload(arguments):
    """Source193: an application tool's request, structured or as JSON text."""
    if not isinstance(arguments, Mapping):
        return {}
    payload = arguments.get("payload")
    if not isinstance(payload, Mapping):
        try:
            payload = json.loads(arguments.get("payload_json") or "{}")
        except (TypeError, ValueError):
            return {}
    return payload if isinstance(payload, Mapping) else {}


def artifact_link(artifact_id):
    """Source193: where the person's browser opens a saved file: the UI's own content route on AR's port."""
    from urllib.parse import quote
    port = os.environ.get("AR_PORT", "10190")
    port = port if port.isascii() and port.isdigit() and 0 < int(port) < 65536 else "10190"
    return f"http://127.0.0.1:{port}/api/ui/v1/artifacts/{quote(artifact_id, safe='')}/content"


class TurnRecord:
    """Filled from receipts as the turn runs. Saved calls take the same path on a resume, so the record comes out the same."""

    def __init__(self, update=None, completion=None, patch=None):
        self.update = update  # Source155: the host's notice of an application update this turn reports.
        # Source186: the .patch the host saved when a project workflow was accepted (project_patch's result).
        self.patch = (patch if isinstance(patch, Mapping) and (patch.get("patch_path") or patch.get("pictures"))
                      else None)  # picfix1: a change of pictures only is delivered too.
        # G4 (Source160), Source196: a workflow accepted without either a test stage or a reviewer.
        self.accepted_as = ((completion.get("workflow_id"), _ACCEPTED_AS[completion["reason"]])
                            if isinstance(completion, Mapping) and completion.get("status") == "accepted"
                            and completion.get("reason") in _ACCEPTED_AS else None)
        # Source309d: a workflow that reached the round guard while still improving, in plain words.
        if (isinstance(completion, Mapping) and completion.get("status") == "blocked"
                and str(completion.get("reason") or "").startswith("round_guard_handover")):
            self.accepted_as = (completion.get("workflow_id"),
                                f"stopped after {completion.get('round_count')} rounds while its repairs were still "
                                "improving, and was handed back with what is left")
        self.created = []
        self.started = []
        self.pending_runs = {}
        self.changes = 0
        self.test_runs = 0
        self.build_steps = 0
        self.asked_about = set()  # Source162: workflows this turn's own tool calls named, whatever came back.
        self.write_backs = []  # Source193: branches written to (or removed from) the person's git repo.
        self.artifacts = []  # Source193: files a tool saved this turn, each with a link the person opens.
        self.stops = []  # Source243: host stops the person must hear about, typed on a refusal's saved detail.
        self.only_read = True  # Source313a: no call so far went to a tool that is not declared read-only.
        # CLI52: an application update this turn's own apply call queued for the guardian to install.
        self.queued_update = None

    def refused(self, failure_detail):
        """Source243: a refusal that carries a typed stop. Saved details take the same path on a resume."""
        from .typed_failure_facts import named_stop
        stop = named_stop(failure_detail)
        if stop is not None and stop["kind"] in _STOP_LINES and stop not in self.stops:
            self.stops.append(stop)

    def asked(self, calls):
        """Source162: a workflow this turn looked up may be named in the reply without that being a claim."""
        for call in calls:
            arguments = getattr(call, "arguments", None)
            if not isinstance(arguments, Mapping):
                continue
            # Source165: application tools carry their request in `payload` (`application.orchestrators.read`).
            payload = arguments.get("payload")
            workflow_id = arguments.get("workflow_id")
            if workflow_id is None and isinstance(payload, Mapping):
                workflow_id = payload.get("workflow_id")
            if isinstance(workflow_id, str):
                self.asked_about.add(workflow_id)

    def note(self, tool_id, arguments, result):
        # Only an oversized result sets this (`_bounded_tool_result`), but then the host hasn't seen the outcome.
        if isinstance(result, Mapping) and result.get("ok") is False:
            return
        body = result.get("result") if isinstance(result, Mapping) else None
        body = body if isinstance(body, Mapping) else result if isinstance(result, Mapping) else {}
        if tool_id == _MANAGE and _payload(arguments).get("action") in ("write_back", "write_back_undo") and isinstance(
                body.get("branch"), str):
            # Source196: the approved request names exactly the files written (write_back refuses any other list).
            files = _payload(arguments).get("files")
            files = files if isinstance(files, list) else body.get("files")
            self.write_backs.append({"removed": body.get("removed") is True, "branch": body["branch"][:200],
                                     "commit": str(body.get("commit"))[:12], "folder": str(body.get("folder"))[:400],
                                     "files": len(files) if isinstance(files, list) else 0})
        artifact = body.get("artifact")
        # Reads return the artifact they read (orchestrators.read, the harness store): only a saved file counts.
        if (isinstance(artifact, Mapping) and not tool_id.endswith(".read") and body.get("artifact_store") is None
                and isinstance(artifact.get("artifact_id"), str) and _ARTIFACT_ID.fullmatch(artifact["artifact_id"])
                and artifact["artifact_id"] not in {row["artifact_id"] for row in self.artifacts}):
            media = artifact.get("media_type")
            self.artifacts.append({"artifact_id": artifact["artifact_id"],
                                   "media_type": media[:80] if isinstance(media, str) and media else "file"})
        if tool_id == _APPLICATION_UPDATE and body.get("state") == "queued":
            self._queued(arguments, body)
        workflow_id = arguments.get("workflow_id") if isinstance(arguments, Mapping) else None
        if tool_id == _START_CHANGE and isinstance(arguments, Mapping) and isinstance(arguments.get("project"), str):
            # Source210 (P206F): start_change runs create_workflow and run_workflow as its own steps. Only a step
            # done by this call counts; a replayed one was done by an earlier call.
            steps = body.get("steps_done")
            for step in steps if isinstance(steps, (list, tuple)) else ():
                if (isinstance(step, Mapping) and step.get("replayed") is False
                        and step.get("step") in ("workflow", "run")):
                    rows = self.created if step["step"] == "workflow" else self.started
                    if arguments["project"] not in rows:
                        rows.append(arguments["project"])
        elif (tool_id in (_CREATE, _RUN) and isinstance(workflow_id, str)
              and body.get("status") != "suggested"):  # Source309b
            if tool_id == _RUN:
                dispatch = body.get("dispatch")
                state = dispatch.get("state") if isinstance(dispatch, Mapping) else None
                if isinstance(state, str) and state in _PENDING_DISPATCH:
                    self.pending_runs[workflow_id] = state
                    return
            rows = self.created if tool_id == _CREATE else self.started
            if workflow_id not in rows:
                rows.append(workflow_id)
        elif tool_id == _TESTS:
            self.test_runs += 1
        elif tool_id in WORKSPACE_EFFECT_TOOLS:
            self.changes += 1
        elif tool_id in TASK_BUILD_EFFECT_TOOLS:
            self.build_steps += 1

    def _queued(self, arguments, body):
        """CLI52: an apply request for one named candidate that the host answered as queued."""
        payload = _payload(arguments)
        action = (arguments.get("action") if isinstance(arguments, Mapping) else None) or payload.get("action")
        if action not in (None, "apply"):
            return
        candidate = (arguments.get("candidate_id") if isinstance(arguments, Mapping) else None) or payload.get(
            "candidate_id")
        if not isinstance(candidate, str) or not candidate:
            return
        req = body.get("request") if isinstance(body.get("request"), Mapping) else {}
        if isinstance(req.get("candidate_id"), str) and req["candidate_id"] != candidate:
            return
        rev = req.get("source_revision") or body.get("source_revision")
        self.queued_update = {"state": "queued", "source_revision": rev if isinstance(rev, str) and rev else None}

    @property
    def did_work(self):
        return bool(self.update or self.accepted_as or self.patch or self.created or self.started or self.pending_runs
                    or self.changes or self.test_runs or self.build_steps or self.write_backs or self.artifacts
                    or self.queued_update)

    def called(self, effect):
        """Source313a: the declared effect of a tool this turn called. Anything but read_only, or no declared
        effect at all, means the turn did more than look."""
        if effect != "read_only":
            self.only_read = False

    def looked_only(self, calls):
        """Source313a: every tool call of the turn went to a tool declared read-only, and the host has no work and
        no typed stop of its own to show for it."""
        return calls > 0 and self.only_read and not self.did_work and not self.stops

    def line(self):
        parts = []
        if self.update:
            parts.append(_UPDATE_DONE[self.update["state"]].format(revision=str(self.update.get("source_revision"))[:12]))
        if self.queued_update:
            revision = self.queued_update.get("source_revision")
            parts.append(f"queued an application update (source {revision[:12]})" if revision
                         else "queued an application update")
        if self.accepted_as:
            # Source171: only the workflow's own stages are known here; a self-build's qualification may have run tests.
            parts.append(f"workflow `{self.accepted_as[0]}` {self.accepted_as[1]}")
        if self.patch:
            # Source196: once this turn wrote the branch, the offer to write it is stale.
            written = any(not row["removed"] for row in self.write_backs)
            parts.append(_patch_part({**self.patch, "git_folder": None} if written else self.patch))
        for row in self.write_backs:
            if row["removed"]:
                parts.append(f"removed the branch {row['branch']} from the git repo at {row['folder']}")
            else:
                parts.append(f"wrote {row['files']} file{'' if row['files'] == 1 else 's'} to the new branch "
                             f"{row['branch']} (commit {row['commit']}) in the git repo at {row['folder']}; the "
                             "person's working files and current branch were not changed")
        for row in self.artifacts[:5]:
            parts.append(f"saved a file ({row['media_type']}): open it at {artifact_link(row['artifact_id'])} "
                         "(it is also in the Media Library)")
        if len(self.artifacts) > 5:
            parts.append(f"saved {len(self.artifacts) - 5} more files, in the Media Library")
        if self.started:
            parts.append("started workflow " + ", ".join(f"`{name}`" for name in self.started))
        pending = {name: state for name, state in self.pending_runs.items() if name not in self.started}
        for name, state in pending.items():
            parts.append(f"workflow `{name}` was {_PENDING_DISPATCH[state]}")
        waiting = [name for name in self.created if name not in self.started and name not in pending]
        if waiting:
            parts.append("created but did not start workflow " + ", ".join(f"`{name}`" for name in waiting))
        if self.changes:
            parts.append(f"changed files {self.changes} time{'' if self.changes == 1 else 's'}")
        if self.test_runs:
            parts.append(f"ran tests {self.test_runs} time{'' if self.test_runs == 1 else 's'}")
        if self.build_steps:
            parts.append(f"ran {self.build_steps} self-build step{'' if self.build_steps == 1 else 's'}")
        for stop in self.stops[:3]:
            files = ", ".join(stop["files"][:6]) + (f" and {len(stop['files']) - 6} more" if len(stop["files"]) > 6
                                                    else "")
            parts.append(_STOP_LINES[stop["kind"]].format(files=files, count=len(stop["reasons"]),
                                                          reasons="; ".join(stop["reasons"])))
        return HOST_RECORD_PREFIX + ("; ".join(parts) if parts else "no workflow was started and no file changed") + "."

    def marked(self, result, *, quiet=False, nothing_ran=False):
        """The reply with the host's line on it. A line the model wrote itself goes, so only the host's is left.
        Source313a: nothing_ran puts the host's plain sentence above the answer in place of the line under it."""
        text = _MODEL_WRITTEN.sub("", result.content).rstrip()
        if nothing_ran:
            room = max(0, MAX_MODEL_CONTENT_CHARS - len(NOTHING_RAN) - 2)
            return replace(result, content=NOTHING_RAN + ("\n\n" + text[:room] if text and room else ""))
        if quiet and not self.did_work and not self.stops and text == result.content.rstrip():
            return result
        line = self.line()
        max_line = max(3, MAX_MODEL_CONTENT_CHARS // 2)
        if len(line) > max_line:
            line = line[: max_line - 3] + "..."
        room = max(0, MAX_MODEL_CONTENT_CHARS - len(line) - 2)
        # `response_sha256` stays as it is: it covers the bytes the provider sent, not this text.
        return replace(result, content=(text[:room] + "\n\n" if text and room else "") + line)


# Source243: what the host says under the reply for each typed stop it knows.
_STOP_LINES = {"repeated_target": ("did not start another workflow on {files}: the last {count} there were blocked "
                                   "({reasons}) and no change to those files was accepted since; a new message can "
                                   "start again"),
               # Source305 (item 4): a re-review that changed nothing was blocked again.
               "no_progress_followup": ("did not start another workflow: the last one re-checked the work without "
                                        "changing it and was blocked again ({reasons}); a new message can start "
                                        "again")}


def unbacked_claim(text, record, work_state):
    """True when the reply claims work the host can show isn't there. It can't fail a turn."""
    if "workflow" not in text.lower():
        return False
    try:
        state = None if work_state is None else work_state()
        if state is None:
            return False
        activity, known = state
        # A proof: the reply names a workflow that doesn't exist. Words can't misfire on a workflow that does.
        # Source162: a workflow this turn asked about ("it does not exist") counts only with a claim about it.
        if any(name not in record.created and not known(name)
               and (name not in record.asked_about or _CLAIM.search(text) is not None)
               for name in _NAMED.findall(text)):
            return True
        nothing_running = activity.get("state") == "available" and not activity.get("workflows")
        # CLI52: an update this turn queued backs "queued"; a named workflow above still has to exist.
        return (nothing_running and not record.started and not getattr(record, "pending_runs", None)
                and not getattr(record, "queued_update", None) and _CLAIM.search(text) is not None)
    except Exception:
        return False


__all__ = ["TurnRecord", "unbacked_claim"]
