# unified-harness-client

A small, dependency-free Python client for the **Unified Harness Protocol (UHP)** — the HTTP
contract between an application and an agent-harness server — plus a fake UHP server so every
example in this repository runs offline, with no Docker, no provider key, and no network.

Upstream: the protocol and its reference server live at
**[HarnessRouter/harnessrouter](https://github.com/HarnessRouter/harnessrouter)** (Apache 2.0).
This repository is an independent client and a teaching harness for the protocol, targeting
protocol version `2026-09-12`.

---

## Why this exists

An *agent harness* is not a model. A model API takes input and returns generated output; the
application still has to run the tools the model asked for, start follow-up calls, and manage
files, permissions, retries, and task state. A harness owns that control loop: it inspects files,
calls tools, edits a project, runs commands, reviews the result, and decides when the work is done.

That is why adding a second harness is nothing like adding a second model. A model is a parameter.
A harness is another *runtime*, and integrating one directly means your backend inherits its task
format, its event stream, its session model, and its filesystem behaviour. Do it twice and you
maintain two of everything: two progress mappings, two cancellation paths, two file conventions,
two error vocabularies.

Teams end up wanting a second runtime anyway, for four fairly ordinary reasons:

| Reason | What it looks like |
|---|---|
| **Capability differences** | Harnesses make different choices about tool execution, context management, permissions, skills, and supported models. One will not be right for every feature. |
| **Provider access** | One customer is set up around one model provider, another around a different one. A quota or an outage can take a backend away with no notice. |
| **Evaluation** | Running the same task through two runtimes makes cost, latency, tool use, and output comparable — but only if both speak one task format. |
| **Avoiding lock-in** | The goal is not switching mid-session. It is keeping the product from depending on one runtime. |

UHP's answer is to standardise the **task lifecycle** — create, stream, continue, upload, download,
cancel, fail — and to leave *how a harness plans* entirely alone. The application integrates once
and chooses the runtime with a single field, `metadata.harness_id`.

### Two layers of routing, often confused

- **Model routing** happens inside the inference layer. It picks an endpoint on price, latency,
  context length, or availability. The agent loop still belongs to the application or the harness.
- **Harness routing** picks the runtime that owns the *whole task*, which can change the tools,
  skills, workspace, permissions, and event stream.

A product usually wants both. In a UHP request, `model` selects the first and
`metadata.harness_id` selects the second.

---

## Architecture

```mermaid
flowchart TB
    subgraph app["Your application"]
        code["Product code"]
        client["UHPClient<br/><i>uhp/client.py</i>"]
        code --> client
    end

    subgraph lib["This library"]
        transport["Transport<br/><i>uhp/transport.py</i>"]
        sse["SSE reader + sequence check<br/><i>uhp/sse.py</i>"]
        errors["Error envelope &rarr; exceptions<br/><i>uhp/errors.py</i>"]
        models["Typed response views<br/><i>uhp/models.py</i>"]
    end

    client --> transport
    client --> sse
    client --> errors
    client --> models

    subgraph server["UHP server"]
        gateway["Gateway<br/>POST /v1/responses"]
        runner["Runner<br/>per-session workspace"]
        gateway --> runner
    end

    transport -->|"HTTPS + Bearer token"| gateway

    subgraph harnesses["Configured harnesses"]
        hA["harness A<br/>base + model + skills"]
        hB["harness B<br/>base + model + skills"]
    end

    runner -->|"metadata.harness_id"| hA
    runner -->|"metadata.harness_id"| hB

    fake["FakeUHPServer<br/><i>mockserver/fake_uhp.py</i>"]
    transport -.->|"tests &amp; --mock"| fake

    style fake stroke-dasharray: 4 4
```

### The shape of one task

```mermaid
sequenceDiagram
    participant App as Application
    participant Srv as UHP server
    participant H as Selected harness

    App->>Srv: POST /v1/responses<br/>input, model, metadata.harness_id, stream
    Srv->>H: start in a session workspace
    Srv-->>App: response.created (sequence 0)
    loop while working
        H-->>Srv: text, tool calls, files
        Srv-->>App: SSE events, sequence n+1
    end
    Srv-->>App: response.completed / incomplete / failed
    App->>Srv: GET /v1/responses/{id}
    Note over App,Srv: the stored response is the source of truth;<br/>the stream is an optimisation
    App->>Srv: POST /v1/responses (previous_response_id)
    Note over Srv,H: same session, same workspace,<br/>same configured harness
```

---

## Code map

| Path | Responsibility |
|---|---|
| `uhp/__init__.py` | Public surface: `UHPClient`, the models, the exception hierarchy, `PROTOCOL_VERSION`. |
| `uhp/client.py` | **The core.** Builds requests, applies the retry policy, and exposes tasks, sessions, and files as methods. Everything else in `uhp/` exists to serve it. |
| `uhp/models.py` | Read-only views over the server's JSON — `Response`, `StreamEvent`, `Artifact`. Keeps the raw payload and exposes only what an application branches on: `output_text`, `artifacts`, `model_was_substituted`, `ignored_fields`, `is_terminal`. |
| `uhp/errors.py` | The error envelope mapped to typed exceptions, and the one question a caller actually has: `UHPError.retryable`. |
| `uhp/sse.py` | Server-Sent Events parsing, plus `SequenceTracker` — the protocol's contiguous `sequence_number` rule enforced as a real check, so a dropped event raises instead of silently vanishing. |
| `uhp/transport.py` | The HTTP boundary: a `Transport` protocol, a stdlib `UrllibTransport`, streaming chunk iteration, and multipart encoding for uploads. Swapping this out is how the tests avoid a network. |
| `mockserver/fake_uhp.py` | A small fake UHP server: task creation, SSE streaming, session continuation, artifacts, cancellation, and the error envelope. Simulates two harnesses with different step counts and speeds so a comparison shows something. |
| `examples/_common.py` | Argument parsing and client construction shared by the examples; implements `--mock`. |
| `examples/quickstart.py` | One task, one harness. The minimal call. |
| `examples/switch_harness.py` | The same task through two runtimes — the payoff, in about forty lines. |
| `examples/stream_task.py` | Live progress over SSE, then a re-read of the stored response. |
| `examples/compare_harnesses.py` | The evaluation workflow: identical prompt and skill, one session each, results in a table. |
| `skills/paper-explainer/SKILL.md` | The reusable skill both configured harnesses load. |
| `prompts/paper_explainer.txt` | The single prompt used for both sides of the comparison. |
| `harnesses/*.json` | Declarative records of the two configured harnesses, with `harnesses/README.md` explaining what a configured harness is. |
| `tests/fakes.py` | `RecordingTransport` — replays scripted responses and records every request. |
| `tests/test_client.py` | Request shaping, continuation rules, retry policy, streaming. |
| `tests/test_sse.py` | Parser edge cases (chunk boundaries, multi-line data, keep-alives) and gap detection. |
| `tests/test_errors.py` | Envelope mapping and the retry verdict, including `quota_exhausted` as the exception to it. |
| `tests/test_models.py` | Output extraction, artifact de-duplication, substitution detection, missing-field tolerance. |
| `tests/test_integration_mock.py` | End-to-end over real HTTP against the fake server. |

---

## Running it

Python 3.10 or newer. No installation step.

```bash
git clone https://github.com/crzyc0d3r/unified-harness-client.git
cd unified-harness-client
```

### Against the bundled fake server

Every example takes `--mock`, which starts the fake server in-process on an ephemeral port:

```bash
python examples/quickstart.py --mock
python examples/switch_harness.py --mock
python examples/stream_task.py --mock
python examples/compare_harnesses.py --mock
```

`switch_harness.py --mock` prints the point of the whole exercise:

```
=== hx_alpha ===          === hx_beta ===
status   completed        status   completed
model    model-a-pro      model    model-b-fast
steps    4 tool calls     steps    6 tool calls
```

Two runtimes, two plans, one request shape.

### Against a real UHP server

Self-host the reference server:

```bash
docker run -d --name harnessrouter \
  -p 127.0.0.1:3000:3000 \
  -v harnessrouter:/data \
  harnessrouter/harnessrouter

docker logs -f harnessrouter     # wait for: [harnessrouter] ready on :3000
```

The `127.0.0.1` binding keeps the console on the local machine; the named volume preserves the
database, installed harness CLIs, and workspaces across restarts. In the console, connect a model
provider, run one task to confirm the harness works, then create an API key.

```bash
export HARNESSROUTER_BASE_URL=http://localhost:3000/api/harness
export HARNESSROUTER_API_KEY=...        # from the server's API Keys screen

python examples/quickstart.py --harness <harness-id> --model <model-id>
python examples/compare_harnesses.py --harnesses <id-a> <id-b> --file paper.pdf
```

### Tests

```bash
pip install -r requirements.txt
python -m pytest tests/ -q
```

The suite is offline: unit tests inject `RecordingTransport`, integration tests talk real HTTP to
the in-process fake server.

---

## Using the client

```python
from uhp import UHPClient

client = UHPClient("http://localhost:3000/api/harness", api_key)

response = client.create_response(
    "Summarise README.md in three bullets.",
    harness_id="chrn_08dae611630d467ab3e67ed792570ae5",
    model="claude-sonnet-4.6",
)
print(response.output_text)
```

Streaming, with the ordering check on by default:

```python
for event in client.stream_response("Refactor the parser.", harness_id=harness):
    if event.type == "response.output_text.delta":
        print(event.delta, end="", flush=True)
    elif event.is_terminal:
        final = event.response
```

Continuing the session — same workspace, same files, same conversation:

```python
follow_up = client.continue_session(response.id, "Now add tests for that function.")
assert follow_up.session_id == response.session_id
```

Collecting what the agent produced:

```python
for artifact in response.artifacts:
    print(artifact.filename, artifact.file_id)

client.save_artifacts(response, "artifacts/")
```

---

## Four details worth knowing

**A continuation cannot change runtime.** `previous_response_id` keeps the session's configured
harness; sending a conflicting `harness_id` is `409 harness_mismatch`. This client refuses that
combination locally, before the request leaves the process. Moving work to a *different* runtime
means starting a new session and handing it the context explicitly —
`UHPClient.handoff_payload()` composes it. Think of it as handing a task to another engineer: the
work continues, but the second runtime is not resuming the first one's session.

**Model substitution is declared, never silent.** If the requested model cannot be served, the
server must either fail with `422 model_unavailable` or substitute its authorised default *and say
so*. `Response.model_was_substituted` is that check. Skip it and every cost, latency, and quality
number downstream is attributed to a model that did not run.

**A gap in the stream is an error, not a shrug.** `sequence_number` starts at 0 and increases by
exactly one, which is the whole reason a client can tell a dropped event from a quiet harness.
`SequenceTracker` enforces it. Even so, treat the stream as an optimisation and the stored
response as the source of truth — a recycled connection should cost latency, not correctness.

**Three separate secrets.** The model-provider API key, the server console password, and the
harness API key this client uses are three different credentials. Only the third belongs in your
backend, none belong in browser code, and provider credentials should stay out of any environment
an agent's tools can read. Artifacts are attacker-influenced content — an agent can be talked into
writing a file — so serve downloaded bytes with `X-Content-Type-Options: nosniff` and never from a
trusted origin.

---

## Scope and honesty about the fake server

`mockserver/` is a **test double**, not a harness. It runs no model and executes no tools; it
returns plausibly shaped protocol traffic on a fixed script. Its two harness "personalities" differ
in step count and sleep duration because a comparison example with identical output teaches
nothing. Those numbers are invented. Do not read them as a benchmark of anything.

What the fake server *is* good for is the thing that usually goes wrong: verifying that your
integration handles ordering, cancellation, substitution, session continuation, and the error
envelope correctly, before a real harness and a real bill are involved.

## Licence

MIT. The upstream protocol and reference implementation are Apache 2.0 —
see [HarnessRouter/harnessrouter](https://github.com/HarnessRouter/harnessrouter).
