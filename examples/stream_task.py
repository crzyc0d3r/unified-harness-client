"""Follow a task while it runs, using Server-Sent Events.

    python examples/stream_task.py --mock

The client verifies ``sequence_number`` as it goes, so a dropped event surfaces
as an exception rather than a silently missing line of output. After the stream
ends the example re-reads the stored response, which is the authoritative
result: a dropped connection should cost latency, not correctness.
"""

from __future__ import annotations

import sys

from _common import base_parser, client_for, default_harness


def main() -> None:
    parser = base_parser("Stream a task's progress, then confirm against the stored response.")
    parser.add_argument("--harness", help="harness id to run on")
    parser.add_argument(
        "--input",
        default="Write a two-sentence summary of what a harness does.",
        help="the task text",
    )
    args = parser.parse_args()

    with client_for(args) as client:
        response_id = None
        final = None

        print("--- live ---")
        for event in client.stream_response(
            args.input, harness_id=args.harness or default_harness(args)
        ):
            if event.type == "response.created":
                created = event.response
                response_id = created.id if created else None
                print(f"[accepted {response_id}]")
            elif event.type == "response.output_text.delta":
                sys.stdout.write(event.delta)
                sys.stdout.flush()
            elif event.type == "response.output_item.added":
                item_type = (event.raw.get("item") or {}).get("type")
                if item_type == "function_call":
                    print(f"\n[tool call started]")
            elif event.is_terminal:
                final = event.response
                print(f"\n[terminal event: {event.type}]")

        print("\n--- stored response (source of truth) ---")
        if response_id:
            stored = client.get_response(response_id)
            print(f"status    {stored.status}")
            print(f"artifacts {[a.filename for a in stored.artifacts]}")
        elif final:
            print(f"status    {final.status}")


if __name__ == "__main__":
    main()
