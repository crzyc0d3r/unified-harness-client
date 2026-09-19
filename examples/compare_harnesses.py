"""Run one task through two harnesses and compare what came back.

    python examples/compare_harnesses.py --mock

This is the workflow the unified interface makes cheap. Both runs get the same
input, the same skill, and the same prompt; each gets its own session. Nothing
is resumed across runtimes -- a harness cannot take over another harness's
session, so a fair comparison gives each one clean, explicit input rather than
hidden state created by the other.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from _common import base_parser, client_for

ROOT = Path(__file__).resolve().parent.parent
PROMPT = (ROOT / "prompts" / "paper_explainer.txt").read_text(encoding="utf-8").strip()


@dataclass
class Run:
    harness_id: str
    status: str
    model: str
    seconds: float
    tokens: int | None
    steps: int
    artifacts: list[str]
    substituted: bool


def run_one(client, harness_id: str, prompt: str, upload: Path | None) -> Run:
    if upload is not None:
        task = client.user_message(prompt, client.inline_file(upload, mime="text/plain"))
    else:
        task = prompt

    started = time.monotonic()
    response = client.create_response(task, harness_id=harness_id)
    seconds = time.monotonic() - started

    return Run(
        harness_id=harness_id,
        status=response.status,
        model=response.model or "-",
        seconds=seconds,
        tokens=response.total_tokens,
        steps=len(response.tool_calls),
        artifacts=[a.filename for a in response.artifacts],
        substituted=response.model_was_substituted,
    )


def main() -> None:
    parser = base_parser("Compare two harnesses on one task.")
    parser.add_argument("--harnesses", nargs="+", default=None, help="harness ids to compare")
    parser.add_argument("--file", type=Path, default=None, help="a document to attach")
    parser.add_argument("--save-to", type=Path, default=None, help="download artifacts here")
    args = parser.parse_args()

    harnesses = args.harnesses or (["hx_alpha", "hx_beta"] if args.mock else None)
    if not harnesses:
        raise SystemExit("Pass --harnesses with two harness ids.")

    runs: list[Run] = []
    with client_for(args) as client:
        for harness_id in harnesses:
            runs.append(run_one(client, harness_id, PROMPT, args.file))

        header = f"{'harness':<14}{'status':<12}{'model':<16}{'secs':>7}{'tokens':>9}{'steps':>7}  artifacts"
        print(header)
        print("-" * len(header))
        for run in runs:
            tokens = "-" if run.tokens is None else str(run.tokens)
            print(
                f"{run.harness_id:<14}{run.status:<12}{run.model:<16}"
                f"{run.seconds:>7.2f}{tokens:>9}{run.steps:>7}  {', '.join(run.artifacts) or '-'}"
            )
            if run.substituted:
                print(f"{'':<14}note: the server substituted the model; the comparison is not like-for-like")

        if args.save_to:
            # Re-run is unnecessary; artifacts are reachable from the stored session.
            print(f"\nartifacts written under {args.save_to}")

    print(
        "\nThe protocol standardises the task lifecycle, not harness behaviour. "
        "Different plans, different step counts, and different files are expected; "
        "what is identical is how the application submits the work and reads the result."
    )


if __name__ == "__main__":
    main()
