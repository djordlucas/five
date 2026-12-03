# Tools and self-modification

How the model gets tools, and how five can write its own. The sharpest part
of the design: code changes are trialed, approved, isolated, and reversible.

## Tool shape and registry

A tool is a **versioned directory** `<workspace>/.five/tools/<name>/`:

```
tool.py            # entrypoint (default profile: python)
manifest.json      # {name, language, runtime, entrypoint, build, args schema, libs}
requirements.txt   # pinned with hashes (python profile)
```

- **The process contract is language-agnostic**: the executor runs the
  entrypoint with the JSON args (argv or stdin) and reads the result from
  stdout — exit 0 = ok, non-zero = error observation. Python's
  `run(args: dict) -> str` is just the default profile; `language` +
  `runtime` pick the base image (`python:3.14-slim`, `node:24-bookworm-slim`,
  `golang:…-bookworm`, …), pre-pulled because runtime has no network. The
  `build` step (pip/npm/go …) runs **at image build time only**.
- **Build from source**: a tool dir may not contain prebuilt binaries — the
  image build compiles/installs from the declared source, so what is
  reviewed is what runs.
- The registry **hot-loads the directory**: a new or changed tool is built
  into a tagged image `five-tool-<name>:<rev>` and activated at runtime.
  Built-ins register the same way from `src/five/tools/`.
- Tool results pass through the spill cap (context.md) before reaching the
  model.

## Self-modification flow

1. The model calls `define_tool(name, source, test_input)`.
2. The candidate is written to a staging path and **trialed once** with
   `test_input` in a **copy of the workspace**.
3. The trial must succeed — and write something — or the change is refused
   (a change that breaks nothing and writes nothing is worthless).
4. **Human approval** via the API (pending row in SQLite, shown in the UI)
   activates the tool into the live directory.
5. Every activation journals the previous content — any version is
   restorable. A revision is refused while the tool's recent trials all
   succeeded (no rewriting working code for the sake of it).
6. A tool whose calls fail repeatedly is **auto-disabled**, not deleted.

Memories/knowledge are `kv` rows; processes are rows in `processes`
(data, not code — no approval needed, still journaled); the self-model keys
are `kv` rows under `self/`.

## Execution isolation: pluggable Executor

Tool code never runs in five's own process:

| Backend | Where | Isolation |
|---|---|---|
| `PodmanExecutor` | production | one rootless podman container per call from the tool's built image (`five-tool-<name>:<rev>`), workspace mounted (a copy for trials), `--network none`, read-only rootfs, dropped caps, memory/CPU limits, **no env** — tools cannot reach API keys, the host, or the network |
| `LocalExecutor` | dev/test | subprocess with timeout + resource caps; CI needs no podman |

The five container reaches podman through the mounted rootless socket.
Network-needing work is a host-side built-in (`fetch_url`, `search_web`),
never a tool-container capability.

**Libraries**: shared code lives in `.five/libs/<name>/` as a package; a
tool's image build installs the libs it declares (`libs: [name@rev]` in the
manifest). A lib change rebuilds the dependent tool images and goes through
the same trial + approval gate — libs are tools without an entrypoint.

## Caps

Max tool count (20), max source size, per-call timeout, spill cap on output —
self-written tools get exactly the same caps as built-ins.

## Limits

- In-process Python cannot be fully sandboxed; the dev executor is weaker
  isolation by design and must never run in production.
- "No sign-in" remains: anyone who reaches the API can drive five, including
  `define_tool` — the approval gate is what stands between them and new code.
