"""An in-process fake UHP server, so the examples run with nothing installed."""

from .fake_uhp import FakeUHPServer, run_forever

__all__ = ["FakeUHPServer", "run_forever"]
