import pytest

from uhp.sse import SequenceGap, SequenceTracker, iter_sse_payloads


def chunks(text: str, size: int = 7):
    data = text.encode()
    return [data[i:i + size] for i in range(0, len(data), size)]


def test_parses_events_split_across_arbitrary_chunk_boundaries():
    stream = 'data: {"type":"a","sequence_number":0}\n\ndata: {"type":"b","sequence_number":1}\n\n'
    got = list(iter_sse_payloads(chunks(stream, 5)))
    assert [e["type"] for e in got] == ["a", "b"]


def test_accepts_data_without_leading_space():
    got = list(iter_sse_payloads([b'data:{"type":"a"}\n\n']))
    assert got == [{"type": "a"}]


def test_joins_multi_line_data_fields():
    stream = b'data: {"type":\ndata: "a"}\n\n'
    assert list(iter_sse_payloads([stream])) == [{"type": "a"}]


def test_skips_comments_and_done_sentinel():
    stream = b': keep-alive\n\ndata: [DONE]\n\ndata: {"type":"a"}\n\n'
    assert list(iter_sse_payloads([stream])) == [{"type": "a"}]


def test_malformed_payload_is_skipped_not_raised():
    stream = b'data: not json\n\ndata: {"type":"a"}\n\n'
    assert list(iter_sse_payloads([stream])) == [{"type": "a"}]


def test_flushes_a_final_event_with_no_trailing_blank_line():
    assert list(iter_sse_payloads([b'data: {"type":"a"}'])) == [{"type": "a"}]


def test_tracker_accepts_contiguous_sequence():
    tracker = SequenceTracker()
    for n in range(5):
        tracker.check(n)


def test_tracker_raises_on_a_gap():
    tracker = SequenceTracker()
    tracker.check(0)
    with pytest.raises(SequenceGap) as excinfo:
        tracker.check(2)
    assert excinfo.value.expected == 1
    assert excinfo.value.got == 2


def test_tracker_requires_the_stream_to_start_at_zero():
    with pytest.raises(SequenceGap):
        SequenceTracker().check(1)
