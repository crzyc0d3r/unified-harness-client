"""A Server-Sent Events reader with the protocol's ordering check built in.

The protocol requires ``sequence_number`` to start at 0 and increase by exactly
one per event, precisely so a client can notice a dropped event instead of
silently rendering a gap. :class:`SequenceTracker` is that check.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Iterator


class SequenceGap(RuntimeError):
    """Raised when the event stream skipped a sequence number."""

    def __init__(self, expected: int, got: int) -> None:
        super().__init__(f"event stream skipped: expected sequence {expected}, got {got}")
        self.expected = expected
        self.got = got


class SequenceTracker:
    """Verifies that sequence numbers are contiguous and start at zero."""

    def __init__(self) -> None:
        self.expected = 0

    def check(self, sequence_number: int) -> None:
        if sequence_number < 0:
            # Event carried no usable sequence number; nothing to verify.
            return
        if sequence_number != self.expected:
            raise SequenceGap(self.expected, sequence_number)
        self.expected += 1


def iter_sse_payloads(chunks: Iterable[bytes]) -> Iterator[dict[str, Any]]:
    """Decode a byte stream of SSE messages into JSON payloads.

    Handles the parts of the SSE grammar that matter here: ``data:`` lines with
    an optional leading space, multi-line ``data`` accumulation, comment lines
    beginning with ``:``, and blank-line message termination. Non-JSON payloads
    and the ``[DONE]`` sentinel some servers append are skipped rather than
    raising, because a malformed keep-alive should not kill a live task.
    """
    buffer = b""
    data_lines: list[str] = []

    def flush() -> Iterator[dict[str, Any]]:
        nonlocal data_lines
        if not data_lines:
            return
        payload = "\n".join(data_lines)
        data_lines = []
        if payload.strip() in ("", "[DONE]"):
            return
        try:
            parsed = json.loads(payload)
        except ValueError:
            return
        if isinstance(parsed, dict):
            yield parsed

    for chunk in chunks:
        if not chunk:
            continue
        buffer += chunk
        while b"\n" in buffer:
            line_bytes, buffer = buffer.split(b"\n", 1)
            line = line_bytes.rstrip(b"\r").decode("utf-8", errors="replace")
            if line == "":
                yield from flush()
            elif line.startswith(":"):
                continue  # comment / keep-alive
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" "))
            # Other SSE fields (event:, id:, retry:) are not used by UHP.

    if buffer:
        line = buffer.rstrip(b"\r").decode("utf-8", errors="replace")
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip(" "))
    yield from flush()
