"""The smallest useful call: run one task on one harness.

    python examples/quickstart.py --mock

The request carries three things that matter: the work (``input``), the model,
and the runtime that should execute it (``metadata.harness_id``). Selecting a
different harness later is a change to that one field.
"""

from __future__ import annotations

from _common import base_parser, client_for, default_harness


def main() -> None:
    parser = base_parser("Run a single task against one configured harness.")
    parser.add_argument("--harness", help="harness id to run on")
    parser.add_argument("--model", help="canonical model id")
    parser.add_argument(
        "--input", default="Reply with exactly: it works.", help="the task text"
    )
    args = parser.parse_args()

    with client_for(args) as client:
        response = client.create_response(
            args.input,
            harness_id=args.harness or default_harness(args),
            model=args.model,
        )

    print(f"response id : {response.id}")
    print(f"session id  : {response.session_id}")
    print(f"harness     : {response.harness_id}")
    print(f"status      : {response.status}")
    print(f"model ran   : {response.model}")

    # Always worth checking: the server is required to declare a substitution,
    # and a benchmark built on the assumption it did not happen is wrong.
    if response.model_was_substituted:
        print(f"NOTE: requested {response.requested_model!r}, server ran {response.model!r}")
    if response.ignored_fields:
        print(f"NOTE: server ignored these request fields: {response.ignored_fields}")

    print("\n--- output ---")
    print(response.output_text)

    if response.artifacts:
        print("\n--- artifacts ---")
        for artifact in response.artifacts:
            print(f"  {artifact.filename}  ({artifact.file_id})")


if __name__ == "__main__":
    main()
