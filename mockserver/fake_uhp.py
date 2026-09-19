"""A deliberately small, fake UHP server.

It is not a harness. It implements just enough of the protocol -- task creation,
streaming, session continuation, artifacts, cancellation, and the error envelope
-- for the examples and tests to exercise real HTTP without Docker, a model
provider key, or a network.

Two harnesses are simulated with different personalities so a comparison run
produces visibly different numbers:

* ``hx_alpha`` -- fewer, larger steps; slower per step.
* ``hx_beta``  -- more, smaller steps; faster per step.

That difference is invented for the demo. It is not a benchmark of anything.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PROTOCOL_VERSION = "2026-09-12"

HARNESS_PROFILES: dict[str, dict[str, Any]] = {
    "hx_alpha": {
        "label": "alpha",
        "default_model": "model-a-pro",
        "steps": ["read the input", "draft index.html", "write README.md", "verify both files"],
        "step_seconds": 0.05,
        "tokens_per_step": 900,
    },
    "hx_beta": {
        "label": "beta",
        "default_model": "model-b-fast",
        "steps": [
            "read the input",
            "outline the mechanism",
            "scaffold index.html",
            "add the simulation",
            "write README.md",
            "verify both files",
        ],
        "step_seconds": 0.02,
        "tokens_per_step": 420,
    },
}

DEFAULT_HARNESS = "hx_alpha"


def _error(status: int, type_: str, code: str, message: str, param: str | None = None):
    return status, {
        "error": {
            "type": type_,
            "code": code,
            "message": message,
            "param": param,
            "detail": None,
        }
    }


class _State:
    """All server state, guarded by one lock. Small enough that this is fine."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.responses: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.cancelled: set[str] = set()


class FakeUHPServer:
    """Runs the fake server on an ephemeral port in a background thread."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0, api_key: str = "test-key") -> None:
        self.state = _State()
        self.api_key = api_key
        handler = _make_handler(self.state, api_key)
        self._httpd = ThreadingHTTPServer((host, port), handler)
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/api/harness"

    def start(self) -> "FakeUHPServer":
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread:
            self._thread.join(timeout=5)

    def __enter__(self) -> "FakeUHPServer":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()


def _make_handler(state: _State, api_key: str):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        # -- plumbing -------------------------------------------------
        def log_message(self, *args: Any) -> None:  # silence stderr noise
            pass

        def _authorised(self) -> bool:
            header = self.headers.get("Authorization", "")
            return header == f"Bearer {api_key}"

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                return {}

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("UHP-Version", PROTOCOL_VERSION)
            self.end_headers()
            self.wfile.write(body)

        def _send_error_envelope(self, packed) -> None:
            status, payload = packed
            self._send_json(status, payload)

        # -- routes ---------------------------------------------------
        def do_POST(self) -> None:  # noqa: N802
            if not self._authorised():
                return self._send_error_envelope(
                    _error(401, "authentication_error", "invalid_credential",
                           "The API key is missing or unknown.")
                )
            path = self.path.split("?")[0]
            if path == "/api/harness/v1/responses":
                return self._create_response()
            if path.endswith("/cancel") and "/v1/responses/" in path:
                rid = path.split("/v1/responses/")[1].rsplit("/cancel", 1)[0]
                return self._cancel_response(rid)
            if path.endswith("/cancel") and "/v1/sessions/" in path:
                sid = path.split("/v1/sessions/")[1].rsplit("/cancel", 1)[0]
                with state.lock:
                    session = state.sessions.get(sid)
                    if session is None:
                        return self._send_error_envelope(
                            _error(404, "invalid_request_error", "session_not_found",
                                   "No such session.")
                        )
                    for rid in session["responses"]:
                        state.cancelled.add(rid)
                return self._send_json(200, {"id": sid, "object": "session", "status": "cancelled"})
            return self._send_error_envelope(
                _error(404, "invalid_request_error", "invalid_input", "Unknown route.")
            )

        def do_GET(self) -> None:  # noqa: N802
            if not self._authorised():
                return self._send_error_envelope(
                    _error(401, "authentication_error", "invalid_credential",
                           "The API key is missing or unknown.")
                )
            path = self.path.split("?")[0]
            if "/v1/responses/" in path:
                rid = path.split("/v1/responses/")[1]
                with state.lock:
                    stored = state.responses.get(rid)
                if stored is None:
                    return self._send_error_envelope(
                        _error(404, "invalid_request_error", "response_not_found",
                               "No such response.")
                    )
                return self._send_json(200, stored)
            if path.endswith("/files") and "/v1/sessions/" in path:
                sid = path.split("/v1/sessions/")[1].rsplit("/files", 1)[0]
                with state.lock:
                    session = state.sessions.get(sid, {"files": []})
                    files = list(session.get("files", []))
                return self._send_json(200, {"files": files})
            if "/v1/containers/" in path and path.endswith("/content"):
                file_id = path.split("/files/")[1].rsplit("/content", 1)[0]
                with state.lock:
                    record = state.files.get(file_id)
                if record is None:
                    return self._send_error_envelope(
                        _error(404, "invalid_request_error", "file_not_found", "No such file.")
                    )
                body = record["content"].encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Disposition", f'attachment; filename="{record["filename"]}"'
                )
                self.end_headers()
                self.wfile.write(body)
                return
            return self._send_error_envelope(
                _error(404, "invalid_request_error", "invalid_input", "Unknown route.")
            )

        # -- task execution -------------------------------------------
        def _create_response(self) -> None:
            body = self._read_json()
            metadata = body.get("metadata") or {}
            requested_model = body.get("model")
            previous = body.get("previous_response_id")

            if previous:
                with state.lock:
                    prior = state.responses.get(previous)
                if prior is None:
                    return self._send_error_envelope(
                        _error(404, "invalid_request_error", "response_not_found",
                               "No such response.", "previous_response_id")
                    )
                harness_id = prior["metadata"]["harness_id"]
                session_id = prior["metadata"]["session_id"]
                if metadata.get("harness_id") and metadata["harness_id"] != harness_id:
                    return self._send_error_envelope(
                        _error(409, "invalid_request_error", "harness_mismatch",
                               "The task named a different harness than its session.",
                               "metadata.harness_id")
                    )
            else:
                harness_id = metadata.get("harness_id") or DEFAULT_HARNESS
                session_id = "hsess_" + uuid.uuid4().hex[:16]

            profile = HARNESS_PROFILES.get(harness_id)
            if profile is None:
                return self._send_error_envelope(
                    _error(404, "invalid_request_error", "harness_not_found",
                           f"No harness with id '{harness_id}'.", "metadata.harness_id")
                )

            # The protocol requires a substitution to be declared, never silent.
            model = requested_model or profile["default_model"]
            substituted = bool(requested_model and requested_model not in (
                profile["default_model"], "auto"))
            if substituted:
                model = profile["default_model"]

            ignored = [f for f in ("tools", "include") if f in body]

            response_id = "resp_" + uuid.uuid4().hex[:16]
            container_id = "cntr_" + uuid.uuid4().hex[:12]

            if body.get("stream"):
                self._stream_task(
                    response_id, session_id, container_id, harness_id, profile,
                    model, requested_model, substituted, ignored, previous,
                )
            else:
                record = self._run_task(
                    response_id, session_id, container_id, harness_id, profile,
                    model, requested_model, substituted, ignored, previous,
                )
                self._send_json(200, record)

        def _build_response_object(self, **kw: Any) -> dict[str, Any]:
            meta: dict[str, Any] = {
                "session_id": kw["session_id"],
                "harness_id": kw["harness_id"],
            }
            if kw["ignored"]:
                meta["ignored_fields"] = kw["ignored"]
            if kw["substituted"]:
                meta["requested_model"] = kw["requested_model"]
                meta["model_fallback"] = True
                meta["model_fallback_reason"] = (
                    f"model {kw['requested_model']!r} is not available for this harness's backend"
                )
            return {
                "id": kw["response_id"],
                "object": "response",
                "status": kw["status"],
                "model": kw["model"],
                "created_at": int(time.time()),
                "metadata": meta,
                "output": kw.get("output", []),
                "error": kw.get("error"),
                "usage": kw.get("usage", {}),
            }

        def _artifacts(self, container_id: str, label: str) -> list[dict[str, Any]]:
            made = []
            for filename, content in (
                ("index.html", f"<!doctype html><title>{label} explainer</title>"),
                ("README.md", f"# Explainer ({label})\n\nGenerated by the fake harness.\n"),
            ):
                file_id = "file_" + uuid.uuid4().hex[:12]
                record = {
                    "id": file_id,
                    "container_id": container_id,
                    "filename": filename,
                    "bytes": len(content),
                    "created_at": int(time.time()),
                    "content": content,
                }
                with state.lock:
                    state.files[file_id] = record
                made.append(record)
            return made

        def _message_item(self, text: str, artifacts: list[dict[str, Any]]) -> dict[str, Any]:
            annotations = [
                {
                    "type": "container_file_citation",
                    "container_id": a["container_id"],
                    "file_id": a["id"],
                    "filename": a["filename"],
                    "download_url": (
                        f"/v1/containers/{a['container_id']}/files/{a['id']}/content"
                    ),
                    "start_index": 0,
                    "end_index": len(text),
                }
                for a in artifacts
            ]
            return {
                "id": "msg_" + uuid.uuid4().hex[:10],
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "output_text", "text": text, "annotations": annotations}
                ],
            }

        def _record_session(self, session_id: str, response_id: str,
                            artifacts: list[dict[str, Any]]) -> None:
            with state.lock:
                session = state.sessions.setdefault(
                    session_id, {"id": session_id, "responses": [], "files": []}
                )
                session["responses"].append(response_id)
                session["files"].extend(
                    {k: v for k, v in a.items() if k != "content"} for a in artifacts
                )

        def _run_task(self, response_id, session_id, container_id, harness_id,
                      profile, model, requested_model, substituted, ignored,
                      previous) -> dict[str, Any]:
            steps = profile["steps"]
            time.sleep(profile["step_seconds"] * len(steps))
            artifacts = self._artifacts(container_id, profile["label"])
            text = (
                f"Completed in {len(steps)} steps: " + "; ".join(steps) + "."
            )
            tool_items = [
                {
                    "id": "fc_" + uuid.uuid4().hex[:10],
                    "type": "function_call",
                    "name": "shell",
                    "call_id": "call_" + uuid.uuid4().hex[:8],
                    "arguments": json.dumps({"step": s}),
                }
                for s in steps
            ]
            record = self._build_response_object(
                response_id=response_id, session_id=session_id, harness_id=harness_id,
                status="completed", model=model, requested_model=requested_model,
                substituted=substituted, ignored=ignored,
                output=tool_items + [self._message_item(text, artifacts)],
                usage={
                    "input_tokens": 250,
                    "output_tokens": profile["tokens_per_step"] * len(steps),
                    "total_tokens": 250 + profile["tokens_per_step"] * len(steps),
                },
            )
            with state.lock:
                state.responses[response_id] = record
            self._record_session(session_id, response_id, artifacts)
            return record

        def _stream_task(self, response_id, session_id, container_id, harness_id,
                         profile, model, requested_model, substituted, ignored,
                         previous) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

            seq = 0

            def emit(payload: dict[str, Any]) -> None:
                nonlocal seq
                payload["sequence_number"] = seq
                seq += 1
                self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode("utf-8"))
                self.wfile.flush()

            shell = self._build_response_object(
                response_id=response_id, session_id=session_id, harness_id=harness_id,
                status="in_progress", model=model, requested_model=requested_model,
                substituted=substituted, ignored=ignored,
            )
            emit({"type": "response.created", "response": shell})
            emit({"type": "response.in_progress", "response": shell})

            item_id = "msg_" + uuid.uuid4().hex[:10]
            emit({
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {"id": item_id, "type": "message", "role": "assistant", "content": []},
            })
            emit({"type": "response.content_part.added", "item_id": item_id,
                  "output_index": 0, "content_index": 0,
                  "part": {"type": "output_text", "text": ""}})

            steps = profile["steps"]
            pieces: list[str] = []
            for step in steps:
                if response_id in state.cancelled:
                    break
                time.sleep(profile["step_seconds"])
                fragment = f"{step}... "
                pieces.append(fragment)
                emit({
                    "type": "response.output_text.delta", "item_id": item_id,
                    "output_index": 0, "content_index": 0, "delta": fragment,
                })

            cancelled = response_id in state.cancelled
            text = "".join(pieces) + ("cancelled." if cancelled else "done.")
            artifacts = [] if cancelled else self._artifacts(container_id, profile["label"])
            message = self._message_item(text, artifacts)
            message["id"] = item_id

            emit({"type": "response.output_text.done", "item_id": item_id,
                  "output_index": 0, "content_index": 0, "text": text})
            emit({"type": "response.output_item.done", "output_index": 0, "item": message})

            final = self._build_response_object(
                response_id=response_id, session_id=session_id, harness_id=harness_id,
                status="cancelled" if cancelled else "completed",
                model=model, requested_model=requested_model,
                substituted=substituted, ignored=ignored, output=[message],
                usage={"total_tokens": profile["tokens_per_step"] * len(steps)},
            )
            with state.lock:
                state.responses[response_id] = final
            self._record_session(session_id, response_id, artifacts)

            # A cancelled task ends with response.failed carrying status
            # "cancelled": the status field, not the event name, is authoritative.
            emit({
                "type": "response.failed" if cancelled else "response.completed",
                "response": final,
            })

        def _cancel_response(self, response_id: str) -> None:
            with state.lock:
                state.cancelled.add(response_id)
                stored = state.responses.get(response_id)
                if stored is not None:
                    stored = dict(stored)
                    if stored.get("status") not in ("completed", "failed"):
                        stored["status"] = "cancelled"
                    state.responses[response_id] = stored
            self._send_json(200, stored or {
                "id": response_id, "object": "response", "status": "cancelled",
                "metadata": {}, "output": [],
            })

    return Handler


def run_forever(port: int = 8787, api_key: str = "test-key") -> None:  # pragma: no cover
    server = FakeUHPServer(port=port, api_key=api_key).start()
    print(f"fake UHP server on {server.base_url}  (api key: {api_key})")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.stop()


if __name__ == "__main__":  # pragma: no cover
    run_forever()
