"""End-to-end tests over real HTTP against the bundled fake server."""

import pytest

from mockserver import FakeUHPServer
from uhp import UHPClient
from uhp.errors import AuthenticationError, InvalidRequestError


@pytest.fixture()
def server():
    srv = FakeUHPServer().start()
    try:
        yield srv
    finally:
        srv.stop()


@pytest.fixture()
def client(server):
    return UHPClient(server.base_url, server.api_key)


def test_runs_a_task_end_to_end(client):
    response = client.create_response("hello", harness_id="hx_alpha")
    assert response.status == "completed"
    assert response.session_id
    assert response.harness_id == "hx_alpha"
    assert "Completed in" in response.output_text
    assert {a.filename for a in response.artifacts} == {"index.html", "README.md"}


def test_the_same_request_shape_reaches_a_different_runtime(client):
    alpha = client.create_response("hello", harness_id="hx_alpha")
    beta = client.create_response("hello", harness_id="hx_beta")
    assert alpha.model != beta.model
    assert len(alpha.tool_calls) != len(beta.tool_calls)


def test_unknown_harness_is_a_404_with_a_pointed_param(client):
    with pytest.raises(InvalidRequestError) as excinfo:
        client.create_response("hello", harness_id="hx_nope")
    assert excinfo.value.code == "harness_not_found"
    assert excinfo.value.param == "metadata.harness_id"


def test_a_bad_credential_is_an_authentication_error(server):
    bad = UHPClient(server.base_url, "wrong-key")
    with pytest.raises(AuthenticationError):
        bad.create_response("hello")


def test_continuation_keeps_the_session_and_its_harness(client):
    first = client.create_response("step one", harness_id="hx_beta")
    second = client.continue_session(first.id, "step two")
    assert second.session_id == first.session_id
    assert second.harness_id == "hx_beta"


def test_streaming_produces_ordered_events_and_a_terminal(client):
    events = list(client.stream_response("hello", harness_id="hx_alpha"))
    assert events[0].type == "response.created"
    assert events[-1].is_terminal
    assert [e.sequence_number for e in events] == list(range(len(events)))
    text = "".join(e.delta for e in events if e.type == "response.output_text.delta")
    assert "read the input" in text


def test_stored_response_matches_the_stream(client):
    events = list(client.stream_response("hello", harness_id="hx_alpha"))
    response_id = events[0].response.id
    stored = client.get_response(response_id)
    assert stored.status == "completed"
    assert stored.artifacts


def test_session_files_include_artifacts_from_every_turn(client):
    first = client.create_response("one", harness_id="hx_alpha")
    client.continue_session(first.id, "two")
    files = client.list_session_files(first.session_id)
    assert len(files) == 4  # two files per turn


def test_artifacts_download_and_save(client, tmp_path):
    response = client.create_response("hello", harness_id="hx_alpha")
    written = client.save_artifacts(response, tmp_path)
    assert {p.name for p in written} == {"index.html", "README.md"}
    assert (tmp_path / "README.md").read_text().startswith("# Explainer")


def test_model_substitution_is_declared_not_silent(client):
    response = client.create_response("hello", harness_id="hx_alpha", model="model-z")
    assert response.model_was_substituted
    assert response.requested_model == "model-z"
    assert response.model == "model-a-pro"


def test_cancelling_an_unknown_response_is_tolerated(client):
    result = client.cancel_response("resp_does_not_exist")
    assert result.status == "cancelled"


def test_handoff_payload_carries_context_and_files(client):
    source = client.create_response("build it", harness_id="hx_alpha")
    payload = UHPClient.handoff_payload(source, "Now review the output.")
    assert "index.html" in payload
    assert "Now review the output." in payload
    # A different runtime starts a NEW session; it never resumes the first one.
    handed = client.create_response(payload, harness_id="hx_beta")
    assert handed.session_id != source.session_id
