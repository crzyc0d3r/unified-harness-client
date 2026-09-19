"""The client: one integration, any configured harness.

Everything an application needs from a harness backend goes through this class.
Selecting which runtime executes a task is a single argument, ``harness_id``,
which the protocol carries in ``metadata.harness_id`` rather than as a
top-level field so the surface stays compatible with existing Responses SDKs.
"""

from __future__ import annotations

import base64
import json
import random
import time
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .errors import UHPError, error_from_response
from .models import Response, StreamEvent
from .sse import SequenceTracker, iter_sse_payloads
from .transport import HTTPResponse, Transport, TransportError, UrllibTransport, encode_multipart

DEFAULT_PROTOCOL_VERSION = "2026-09-12"


class UHPClient:
    """A UHP client.

    Args:
        base_url: Root of the harness API, e.g. ``http://localhost:3000/api/harness``.
        api_key: Bearer token issued by the harness server. Server-side only --
            this credential must never reach browser code.
        transport: Injection point for tests and for an application's own HTTP stack.
        max_retries: Attempts for failures the protocol marks retryable.
        protocol_version: Sent as ``UHP-Version``.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        transport: Transport | None = None,
        max_retries: int = 3,
        backoff_base: float = 0.5,
        backoff_cap: float = 8.0,
        timeout: float = 600.0,
        protocol_version: str = DEFAULT_PROTOCOL_VERSION,
        sleep=time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.transport: Transport = transport or UrllibTransport(default_timeout=timeout)
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self.timeout = timeout
        self.protocol_version = protocol_version
        self._sleep = sleep

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------
    def create_response(
        self,
        input: str | Sequence[Mapping[str, Any]],
        *,
        harness_id: str | None = None,
        model: str | None = None,
        previous_response_id: str | None = None,
        instructions: str | None = None,
        max_step: int | None = None,
        max_output_tokens: int | None = None,
        timeout_seconds: int | None = None,
        background: bool | None = None,
        store: bool | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> Response:
        """Run one task and wait for its final object (``stream: false``)."""
        body = self._build_request_body(
            input=input,
            harness_id=harness_id,
            model=model,
            previous_response_id=previous_response_id,
            instructions=instructions,
            max_step=max_step,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout_seconds,
            background=background,
            store=store,
            metadata=metadata,
            stream=False,
        )
        http = self._send("POST", "/v1/responses", json_body=body)
        return Response(_json(http))

    def stream_response(
        self,
        input: str | Sequence[Mapping[str, Any]],
        *,
        harness_id: str | None = None,
        model: str | None = None,
        previous_response_id: str | None = None,
        instructions: str | None = None,
        max_step: int | None = None,
        max_output_tokens: int | None = None,
        timeout_seconds: int | None = None,
        metadata: Mapping[str, Any] | None = None,
        strict_ordering: bool = True,
    ) -> Iterator[StreamEvent]:
        """Run one task and yield its Server-Sent Events as they arrive.

        With ``strict_ordering`` the client raises :class:`~uhp.sse.SequenceGap`
        on a skipped ``sequence_number``. Treat the stream as an optimisation
        and the stored response as the source of truth: on any interruption,
        re-read the task with :meth:`get_response` instead of assuming the
        partial text was the whole answer.
        """
        body = self._build_request_body(
            input=input,
            harness_id=harness_id,
            model=model,
            previous_response_id=previous_response_id,
            instructions=instructions,
            max_step=max_step,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout_seconds,
            background=None,
            store=None,
            metadata=metadata,
            stream=True,
        )
        http = self._send(
            "POST",
            "/v1/responses",
            json_body=body,
            stream=True,
            accept="text/event-stream",
        )
        chunks: Iterable[bytes] = http.chunks or iter((http.body,))
        tracker = SequenceTracker()
        for payload in iter_sse_payloads(chunks):
            event = StreamEvent(payload)
            if strict_ordering:
                tracker.check(event.sequence_number)
            yield event

    def get_response(self, response_id: str) -> Response:
        """Re-read a task. The stored response is the authoritative result."""
        return Response(_json(self._send("GET", f"/v1/responses/{response_id}")))

    def cancel_response(self, response_id: str) -> Response:
        """Stop one task. Cancelling an already-terminal task is a no-op."""
        return Response(_json(self._send("POST", f"/v1/responses/{response_id}/cancel")))

    def continue_session(
        self, previous_response_id: str, input: str, **kwargs: Any
    ) -> Response:
        """Run a follow-up task in the session that produced ``previous_response_id``.

        The server keeps the working directory, the files, and the conversation.
        Note the deliberate limit: continuation stays on the *same* configured
        harness. Moving work to a different runtime means starting a new session
        and passing it the context explicitly -- see ``handoff_payload``.
        """
        kwargs.pop("previous_response_id", None)
        kwargs.pop("harness_id", None)
        return self.create_response(input, previous_response_id=previous_response_id, **kwargs)

    def wait_for(
        self, response_id: str, *, poll_interval: float = 2.0, timeout: float = 900.0
    ) -> Response:
        """Poll a backgrounded task until it reaches a terminal status."""
        deadline = time.monotonic() + timeout
        while True:
            response = self.get_response(response_id)
            if response.is_terminal:
                return response
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"response {response_id} still {response.status!r} after {timeout:.0f}s"
                )
            self._sleep(poll_interval)

    # ------------------------------------------------------------------
    # Sessions
    # ------------------------------------------------------------------
    def list_sessions(self, *, limit: int = 20, cursor: str | None = None,
                      harness: str | None = None) -> dict[str, Any]:
        query = {"limit": str(limit)}
        if cursor:
            query["cursor"] = cursor
        if harness:
            query["harness"] = harness
        return _json(self._send("GET", "/v1/sessions", query=query))

    def get_session(self, session_id: str) -> dict[str, Any]:
        return _json(self._send("GET", f"/v1/sessions/{session_id}"))

    def session_turns(self, session_id: str) -> list[dict[str, Any]]:
        payload = _json(self._send("GET", f"/v1/sessions/{session_id}/turns"))
        turns = payload.get("turns", payload)
        return turns if isinstance(turns, list) else []

    def cancel_session(self, session_id: str) -> dict[str, Any]:
        """Stop whatever is running in a session, without deleting it."""
        return _json(self._send("POST", f"/v1/sessions/{session_id}/cancel"))

    # ------------------------------------------------------------------
    # Files
    # ------------------------------------------------------------------
    def upload_file(self, path: str | Path, *, purpose: str = "input") -> dict[str, Any]:
        """Upload a file once and reference it by id on later tasks."""
        path = Path(path)
        body, content_type = encode_multipart(
            {"purpose": purpose}, path.name, path.read_bytes()
        )
        http = self._send(
            "POST", "/v1/files", raw_body=body, content_type=content_type
        )
        return _json(http)

    def list_session_files(self, session_id: str) -> list[dict[str, Any]]:
        """Every artifact of the session, including files from earlier tasks."""
        payload = _json(self._send("GET", f"/v1/sessions/{session_id}/files"))
        files = payload.get("files", [])
        return files if isinstance(files, list) else []

    def download_file(self, container_id: str, file_id: str) -> bytes:
        """Fetch an artifact's raw bytes.

        Artifacts are attacker-influenced content: an agent can be talked into
        writing a file. Never serve these bytes back from your own origin
        without ``Content-Type`` and ``X-Content-Type-Options: nosniff``.
        """
        http = self._send(
            "GET",
            f"/v1/containers/{container_id}/files/{file_id}/content",
            accept="*/*",
        )
        return http.body

    def save_artifacts(self, response: Response, directory: str | Path) -> list[Path]:
        """Download every artifact cited on a response into ``directory``."""
        out_dir = Path(directory)
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        for artifact in response.artifacts:
            data = self.download_file(artifact.container_id, artifact.file_id)
            # Guard against an agent-chosen filename escaping the directory.
            safe = Path(artifact.filename or artifact.file_id).name
            target = out_dir / safe
            target.write_bytes(data)
            written.append(target)
        return written

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def inline_file(path: str | Path, mime: str = "application/pdf") -> dict[str, Any]:
        """Build an ``input_file`` part with the bytes inlined as a data URL.

        Cheap for a small file; use :meth:`upload_file` for anything large,
        because base64 inflates every retry of the request.
        """
        path = Path(path)
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        return {
            "type": "input_file",
            "filename": path.name,
            "file_data": f"data:{mime};base64,{encoded}",
        }

    @staticmethod
    def user_message(text: str, *parts: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Build the item list for one user message with optional file parts."""
        content: list[dict[str, Any]] = [{"type": "input_text", "text": text}]
        content.extend(dict(p) for p in parts)
        return [{"role": "user", "content": content}]

    @staticmethod
    def handoff_payload(source: Response, next_instructions: str) -> str:
        """Compose the context to hand a task to a *different* harness.

        A session cannot be resumed by another runtime. Moving work means
        starting a new session and giving it what it needs explicitly: a summary
        of what happened, the next instructions, and the files. Think of it as
        handing the task to another engineer -- the work continues, but the
        second runtime is not resuming the first one's session.
        """
        files = ", ".join(a.filename for a in source.artifacts) or "none"
        return (
            "Context from previous work:\n"
            f"{source.output_text.strip()}\n\n"
            f"Files already produced: {files}\n\n"
            f"Your task now:\n{next_instructions.strip()}\n"
        )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _build_request_body(
        self,
        *,
        input: str | Sequence[Mapping[str, Any]],
        harness_id: str | None,
        model: str | None,
        previous_response_id: str | None,
        instructions: str | None,
        max_step: int | None,
        max_output_tokens: int | None,
        timeout_seconds: int | None,
        background: bool | None,
        store: bool | None,
        metadata: Mapping[str, Any] | None,
        stream: bool,
    ) -> dict[str, Any]:
        if previous_response_id and harness_id:
            raise ValueError(
                "a continuation stays on its session's harness; passing harness_id "
                "with previous_response_id is rejected by the server as harness_mismatch"
            )
        body: dict[str, Any] = {"input": input, "stream": stream}
        merged: dict[str, Any] = dict(metadata or {})
        if harness_id:
            merged["harness_id"] = harness_id
        if merged:
            body["metadata"] = merged
        for key, value in (
            ("model", model),
            ("previous_response_id", previous_response_id),
            ("instructions", instructions),
            ("max_step", max_step),
            ("max_output_tokens", max_output_tokens),
            ("timeout_seconds", timeout_seconds),
            ("background", background),
            ("store", store),
        ):
            if value is not None:
                body[key] = value
        return body

    def _headers(self, *, content_type: str | None, accept: str) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": accept,
            "UHP-Version": self.protocol_version,
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _send(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
        query: Mapping[str, str] | None = None,
        stream: bool = False,
        accept: str = "application/json",
    ) -> HTTPResponse:
        url = f"{self.base_url}{path}"
        if query:
            from urllib.parse import urlencode

            url = f"{url}?{urlencode(query)}"

        if json_body is not None:
            raw_body = json.dumps(json_body).encode("utf-8")
            content_type = "application/json"

        headers = self._headers(content_type=content_type, accept=accept)

        attempt = 0
        while True:
            try:
                http = self.transport.request(
                    method, url, headers, raw_body, stream=stream, timeout=self.timeout
                )
            except TransportError as exc:
                if attempt >= self.max_retries:
                    raise
                self._sleep(self._backoff(attempt, None))
                attempt += 1
                continue

            if 200 <= http.status < 300:
                return http

            error = error_from_response(http.status, http.body, http.headers)
            if not error.retryable or attempt >= self.max_retries:
                raise error
            self._sleep(self._backoff(attempt, error.retry_after))
            attempt += 1

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        """Exponential backoff with jitter; an explicit ``Retry-After`` wins."""
        if retry_after is not None:
            return retry_after
        window = min(self.backoff_cap, self.backoff_base * (2 ** attempt))
        return random.uniform(0, window)


def _json(http: HTTPResponse) -> dict[str, Any]:
    if not http.body:
        return {}
    try:
        parsed = json.loads(http.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise UHPError(
            "the server returned a 2xx with a body that is not JSON",
            type="server_error",
            status=http.status,
        ) from exc
    return parsed if isinstance(parsed, dict) else {"data": parsed}
