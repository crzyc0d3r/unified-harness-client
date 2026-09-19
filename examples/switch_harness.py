"""The same task, the same client, a different runtime.

    python examples/switch_harness.py --mock

This is the whole argument for a unified interface: the endpoint, the request
shape, and the response handling do not change when the backend does. Only
``metadata.harness_id`` changes.
"""

from __future__ import annotations

import time

from _common import base_parser, client_for

TASK = "List three ways to reduce the memory footprint of a service. Be brief."


def main() -> None:
    parser = base_parser("Run one task on two harnesses through one interface.")
    parser.add_argument(
        "--harnesses",
        nargs="+",
        default=None,
        help="harness ids to run against (default: the two mock harnesses)",
    )
    args = parser.parse_args()
    harnesses = args.harnesses or (["hx_alpha", "hx_beta"] if args.mock else None)
    if not harnesses:
        raise SystemExit("Pass --harnesses with at least one harness id.")

    with client_for(args) as client:
        for harness_id in harnesses:
            started = time.monotonic()
            response = client.create_response(TASK, harness_id=harness_id)
            elapsed = time.monotonic() - started

            print(f"\n=== {harness_id} ===")
            print(f"status   {response.status}")
            print(f"model    {response.model}")
            print(f"elapsed  {elapsed:.2f}s")
            print(f"tokens   {response.total_tokens}")
            print(f"steps    {len(response.tool_calls)} tool calls")
            print(f"text     {response.output_text[:120]}")

    print(
        "\nOne endpoint, one request shape, one response shape. The runtime that "
        "executed the work was a single field."
    )


if __name__ == "__main__":
    main()
