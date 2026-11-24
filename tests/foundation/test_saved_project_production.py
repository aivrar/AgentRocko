"""Saved editor work uses the existing review/render recipe without recreation."""

from dataclasses import replace

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceError,
)
from agent_rocko.vme_speech_plan import fingerprint
from .test_creator_production import production, finish, act


def saved_production(tmp_path):
    values = production(tmp_path)
    runtime, provider, manager, render, projects, context, request = values
    current = projects.load_current()
    selector = {"kind": "named", "name": "Existing film"}
    runtime.authority.create_named(
        owner_id=context.principal.principal_id,
        payload={
            "project": selector,
            "document": current["project"],
            "command_id": "existing-film",
            "idempotency_key": "existing-film",
        },
    )
    saved = runtime.authority.load(selector)
    request["plan"] = {
        "source_project": selector,
        "expected_revision": saved["revision"],
        "render": True,
    }
    return (*values, saved)


def test_saved_project_reuses_exact_content_then_reviews_renders_and_replays(tmp_path):
    runtime, provider, manager, render, projects, context, request, saved = (
        saved_production(tmp_path)
    )
    try:
        preview = runtime.binding().handler(
            context, {"action": "preview", "plan": request["plan"]}
        )
        assert preview["document"] == saved["project"]
        assert preview["provider_calls"] is preview["starts_process"] is False
        runtime.start(context, request)
        review = finish(runtime, context)
        assert review["state"] == "awaiting_review"
        assert runtime.authority.load(saved["selector"]) == saved
        assert not provider.jobs and not manager.calls and not render.calls
        act(runtime, context, "approve", expected_review_token=review["review_token"])
        assert finish(runtime, context)["state"] == "completed"
        assert len(render.calls) == 1 and not provider.jobs and not manager.calls
        assert runtime.start(context, request)["state"] == "completed"
        assert len(render.calls) == 1
        assert runtime.authority.load(saved["selector"]) == saved
        other = replace(
            context,
            principal=ApplicationPrincipal.internal("other", context.principal.scopes),
        )
        with pytest.raises(ApplicationServiceError, match="not found"):
            act(runtime, other, "status")
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_saved_project_stale_start_saves_nothing_and_manual_edit_requires_review(
    tmp_path,
):
    runtime, provider, manager, render, projects, context, request, saved = (
        saved_production(tmp_path)
    )
    try:
        stale = {
            **request,
            "plan": {**request["plan"], "expected_revision": saved["revision"] + 1},
        }
        with pytest.raises((ValueError, ApplicationServiceError)):
            runtime.start(context, stale)
        assert not runtime.store.enumerate_current(
            document_schema="agent-rocko.creator-production", limit=2
        )
        assert not render.calls and not manager.calls and not provider.jobs
        runtime.start(context, request)
        review = finish(runtime, context)
        runtime.speech.timeline.handler(
            context,
            {
                "action": "apply",
                "project": saved["selector"],
                "expected_revision": saved["revision"],
                "command_id": "manual-edit",
                "idempotency_key": "manual-edit",
                "command": {
                    "type": "add_track",
                    "track": {"track": 80, "type": "audio", "name": "Manual edit"},
                },
            },
        )
        with pytest.raises(ApplicationServiceError, match="changed since review"):
            act(
                runtime,
                context,
                "approve",
                expected_review_token=review["review_token"],
            )
        act(runtime, context, "resume")
        updated = finish(runtime, context)
        assert updated["review_token"] != review["review_token"]
        assert updated["review"]["revision"] == saved["revision"] + 1
        assert not render.calls and not manager.calls and not provider.jobs
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def attach_render(
    render, saved, request, *, state="completed", operation_id="existing-render"
):
    operation = {
        "operation_id": operation_id,
        "state": state,
        "selector": saved["selector"],
        "project_revision": saved["revision"],
        "project_change_token": saved["change_token"],
        "project_sha256": fingerprint(saved["project"]),
    }
    render.operations[operation["operation_id"]] = operation
    request["plan"]["source_render_operation_id"] = operation["operation_id"]
    return operation


@pytest.mark.parametrize("state", ["queued", "running", "completed"])
def test_saved_render_is_recorded_before_launch_and_never_dispatched_again(
    tmp_path, monkeypatch, state
):
    runtime, provider, manager, render, projects, context, request, saved = (
        saved_production(tmp_path)
    )
    try:
        operation = attach_render(render, saved, request, state=state)
        launch = runtime._launch

        def checked_launch(row, ctx, **kwargs):
            assert (
                row.document["receipts"]["adopted_render"]["operation_id"]
                == "existing-render"
            )
            assert (
                row.document["receipts"]["render_attempts"][0]["operation_id"]
                == "existing-render"
            )
            return launch(row, ctx, **kwargs)

        monkeypatch.setattr(runtime, "_launch", checked_launch)
        runtime.start(context, request)
        review = finish(runtime, context)
        assert review["state"] == "awaiting_review"
        # The external job finishes independently before approval.
        operation["state"] = "completed"
        act(runtime, context, "approve", expected_review_token=review["review_token"])
        complete = finish(runtime, context)
        assert complete["state"] == "completed"
        assert complete["receipts"]["render"]["operation_id"] == "existing-render"
        assert not render.calls and not provider.jobs and not manager.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "owner",
        "revision",
        "hash",
        "selector",
        "token",
        "uncertain",
        "failed",
        "disabled",
    ],
)
def test_saved_render_admission_refuses_mismatches_before_enrollment(
    tmp_path, monkeypatch, change
):
    runtime, provider, manager, render, projects, context, request, saved = (
        saved_production(tmp_path)
    )
    try:
        operation = attach_render(render, saved, request)
        if change in {"missing", "owner"}:

            def unavailable(ident, owner):
                raise KeyError("unavailable")

            monkeypatch.setattr(render, "operation", unavailable)
        elif change == "revision":
            operation["project_revision"] += 1
        elif change == "hash":
            operation["project_sha256"] = "a" * 64
        elif change == "selector":
            operation["selector"] = {"kind": "named", "name": "Other"}
        elif change == "token":
            operation["project_change_token"] = "different"
        elif change == "uncertain":
            operation["state"] = "indeterminate"
        elif change == "failed":
            operation["state"] = "failed"
        else:
            request["plan"]["render"] = False
        with pytest.raises((ValueError, KeyError, ApplicationServiceError)):
            runtime.start(context, request)
        assert not runtime.store.enumerate_current(
            document_schema="agent-rocko.creator-production", limit=2
        )
        assert not render.calls and not provider.jobs and not manager.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_missing_adopted_render_cannot_be_recreated_after_approval(tmp_path):
    runtime, provider, manager, render, projects, context, request, saved = (
        saved_production(tmp_path)
    )
    try:
        attach_render(render, saved, request)
        runtime.start(context, request)
        review = finish(runtime, context)
        del render.operations["existing-render"]
        act(runtime, context, "approve", expected_review_token=review["review_token"])
        blocked = finish(runtime, context)
        assert (
            blocked["state"] == "paused"
            and "adopted render is unavailable" in blocked["failure"]
        )
        assert not render.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


@pytest.mark.parametrize("state", ["running", "completed"])
def test_adopted_render_of_old_revision_cannot_complete_a_new_review(tmp_path, state):
    runtime, provider, manager, render, projects, context, request, saved = (
        saved_production(tmp_path)
    )
    try:
        attach_render(render, saved, request, state=state)
        runtime.start(context, request)
        finish(runtime, context)
        runtime.speech.timeline.handler(
            context,
            {
                "action": "apply",
                "project": saved["selector"],
                "expected_revision": saved["revision"],
                "command_id": "edit-after-adoption",
                "idempotency_key": "edit-after-adoption",
                "command": {
                    "type": "add_track",
                    "track": {"track": 81, "type": "audio", "name": "Edited"},
                },
            },
        )
        act(runtime, context, "resume")
        changed = finish(runtime, context)
        act(runtime, context, "approve", expected_review_token=changed["review_token"])
        blocked = finish(runtime, context)
        assert (
            blocked["state"] == "paused"
            and "different reviewed revision" in blocked["failure"]
        )
        assert render.operations["existing-render"]["state"] == state
        assert not render.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_published_saved_project_example_reaches_real_preview(tmp_path):
    from agent_rocko.api_contracts import load_api_examples

    runtime, provider, manager, render, projects, context, request, saved = (
        saved_production(tmp_path)
    )
    try:
        example = next(
            x
            for x in load_api_examples()["examples"]
            if x["id"] == "creator-production-saved-project"
        )
        payload = {
            **example["payload"],
            "plan": {
                **example["payload"]["plan"],
                "source_project": saved["selector"],
                "expected_revision": saved["revision"],
            },
        }
        result = runtime.binding().handler(context, payload)
        assert result["document"] == saved["project"]
        assert not render.calls and not provider.jobs
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


@pytest.mark.parametrize("active", [False, True])
def test_stopping_adoption_cannot_stop_the_original_requests_render(tmp_path, active):
    import time

    runtime, provider, manager, render, projects, context, request, saved = (
        saved_production(tmp_path)
    )
    try:
        original = attach_render(
            render, saved, request, state="running", operation_id="user/render:01"
        )
        runtime.start(context, request)
        review = finish(runtime, context)
        if active:
            act(
                runtime,
                context,
                "approve",
                expected_review_token=review["review_token"],
            )
            deadline = time.monotonic() + 5
            while (
                runtime.status("production-one", context.principal.principal_id)[
                    "stage"
                ]
                != "render"
            ):
                assert time.monotonic() < deadline
                time.sleep(0.01)
        act(runtime, context, "cancel")
        if active:
            finish(runtime, context)
        assert original["state"] == "running"
        assert not render.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()
