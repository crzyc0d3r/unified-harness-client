from uhp.models import Artifact, Response, StreamEvent


def test_output_text_concatenates_every_text_part():
    response = Response({
        "output": [
            {"type": "message", "content": [
                {"type": "output_text", "text": "one "},
                {"type": "output_text", "text": "two"},
            ]},
        ]
    })
    assert response.output_text == "one two"


def test_tool_calls_are_not_counted_as_text():
    response = Response({
        "output": [
            {"type": "function_call", "name": "shell", "arguments": "{}"},
            {"type": "message", "content": [{"type": "output_text", "text": "hi"}]},
        ]
    })
    assert response.output_text == "hi"
    assert len(response.tool_calls) == 1


def test_artifacts_are_read_from_annotations_and_deduplicated():
    citation = {
        "type": "container_file_citation", "container_id": "cntr_1",
        "file_id": "file_1", "filename": "report.md",
        "download_url": "/v1/containers/cntr_1/files/file_1/content",
    }
    response = Response({
        "output": [
            {"type": "message", "content": [
                {"type": "output_text", "text": "a", "annotations": [citation, citation]},
            ]},
        ]
    })
    assert [a.filename for a in response.artifacts] == ["report.md"]
    assert response.artifacts[0].container_id == "cntr_1"


def test_non_citation_annotations_are_ignored():
    response = Response({
        "output": [
            {"type": "message", "content": [
                {"type": "output_text", "text": "a",
                 "annotations": [{"type": "url_citation", "url": "http://x"}]},
            ]},
        ]
    })
    assert response.artifacts == []


def test_terminal_statuses():
    assert Response({"status": "completed"}).is_terminal
    assert Response({"status": "cancelled"}).is_terminal
    assert not Response({"status": "in_progress"}).is_terminal


def test_substitution_is_inferred_when_requested_model_differs():
    response = Response({
        "model": "model-a",
        "metadata": {"requested_model": "model-z"},
    })
    assert response.model_was_substituted is True


def test_no_substitution_when_the_models_match():
    response = Response({"model": "model-a", "metadata": {"requested_model": "model-a"}})
    assert response.model_was_substituted is False


def test_a_cancelled_stream_ends_with_failed_but_the_status_is_authoritative():
    event = StreamEvent({
        "type": "response.failed",
        "sequence_number": 9,
        "response": {"status": "cancelled"},
    })
    assert event.is_terminal
    assert event.response.status == "cancelled"


def test_missing_fields_never_raise():
    empty = Response({})
    assert empty.output_text == ""
    assert empty.artifacts == []
    assert empty.session_id is None
    assert empty.total_tokens is None
    assert empty.ignored_fields == []


def test_artifact_from_annotation_tolerates_absent_keys():
    artifact = Artifact.from_annotation({})
    assert artifact.file_id == ""
    assert artifact.download_url is None
