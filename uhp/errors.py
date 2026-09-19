"""The UHP error envelope, mapped onto typed Python exceptions.

Every non-2xx response carries the same body::

    {"error": {"type": ..., "code": ..., "message": ..., "param": ..., "detail": ...}}

The value of a closed error vocabulary is that a client can decide what to do
without parsing prose. That decision is expressed here as :attr:`UHPError.retryable`.
"""

from __future__ import annotations

import json
from typing import Any, Mapping


class UHPError(Exception):
    """Base class for every error the protocol defines.

    Attributes mirror the envelope one-for-one so nothing is lost in translation.
    """

    #: Error ``type`` values whose failures are worth retrying as-is.
    RETRYABLE_TYPES = frozenset({"server_error", "rate_limit_error"})

    #: Codes that override the type-level verdict. ``quota_exhausted`` is a
    #: ``rate_limit_error`` but retrying cannot help until the quota resets.
    NON_RETRYABLE_CODES = frozenset({"quota_exhausted"})

    def __init__(
        self,
        message: str,
        *,
        type: str = "server_error",
        code: str = "",
        param: str | None = None,
        detail: Any = None,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.type = type
        self.code = code
        self.param = param
        self.detail = detail
        self.status = status
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        """Whether retrying the identical request could plausibly succeed."""
        if self.code in self.NON_RETRYABLE_CODES:
            return False
        if self.code == "session_busy":
            # Retryable, but only once the in-flight task is terminal.
            return True
        return self.type in self.RETRYABLE_TYPES

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        where = f" (param={self.param})" if self.param else ""
        code = f" [{self.code}]" if self.code else ""
        return f"{self.message}{code}{where}"


class InvalidRequestError(UHPError):
    """400, 404, 409, 413, 422 -- the request was wrong. Fix it, do not retry."""


class AuthenticationError(UHPError):
    """401 -- the credential is missing, malformed, or unknown."""


class NotAllowedError(UHPError):
    """403 -- authenticated, but not permitted to do this."""


class RateLimitError(UHPError):
    """429 -- too many requests, or an exhausted quota."""


class ServerError(UHPError):
    """500, 502, 503, 504 -- the server failed. A retry may succeed."""


_BY_TYPE: dict[str, type[UHPError]] = {
    "invalid_request_error": InvalidRequestError,
    "authentication_error": AuthenticationError,
    "permission_error": NotAllowedError,
    "rate_limit_error": RateLimitError,
    "server_error": ServerError,
}

# Used when a server returns a bare status with no parsable envelope.
_BY_STATUS: dict[int, str] = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "invalid_request_error",
    409: "invalid_request_error",
    413: "invalid_request_error",
    422: "invalid_request_error",
    429: "rate_limit_error",
}


def _retry_after(headers: Mapping[str, str] | None) -> float | None:
    if not headers:
        return None
    for key, value in headers.items():
        if key.lower() == "retry-after":
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    return None


def error_from_response(
    status: int, body: bytes, headers: Mapping[str, str] | None = None
) -> UHPError:
    """Build the right exception from a non-2xx HTTP response.

    A server that fails *before* it can produce an envelope (a proxy 502, say)
    still has to turn into something a caller can branch on, so a missing or
    unparsable body degrades to a status-derived error rather than a crash.
    """
    envelope: dict[str, Any] = {}
    try:
        parsed = json.loads(body.decode("utf-8"))
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            envelope = parsed["error"]
    except (ValueError, UnicodeDecodeError):
        envelope = {}

    err_type = envelope.get("type") or _BY_STATUS.get(status, "server_error")
    message = envelope.get("message") or f"HTTP {status} from the harness server."
    cls = _BY_TYPE.get(err_type, ServerError)
    return cls(
        message,
        type=err_type,
        code=envelope.get("code", ""),
        param=envelope.get("param"),
        detail=envelope.get("detail"),
        status=status,
        retry_after=_retry_after(headers),
    )
