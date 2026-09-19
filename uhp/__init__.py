"""A small, dependency-free client for the Unified Harness Protocol (UHP).

UHP is an HTTP contract between an application and an agent-harness server.
It standardises the *task lifecycle* -- create a task, follow its progress,
continue its session, fetch its files, cancel it, and read structured errors --
without standardising how a harness plans its work.

The practical consequence: an application integrates once, then selects which
runtime executes a task with a single field, ``metadata.harness_id``.
"""

from .client import UHPClient
from .errors import (
    AuthenticationError,
    InvalidRequestError,
    NotAllowedError,
    RateLimitError,
    ServerError,
    UHPError,
)
from .models import Artifact, Response, StreamEvent

__all__ = [
    "UHPClient",
    "Response",
    "StreamEvent",
    "Artifact",
    "UHPError",
    "InvalidRequestError",
    "AuthenticationError",
    "NotAllowedError",
    "RateLimitError",
    "ServerError",
]

PROTOCOL_VERSION = "2026-09-12"
__version__ = "0.1.0"
