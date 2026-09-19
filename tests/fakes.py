"""A transport that answers from a script, so tests never touch a network."""

from __future__ import annotations

import json
from typing import Any, Mapping

from uhp.transport import HTTPResponse, TransportError


class RecordingTransport:
    """Returns queued responses and records every request it was given."""

    def __init__(self, queue: list[Any] | None = None) -> None:
        self.queue = list(queue or [])
        self.calls: list[dict[str, Any]] = []

    def push_json(self, payload: dict[str, Any], status: int = 200) -> None:
        self.queue.append(
            HTTPResponse(status=status, headers={}, body=json.dumps(payload).encode())
        )

    def push_error(self, status: int, type_: str, code: str, message: str = "boom",
                   headers: dict[str, str] | None = None) -> None:
        body = json.dumps(
            {"error": {"type": type_, "code": code, "message": message,
                       "param": None, "detail": None}}
        ).encode()
        self.queue.append(HTTPResponse(status=status, headers=headers or {}, body=body))

    def push_sse(self, events: list[dict[str, Any]]) -> None:
        payload = "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()
        self.queue.append(
            HTTPResponse(status=200, headers={}, body=b"", chunks=iter([payload]))
        )

    def push_transport_error(self) -> None:
        self.queue.append(TransportError("connection refused"))

    def request(self, method: str, url: str, headers: Mapping[str, str],
                body: bytes | None = None, stream: bool = False,
                timeout: float | None = None) -> HTTPResponse:
        parsed = None
        if body and headers.get("Content-Type", "").startswith("application/json"):
            parsed = json.loads(body.decode())
        self.calls.append(
            {"method": method, "url": url, "headers": dict(headers),
             "json": parsed, "body": body, "stream": stream}
        )
        if not self.queue:
            raise AssertionError(f"unexpected request: {method} {url}")
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def last_json(self) -> dict[str, Any]:
        return self.calls[-1]["json"]
