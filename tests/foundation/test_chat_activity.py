from agent_rocko.chat_activity import activity_event


def test_activity_previews_redact_credentials_and_bound_unicode_bytes():
    event = activity_event("call-1", "tool", "failed", "Read file", details={
        "authorization": "Bearer never-display-this",
        "api_key": "never-display-this",
        "arguments": {"path": "sample.txt"},
        "large": ["\U0001f600" * 2000] * 20,
    })
    assert event.delta == ""
    assert event.event_type == "activity.progress"
    assert "never-display-this" not in event.activity["detail"]
    assert "sample.txt" in event.activity["detail"]
    assert len(event.activity["detail"].encode("utf-8")) <= 6144
