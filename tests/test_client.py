import pytest

from tests.fakes import RecordingTransport
from uhp import UHPClient
from uhp.errors import InvalidRequestError, ServerError


def make_client(transport, **kwargs):
    kwargs.setdefault("sleep", lambda _s: None)
    return UHPClient("http://server/api/harness", "k", transport=transport, **kwargs)


def completed(**overrides):
    payload = {
        "id": "resp_1",
        "object": "response",
        "status": "completed",
        "model": "model-a",
        "metadata": {"session_id": "hsess_1", "harness_id": "hx_alpha"},
        "output": [
            {"type": "message", "role": "assistant",
             "content": [{"type": "output_text", "text": "done", "annotations": []}]}
        ],
        "usage": {"total_tokens": 42},
    }
    payload.update(overrides)
    return payload


def test_harness_id_travels_in_metadata_not_at_the_top_level():
    transport = RecordingTransport()
    transport.push_json(completed())
    make_client(transport).create_response("hi", harness_id="hx_alpha")

    body = transport.last_json
    assert body["metadata"]["harness_id"] == "hx_alpha"
    assert "harness_id" not in body


def test_request_carries_auth_and_protocol_version():
    transport = RecordingTransport()
    transport.push_json(completed())
    make_client(transport).create_response("hi")

    headers = transport.calls[-1]["headers"]
    assert headers["Authorization"] == "Bearer k"
    assert headers["UHP-Version"] == "2026-09-12"


def test_optional_fields_are_omitted_when_unset():
    transport = RecordingTransport()
    transport.push_json(completed())
    make_client(transport).create_response("hi")

    body = transport.last_json
    assert body == {"input": "hi", "stream": False}


def test_budgets_are_forwarded_when_given():
    transport = RecordingTransport()
    transport.push_json(completed())
    make_client(transport).create_response(
        "hi", model="m", max_step=5, timeout_seconds=30, instructions="be brief"
    )

    body = transport.last_json
    assert body["model"] == "m"
    assert body["max_step"] == 5
    assert body["timeout_seconds"] == 30
    assert body["instructions"] == "be brief"


def test_continuation_chains_on_the_response_id():
    transport = RecordingTransport()
    transport.push_json(completed(id="resp_2"))
    make_client(transport).continue_session("resp_1", "now add tests")

    body = transport.last_json
    assert body["previous_response_id"] == "resp_1"
    assert "metadata" not in body  # the session already fixes the harness


def test_sending_a_harness_id_with_a_continuation_is_refused_locally():
    transport = RecordingTransport()
    client = make_client(transport)
    with pytest.raises(ValueError, match="harness_mismatch"):
        client.create_response("x", previous_response_id="resp_1", harness_id="hx_beta")
    assert transport.calls == []  # never left the process


def test_model_substitution_is_detected_from_metadata():
    transport = RecordingTransport()
    transport.push_json(completed(
        model="model-a",
        metadata={"session_id": "s", "harness_id": "h",
                  "requested_model": "model-z", "model_fallback": True},
    ))
    response = make_client(transport).create_response("hi", model="model-z")

    assert response.model_was_substituted is True
    assert response.requested_model == "model-z"
    assert response.model == "model-a"


def test_ignored_fields_are_surfaced():
    transport = RecordingTransport()
    transport.push_json(completed(
        metadata={"session_id": "s", "harness_id": "h", "ignored_fields": ["tools"]}
    ))
    response = make_client(transport).create_response("hi")
    assert response.ignored_fields == ["tools"]


def test_retries_a_server_error_then_succeeds():
    transport = RecordingTransport()
    transport.push_error(503, "server_error", "harness_unavailable")
    transport.push_json(completed())
    response = make_client(transport).create_response("hi")

    assert response.status == "completed"
    assert len(transport.calls) == 2


def test_does_not_retry_an_invalid_request():
    transport = RecordingTransport()
    transport.push_error(404, "invalid_request_error", "harness_not_found")
    with pytest.raises(InvalidRequestError):
        make_client(transport).create_response("hi", harness_id="nope")
    assert len(transport.calls) == 1


def test_gives_up_after_max_retries():
    transport = RecordingTransport()
    for _ in range(3):
        transport.push_error(500, "server_error", "server_error")
    with pytest.raises(ServerError):
        make_client(transport, max_retries=2).create_response("hi")
    assert len(transport.calls) == 3


def test_retry_after_is_honoured_verbatim():
    slept: list[float] = []
    transport = RecordingTransport()
    transport.push_error(429, "rate_limit_error", "rate_limited", headers={"Retry-After": "1.5"})
    transport.push_json(completed())
    make_client(transport, sleep=slept.append).create_response("hi")
    assert slept == [1.5]


def test_stream_yields_events_in_order():
    transport = RecordingTransport()
    transport.push_sse([
        {"type": "response.created", "sequence_number": 0, "response": completed(status="in_progress")},
        {"type": "response.output_text.delta", "sequence_number": 1, "delta": "he"},
        {"type": "response.output_text.delta", "sequence_number": 2, "delta": "llo"},
        {"type": "response.completed", "sequence_number": 3, "response": completed()},
    ])
    events = list(make_client(transport).stream_response("hi", harness_id="hx_alpha"))

    assert [e.type for e in events][0] == "response.created"
    assert events[-1].is_terminal
    assert "".join(e.delta for e in events) == "hello"
    assert transport.calls[-1]["json"]["stream"] is True
    assert transport.calls[-1]["headers"]["Accept"] == "text/event-stream"


def test_stream_raises_on_a_dropped_event():
    from uhp.sse import SequenceGap

    transport = RecordingTransport()
    transport.push_sse([
        {"type": "response.created", "sequence_number": 0},
        {"type": "response.output_text.delta", "sequence_number": 2, "delta": "x"},
    ])
    with pytest.raises(SequenceGap):
        list(make_client(transport).stream_response("hi"))


def test_wait_for_polls_until_terminal():
    transport = RecordingTransport()
    transport.push_json(completed(status="in_progress"))
    transport.push_json(completed(status="in_progress"))
    transport.push_json(completed(status="completed"))
    response = make_client(transport).wait_for("resp_1", poll_interval=0)
    assert response.status == "completed"
    assert len(transport.calls) == 3


def test_transport_failure_is_retried_then_reraised():
    from uhp.transport import TransportError

    transport = RecordingTransport()
    transport.push_transport_error()
    transport.push_json(completed())
    assert make_client(transport).create_response("hi").status == "completed"

    dead = RecordingTransport()
    for _ in range(3):
        dead.push_transport_error()
    with pytest.raises(TransportError):
        make_client(dead, max_retries=2).create_response("hi")
