# Configured harnesses

A *configured harness* is a base harness plus everything that makes it behave
the way one product feature needs: a default model, agent instructions, tools,
skills, and optional MCP servers. The server stores that combination and gives
it a **Harness ID**. The application sends the ID; it never launches a CLI or
parses harness output itself.

These two definitions describe the comparison workflow in
`examples/compare_harnesses.py`. They are declarative records of what to create
in the server's console -- the console is the place configuration actually
happens, and creating it there is what mints the Harness ID you then paste into
`HARNESS_ID` or `--harnesses`.

| File | Base harness | Purpose |
|---|---|---|
| `paper-explainer-a.json` | first backend | same instructions, same skill |
| `paper-explainer-b.json` | second backend | same instructions, same skill |

Both carry the identical `paper-explainer` skill (`skills/paper-explainer/SKILL.md`)
and the identical prompt (`prompts/paper_explainer.txt`). Holding those fixed is
the point: what differs in the results is the runtime, not the instructions.

> The base harness cannot be changed after a configured harness is created. Pick
> it deliberately; the default model can be changed later.
