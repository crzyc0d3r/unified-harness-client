"""Shared wiring for the examples.

Every example accepts ``--mock`` so it runs against the bundled fake server with
no Docker, no provider key, and no network. Without ``--mock`` it reads the two
environment variables a real deployment sets.
"""

from __future__ import annotations

import argparse
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mockserver import FakeUHPServer  # noqa: E402
from uhp import UHPClient  # noqa: E402


def base_parser(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--mock",
        action="store_true",
        help="run against the bundled fake server instead of a real deployment",
    )
    return parser


@contextmanager
def client_for(args: argparse.Namespace) -> Iterator[UHPClient]:
    """Yield a client, starting the fake server first when ``--mock`` is set."""
    if args.mock:
        with FakeUHPServer() as server:
            yield UHPClient(server.base_url, server.api_key)
        return

    base_url = os.environ.get("HARNESSROUTER_BASE_URL")
    api_key = os.environ.get("HARNESSROUTER_API_KEY")
    if not base_url or not api_key:
        raise SystemExit(
            "Set HARNESSROUTER_BASE_URL and HARNESSROUTER_API_KEY, or pass --mock.\n"
            "  export HARNESSROUTER_BASE_URL=http://localhost:3000/api/harness\n"
            "  export HARNESSROUTER_API_KEY=...   # created in the server's API Keys screen"
        )
    yield UHPClient(base_url, api_key)


def default_harness(args: argparse.Namespace, real: str | None = None) -> str:
    """Pick a harness id appropriate to the target server."""
    if args.mock:
        return "hx_alpha"
    return real or os.environ.get("HARNESS_ID", "codex")
