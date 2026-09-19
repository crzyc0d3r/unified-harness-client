"""HTTP plumbing, isolated behind one small interface.

Keeping transport separate is what lets the test suite exercise the client's
request shaping and retry policy without a network, and what lets an
application swap in its own pooled HTTP stack later.
"""

from __future__ import annotations

import mimetypes
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping, Protocol
from urllib import request as urlrequest
from urllib.error import HTTPError, URLError


@dataclass
class HTTPResponse:
    status: int
    headers: dict[str, str]
    body: bytes = b""
    #: Present only for streaming requests.
    chunks: Iterator[bytes] | None = field(default=None, repr=False)


class Transport(Protocol):
    """The surface the client depends on."""

    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None = None,
        stream: bool = False,
        timeout: float | None = None,
    ) -> HTTPResponse: ...


class TransportError(RuntimeError):
    """A connection-level failure, before any HTTP status existed."""


class UrllibTransport:
    """The default transport: standard library only, no dependencies."""

    def __init__(self, default_timeout: float = 600.0) -> None:
        self.default_timeout = default_timeout

    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None = None,
        stream: bool = False,
        timeout: float | None = None,
    ) -> HTTPResponse:
        req = urlrequest.Request(url, data=body, method=method.upper())
        for key, value in headers.items():
            req.add_header(key, value)
        try:
            raw = urlrequest.urlopen(req, timeout=timeout or self.default_timeout)
        except HTTPError as exc:  # non-2xx still carries a readable body
            return HTTPResponse(
                status=exc.code,
                headers={k: v for k, v in (exc.headers or {}).items()},
                body=exc.read(),
            )
        except URLError as exc:
            raise TransportError(f"could not reach {url}: {exc.reason}") from exc

        resp_headers = {k: v for k, v in raw.headers.items()}
        if stream:
            return HTTPResponse(
                status=raw.status,
                headers=resp_headers,
                chunks=_iter_chunks(raw),
            )
        with raw:
            return HTTPResponse(status=raw.status, headers=resp_headers, body=raw.read())


def _iter_chunks(raw: Any, size: int = 4096) -> Iterator[bytes]:
    """Yield the response body as it arrives, then close the connection.

    Reading in fixed blocks rather than by line keeps the reader honest: a
    server that buffers to completion is visible as one late burst instead of
    being smoothed over by line buffering.
    """
    try:
        while True:
            chunk = raw.read(size)
            if not chunk:
                return
            yield chunk
    finally:
        raw.close()


def encode_multipart(
    fields: Mapping[str, str], filename: str, content: bytes
) -> tuple[bytes, str]:
    """Build a ``multipart/form-data`` body for ``POST /v1/files``.

    Returns ``(body, content_type)``.
    """
    boundary = f"----uhp{uuid.uuid4().hex}"
    guessed = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {guessed}\r\n\r\n".encode("utf-8")
    )
    parts.append(content)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"
