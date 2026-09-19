"""Typed views over the JSON a UHP server returns.

These are deliberately thin. The protocol says a client MUST ignore fields it
does not understand, so every model keeps the raw payload and exposes the
handful of things an application actually branches on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator

#: Statuses that mean the task will not change again.
TERMINAL_STATUSES = frozenset({"completed", "incomplete", "failed", "cancelled"})


@dataclass(frozen=True)
class Artifact:
    """A file the harness produced, cited on the assistant message."""

    file_id: str
    filename: str
    container_id: str
    download_url: str | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_annotation(cls, ann: dict[str, Any]) -> "Artifact":
        return cls(
            file_id=ann.get("file_id", ""),
            filename=ann.get("filename", ""),
            container_id=ann.get("container_id", ""),
            download_url=ann.get("download_url"),
            raw=ann,
        )


@dataclass(frozen=True)
class Response:
    """One task: what was asked, what ran, and what came back."""

    raw: dict[str, Any] = field(repr=False)

    # -- identity -------------------------------------------------------
    @property
    def id(self) -> str:
        return self.raw.get("id", "")

    @property
    def status(self) -> str:
        return self.raw.get("status", "")

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    @property
    def metadata(self) -> dict[str, Any]:
        meta = self.raw.get("metadata")
        return meta if isinstance(meta, dict) else {}

    @property
    def session_id(self) -> str | None:
        return self.metadata.get("session_id")

    @property
    def harness_id(self) -> str | None:
        return self.metadata.get("harness_id")

    # -- what actually ran ----------------------------------------------
    @property
    def model(self) -> str | None:
        """The model that ran -- not necessarily the one that was requested."""
        return self.raw.get("model")

    @property
    def requested_model(self) -> str | None:
        return self.metadata.get("requested_model")

    @property
    def model_was_substituted(self) -> bool:
        """True when the server ran a different model than the request named.

        Worth checking on every benchmark run: a silent substitution makes cost
        and quality attribution wrong, which is exactly why the protocol
        requires the server to declare it.
        """
        if self.metadata.get("model_fallback"):
            return True
        requested = self.requested_model
        return bool(requested and self.model and requested != self.model)

    @property
    def ignored_fields(self) -> list[str]:
        """Request fields the server accepted but did not act on."""
        value = self.metadata.get("ignored_fields") or []
        return list(value) if isinstance(value, (list, tuple)) else []

    # -- output ----------------------------------------------------------
    @property
    def output(self) -> list[dict[str, Any]]:
        out = self.raw.get("output")
        return out if isinstance(out, list) else []

    @property
    def output_text(self) -> str:
        """Every ``output_text`` part of every assistant message, concatenated."""
        chunks: list[str] = []
        for item in self.output:
            if item.get("type") != "message":
                continue
            for part in item.get("content") or []:
                if isinstance(part, dict) and part.get("type") == "output_text":
                    chunks.append(part.get("text", ""))
        return "".join(chunks)

    @property
    def artifacts(self) -> list[Artifact]:
        """Files the harness produced, read from message annotations."""
        found: list[Artifact] = []
        seen: set[str] = set()
        for item in self.output:
            for part in item.get("content") or []:
                if not isinstance(part, dict):
                    continue
                for ann in part.get("annotations") or []:
                    if not isinstance(ann, dict):
                        continue
                    if ann.get("type") != "container_file_citation":
                        continue
                    art = Artifact.from_annotation(ann)
                    if art.file_id and art.file_id not in seen:
                        seen.add(art.file_id)
                        found.append(art)
        return found

    @property
    def tool_calls(self) -> list[dict[str, Any]]:
        """Tool invocations the harness reported, as observability."""
        return [i for i in self.output if i.get("type") == "function_call"]

    # -- failure ---------------------------------------------------------
    @property
    def error(self) -> dict[str, Any] | None:
        err = self.raw.get("error")
        return err if isinstance(err, dict) else None

    @property
    def error_code(self) -> str | None:
        err = self.error
        return err.get("code") if err else None

    # -- accounting ------------------------------------------------------
    @property
    def usage(self) -> dict[str, Any]:
        usage = self.raw.get("usage")
        return usage if isinstance(usage, dict) else {}

    @property
    def total_tokens(self) -> int | None:
        value = self.usage.get("total_tokens")
        return int(value) if isinstance(value, (int, float)) else None


@dataclass(frozen=True)
class StreamEvent:
    """One Server-Sent Event from a live task."""

    raw: dict[str, Any] = field(repr=False)

    @property
    def type(self) -> str:
        return self.raw.get("type", "")

    @property
    def sequence_number(self) -> int:
        value = self.raw.get("sequence_number")
        return int(value) if isinstance(value, (int, float)) else -1

    @property
    def is_terminal(self) -> bool:
        return self.type in {
            "response.completed",
            "response.incomplete",
            "response.failed",
        }

    @property
    def delta(self) -> str:
        """Text fragment, for the delta event types that carry one."""
        value = self.raw.get("delta")
        return value if isinstance(value, str) else ""

    @property
    def response(self) -> Response | None:
        """The response object a lifecycle event carries."""
        body = self.raw.get("response")
        return Response(body) if isinstance(body, dict) else None


def collect_text(events: Iterator[StreamEvent]) -> str:
    """Concatenate ``response.output_text.delta`` fragments in arrival order."""
    return "".join(e.delta for e in events if e.type == "response.output_text.delta")
