# Technology Stack: v1.1 Agent Design Experimentation

**Project:** Ixora v1.1 — Agent Design Experimentation Milestone
**Researched:** 2026-04-13
**Confidence:** HIGH (Agno source verified locally at `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/agno-dev/agno/libs/agno`)

## Scope

This milestone does **NOT** re-research the validated Ixora stack (Agno/FastAPI/PostgreSQL/Docker/etc — see `.planning/PROJECT.md`). It answers one question: **what's the minimum additional tooling needed to experiment on IBM i CLI-based agent design fast?**

The central surprise discovered during research: **Agno already ships everything required for the experimentation harness, skills, and observability layers.** The v1.1 stack is overwhelmingly "turn on what's already installed." Only one new lightweight helper dependency is recommended, and one optional observability backend.

## Recommended Stack (P0 — Essential for v1.1 Unblockers)

### Already Installed — Turn On / Use As-Is

| Technology | Version | Purpose | Why |
|------------|---------|---------|-----|
| `agno` | `>=2.5.14` (installed: 2.5.14, latest PyPI: 2.5.16 — 2026-04-10) | Core framework — already the project foundation | v1.1 uses four previously-unused Agno modules: `agno.skills`, `agno.eval`, `agno.tracing`, `agno.metrics`. No framework upgrade required; all modules ship in 2.5.13+. |
| `agno.skills` / `LocalSkills` | bundled with agno | Skill loading + progressive disclosure (SKILL.md + scripts/ + references/) | Already imported in `agents/system_health.py`. Implements the Anthropic Agent Skills spec: YAML frontmatter, on-demand loading via `get_skill_instructions()` tool (NOT preloaded into system prompt). Supports `Skills.reload()` for hot-reload during experimentation. Matches the "skills = procedural SQL knowledge" layer from issue #87. |
| `agno.eval.AccuracyEval` | bundled | LLM-as-judge accuracy scoring (multi-iteration, std dev, DB-backed) | Built-in answer quality comparison. Runs agent N iterations against expected output, uses evaluator agent (`o4-mini` default) to score 1-10 with reasoning, computes mean/min/max/stddev, logs to Agno DB. **This is the A/B harness for "answer quality" — no LangSmith/Braintrust needed.** See `agno/eval/accuracy.py:141-870`. |
| `agno.eval.ReliabilityEval` | bundled (introduced v2.5.13, Apr 2026) | Tool call trajectory validation (expected tools + argument assertions) | This is the **critical primitive for issue #87's core claim**. Compares `expected_tool_calls` vs actual, supports subset matching (`allow_additional_tool_calls`), validates argument shapes per tool, reports `failed/passed/additional/missing` tool calls. Lets you assert "System Health variant A should call `run_sql` with a specific query pattern, not `system_status` MCP tool." See `agno/eval/reliability.py:54-200`. |
| `agno.eval.PerformanceEval` | bundled | Runtime + memory + p95 + median metrics with `tracemalloc` | Per-variant latency and memory benchmarks. Reports avg/min/max/std dev/median/p95 for both run_time (seconds) and memory (MiB). See `agno/eval/performance.py`. |
| `agno.tracing.setup_tracing(db)` | bundled | One-line OpenTelemetry setup with DB-backed span export | Single call wires up Agno's `DatabaseSpanExporter` against the existing PostgresDb. Captures agent runs, model calls, tool executions, team coordination, workflow steps — all as structured OTel spans. **Already has the pyproject deps for this (`opentelemetry-api`, `opentelemetry-sdk`, `openinference-instrumentation-agno`).** Just not called yet in `app/factory.py`. See `agno/tracing/setup.py:23-80`. |
| `agno.metrics.RunMetrics` | bundled | Per-run token + duration + TTFT + cost breakdown | Every `run_response.metrics` already contains `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`, `cost`, `duration`, `time_to_first_token`, per-model breakdown. **Token comparison "for free" on every agent run.** See `agno/metrics.py:279-319`. |
| `opentelemetry-api` / `opentelemetry-sdk` | 1.40.0 (installed) | OTel tracing backbone | Already in `pyproject.toml`. Backing for `agno.tracing`. |
| `openinference-instrumentation-agno` | 0.1.28 (installed) | Auto-instruments Agno Agent/Team/Tool spans with OpenInference semantic conventions | Already in `pyproject.toml`. Makes Agno traces readable by Langfuse/Phoenix/any OTel backend without custom mapping. |
| `rich` | 13.9.4 (installed) | Terminal tables for eval result output | Already a transitive dep via `agno`, `typer`. `AccuracyEval.print_summary()` uses it. Zero setup. |
| `pytest` | 9.0.3 (installed) | Test runner for experiment suites | Already installed as dev dep. Use `pytest.mark.parametrize("variant", [...])` as the A/B test harness — one `AccuracyEval` call per variant, pytest captures the matrix. |
| `pytest-asyncio` | 1.3.0 (installed) | Async eval runs | Already installed. Agno's `AccuracyEval.arun()` / `ReliabilityEval` async support requires it. |

**Confidence: HIGH** — Every row verified against installed versions (`uv pip show`) and Agno source code at `agno-dev/agno/libs/agno/agno/`.

### New — Recommended Addition (Single P0 Dep)

| Library | Version | Purpose | Why |
|---------|---------|---------|-----|
| `tenacity` | 9.1.2 (already installed transitively) | Retry policy for flaky IBM i CLI subprocess calls | IBM i connections are network-bound; subprocess CLI calls will occasionally time out or hit transient QZDASOINIT errors during long experiment runs. `tenacity` gives decorator-based retry (`@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))`) with typed exception filtering. **Already installed** as a transitive dependency — just import it. No new package required. |

**Confidence: HIGH** — `uv pip show tenacity` confirms 9.1.2 present.

## Recommended Stack (P1 — Fast-Follow, Not Blocking)

### Observability Backend (Optional)

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `langfuse` | `>=3.0` (SDK v3 GA June 2025, OTEL-native) | Self-hostable trace UI with prompt+eval+scoring views | **Only if** the Agno DB-backed traces (already captured via `setup_tracing()`) prove hard to query by hand. Langfuse v3 is an OTEL layer — it coexists with Agno's `DatabaseSpanExporter` because both export from the same `TracerProvider`. Integration is documented by Agno: [docs.agno.com/integrations/observability/langfuse](https://docs.agno.com/integrations/observability/langfuse). Install via `pip install langfuse opentelemetry-exporter-otlp`. Defer until the milestone's second iteration unless experiment comparison becomes painful. |

**Confidence: MEDIUM** — Langfuse v3 verified via Langfuse changelog (May/June 2025). Agno docs show the integration but do not explicitly confirm dual-exporter compatibility; test before committing.

### CLI UX Polish (Optional)

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `typer` | 0.16.1 (installed) | CLI entrypoint for experiment harness | Already a transitive dep via `agno`. Use for `uv run python -m experiments.harness --variant ibmi-shell-v1 --question "..."`. Zero new dep. |
| `click` | bundled with typer | Typer foundation | Same — free. |

## What NOT to Add (Over-Engineering Risk)

This is an R&D milestone. The goal is **rapid iteration on agent design**, not a production eval platform. Every new dependency is a maintenance tax paid forever on a Python 3.12+ / uv / Docker / multi-arch pipeline.

| Avoid | Why | Use Instead |
|-------|-----|-------------|
| `braintrust` (proprietary SaaS) | Paid service, cloud-hosted, yet another account. Agno's `AccuracyEval`+`ReliabilityEval` cover the same ground for our scope (N variants × M questions, LLM-as-judge, tool-call assertion). Good tool, wrong time. | `agno.eval.AccuracyEval` + pytest parametrize |
| `langsmith` (LangChain-coupled) | Designed for LangChain's trace format. We are on Agno — adding LangSmith would require LangChain-compat shims or dual instrumentation, and most of its value (playgrounds, prompt revisions) doesn't compose with Agno's own AgentOS UI. | `agno.tracing` → optional Langfuse for visual exploration |
| `phoenix` / `arize-phoenix` | Heavy UI, another docker container, another port. We have PostgreSQL+pgvector already. Don't spin up a second observability store for one milestone. | Query Agno's trace tables in psql, or use Langfuse later |
| `inspect-ai` (UK AISI) | Excellent framework but **a whole different orchestration model** — it owns task/solver/scorer abstractions that would compete with `Agent.run()`. Fine for standalone benchmarks, wrong for integrating into an existing Agno agent pipeline. | Stay in Agno; borrow Inspect's eval design patterns conceptually if needed |
| `deepeval`, `ragas`, `trulens` | RAG-focused metrics (faithfulness, answer relevancy, context precision). Overkill for tool-call + SQL-quality comparison. Would pull in `deepeval`'s LLM-judge tax twice. | `AccuracyEval` additional_guidelines for SQL-specific scoring rubrics |
| `weights-and-biases` (wandb) | Aimed at ML model training runs. Not a good fit for agent experiment logs where runs are counted in tens, not tens of thousands. | PostgreSQL + `AccuracyEval.file_path_to_save_results` (writes JSON to disk for git-tracking) |
| Custom spans / manual OTel setup | Agno already wires OTel + OpenInference. Rolling our own duplicates working code. | `agno.tracing.setup_tracing(db)` — one line in `app/factory.py` |
| `pexpect`, `sarge`, `plumbum`, `sh` | Older subprocess wrappers. stdlib `subprocess.run` is already used successfully in `agents/tools/ibmi_cli.py`. For streaming output in new primitives (`run_cl`, `run_pase`), use `asyncio.create_subprocess_exec` with `asyncio.gather` on stdout/stderr reads (Python 3.12 idiom). | stdlib `subprocess` + `asyncio.subprocess` |
| New skill format / parser | Agno's `LocalSkills` implements the Anthropic Agent Skills spec: `SKILL.md` with YAML frontmatter, `scripts/`, `references/`, progressive disclosure via `get_skill_instructions` tool. **Don't invent a second format.** | Reuse `LocalSkills` — already wired in every Ixora agent that has skills |
| New tracing DB schema | Agno's `DatabaseSpanExporter` already writes OTel spans to PostgreSQL via `agno-storage`. | Query `agno_traces` / `agno_spans` tables directly |

## Integration Points with Existing Code

### 1. Enable Tracing (one line, blocking change)

In `app/factory.py` near the startup section where the shared `PostgresDb` is built:

```python
from agno.tracing import setup_tracing

setup_tracing(db=shared_postgres_db)  # BatchSpanProcessor by default
```

This flips on OTel capture across all existing agents — no per-agent changes. Every `Agent.run()` now produces structured spans in `agno_traces`/`agno_spans` tables.

**Gotcha:** `setup_tracing()` checks for an existing `TracerProvider` and silently returns if one is set. Call it exactly once, before agents are instantiated. Required for uvicorn reload scenarios where factory reinit.

### 2. IBMiShell Expansion (7 → ~12 tools)

Existing file: `agents/tools/ibmi_cli.py` (`IBMiCLITools` Toolkit). Current pattern is synchronous `subprocess.run` with JSON output. For v1.1 additions:

| New Tool | Pattern | Notes |
|----------|---------|-------|
| `run_cl` | `subprocess.run(['ibmi', 'cl', command, '--format', 'json'])` | Wrap `QCMDEXC`. Match existing `_run_cli` helper. Add to `requires_confirmation_tools` for mutations. |
| `run_pase` | Same | Wrap PASE shell exec. Read-only by default; require confirmation for writes. |
| `discover_services` | `run_sql("SELECT * FROM QSYS2.SERVICES_INFO WHERE ...")` | Thin wrapper — delegates to existing `run_sql`. This is the progressive-disclosure primitive from issue #87. |
| `describe_object` (rename from `describe`) | Current tool exists; rename for alignment with issue #87 | Non-breaking: keep old name as alias for one cycle. |
| `list_tools` | Introspect `self.tools` | Self-description primitive. Returns names + docstrings for the shell toolkit itself. |

**Subprocess idiom for v1.1:**
```python
# Keep using subprocess.run for sync (current pattern works)
# For new streaming variants, use asyncio.create_subprocess_exec:
proc = await asyncio.create_subprocess_exec(
    IBMI_CLI, *args,
    stdout=asyncio.subprocess.PIPE,
    stderr=asyncio.subprocess.PIPE,
)
stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=IBMI_CLI_TIMEOUT)
```
Use `communicate()` (not manual read loops) to avoid pipe-buffer deadlock. `asyncio.gather` stream-reading is only needed for true real-time line-by-line display, which isn't required for any v1.1 tool.

**Tenacity for resilience:**
```python
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=10),
    retry=retry_if_exception_type(subprocess.TimeoutExpired),
)
def _run_cli(self, ...):
    ...
```

### 3. Experiment Harness (pytest + AccuracyEval + ReliabilityEval)

Create `tests/experiments/test_system_health_variants.py`:

```python
import pytest
from agno.eval import AccuracyEval, ReliabilityEval

from agents.system_health import system_health_agent  # MCP 13-tool version
# NEW: variant that uses IBMiCLITools + skills
from experiments.variants import system_health_shell_agent

VARIANTS = [
    ("mcp-baseline", system_health_agent),
    ("ibmi-shell-v1", system_health_shell_agent),
]

QUESTIONS = [
    ("cpu-check", "What is the current CPU utilization?",
     "Around X% — should cite SYSTEM_STATUS"),
    ("active-jobs", "Show me the top 5 CPU-hungry active jobs",
     "List of 5 jobs sorted by ELAPSED_CPU_PERCENTAGE"),
]

@pytest.mark.parametrize("variant_name,agent", VARIANTS, ids=lambda v: v if isinstance(v, str) else "")
@pytest.mark.parametrize("q_id,question,expected", QUESTIONS)
def test_accuracy(variant_name, agent, q_id, question, expected):
    result = AccuracyEval(
        name=f"{variant_name}:{q_id}",
        agent=agent,
        input=question,
        expected_output=expected,
        num_iterations=3,
        file_path_to_save_results=f".planning/experiments/results/{variant_name}_{q_id}.json",
    ).run(print_summary=True)
    assert result.avg_score >= 7  # configurable floor per variant
```

ReliabilityEval fits the same pattern when you want to assert *which tools* were called (e.g., "variant B must call `run_sql`, must NOT call the old `system_status` MCP tool").

### 4. Findings Capture

Agno writes eval results to PostgreSQL via `db` param, and to JSON via `file_path_to_save_results`. For the lightweight experiment log required by the milestone, use:
- **Disk JSON** (git-tracked) — `file_path_to_save_results=".planning/experiments/results/<run-id>.json"`
- **PostgreSQL** — pass the existing `shared_postgres_db` to `AccuracyEval(db=...)` for SQL-queryable history
- **Markdown summary** — write a small helper that reads the JSON result files and produces `.planning/experiments/<date>-findings.md`. No library needed; stdlib `json` + f-strings.

## Stack Patterns by Variant

**If you need to compare answer quality across N agents on the same question set:**
- Use `pytest.mark.parametrize` on `(variant_name, agent)` + `(question, expected)`
- Call `AccuracyEval.run(num_iterations=3)` for each cell in the matrix
- Inspect mean/std dev in the Rich table output, also in the JSON files

**If you need to assert a specific tool trajectory:**
- Run the agent: `run_response = agent.run(question, stream=False)`
- Call `ReliabilityEval(agent_response=run_response, expected_tool_calls=["run_sql", "validate_sql"], expected_tool_call_arguments={"run_sql": {"statement": lambda s: "QSYS2.SYSTEM_STATUS" in s}}).run()`
- Use `allow_additional_tool_calls=True` during early exploration; tighten to `False` when you want exact-match enforcement

**If you need to profile latency/memory:**
- Wrap the `agent.run()` call in `PerformanceEval` — reports median + p95 across runs
- Use this to answer "does IBMiShell version take more tokens? Is it slower?"

**If you need to compare token usage across variants:**
- Read `run_response.metrics` directly — it's a `RunMetrics` object with `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`, `cost`, `duration`
- No extra library needed; just serialize to JSON alongside eval results

**If you need to hot-reload skills during a CLI session without restarting:**
- `skills.reload()` — `Skills` class supports it (`agno/skills/agent_skills.py:52`)
- Works for prompt iteration: edit `.agents/skills/health-check/SKILL.md`, call `skills.reload()` in REPL, re-run agent
- **Does NOT** work for Python code changes to agent modules — restart container (per CLAUDE.md workflow rule 2)
- **Does NOT** work automatically — you call `reload()` explicitly. No file watcher included.

## Version Compatibility

| Package A | Compatible With | Notes |
|-----------|-----------------|-------|
| `agno 2.5.14+` | `openinference-instrumentation-agno 0.1.28` | Verified via installed pyproject. Pin `openinference-instrumentation-agno` minor when upgrading Agno. |
| `agno 2.5.13+` | `ReliabilityEval` API | Earlier versions have only basic reliability checks. Milestone requires 2.5.13 minimum — **we have 2.5.14 locally, no upgrade needed**. |
| `agno 2.5.x` | `agno.skills.LocalSkills` | Stable since 2.5.0. Progressive disclosure pattern (metadata → SKILL.md → scripts/references) unchanged. |
| `opentelemetry-sdk 1.40.0` | `openinference-instrumentation-agno 0.1.28` | Installed, passes smoke. |
| `langfuse 3.x` (if added later) | `opentelemetry-exporter-otlp` | v3 SDK is OTLP-native — it coexists with Agno's DB exporter since both attach to the same `TracerProvider`. Test dual-export before committing in production. |
| Python 3.12+ | All above | `pyproject.toml` enforces `>=3.12,<4`. No blockers. |

## Installation

**Zero new packages needed for P0.** Everything is already in the environment:

```bash
# Confirm current state
uv pip show agno  # 2.5.14
uv pip show openinference-instrumentation-agno  # 0.1.28
uv pip show opentelemetry-sdk  # 1.40.0
uv pip show rich  # 13.9.4
uv pip show pytest  # 9.0.3
uv pip show pytest-asyncio  # 1.3.0
uv pip show tenacity  # 9.1.2
```

**Optional P1 upgrade** (only if Langfuse UI becomes useful):
```bash
# Add to pyproject.toml optional-dependencies.dev or a new [project.optional-dependencies.observability]
uv add --optional observability langfuse opentelemetry-exporter-otlp
```

**Optional P1 Agno bump to latest** (defer unless a specific 2.5.15 / 2.5.16 feature is needed):
```bash
# 2.5.15 added skills support to Team, nested workflows
# 2.5.16 added LLMsTxtReader, Salesforce tools, Azure AI Foundry Claude
uv add 'agno>=2.5.16'
```
Neither 2.5.15 nor 2.5.16 ship features required by v1.1 — **stay on 2.5.14 during experimentation** to reduce variables in comparison runs.

## Minimum Viable R&D Stack (TL;DR)

The complete v1.1 toolkit for issue #87 experimentation is:

1. **`agno.skills.LocalSkills`** — already in use, already imports in every agent that has skills
2. **`agno.eval.AccuracyEval`** + **`agno.eval.ReliabilityEval`** + **`agno.eval.PerformanceEval`** — zero install, import and use
3. **`agno.tracing.setup_tracing(db)`** — one line in `app/factory.py`
4. **`run_response.metrics`** — already populated on every run, just read it
5. **`pytest.mark.parametrize`** — the A/B matrix harness
6. **`subprocess.run` + `tenacity`** — the IBMiShell subprocess pattern
7. **`Skills.reload()`** — CLI-driven skill iteration without restart

**No new packages added to `pyproject.toml` for P0.** Every capability listed above is either already in the venv or ships with `agno 2.5.14`.

## Alternatives Considered

| Category | Recommended | Alternative | Why Not |
|----------|-------------|-------------|---------|
| Eval harness | `agno.eval.*` | Braintrust, LangSmith, Phoenix | All three are production-grade, but each pulls in a new account/container/paradigm for a milestone that may produce no outputs beyond `.planning/experiments/`. Agno's evals cover the 80% case and coexist with Agno itself. Revisit post-v1.1 if experiment volume grows. |
| Eval harness | `agno.eval.*` | `inspect-ai` (UK AISI) | Inspect is excellent for standalone benchmarks but owns its own task/solver/scorer lifecycle. Running Ixora agents under Inspect means building a solver adapter — too much scaffolding for an R&D milestone. |
| Eval harness | `agno.eval.*` | DIY pytest + JSON diffing | Would work, but `AccuracyEval` already gives LLM-as-judge with multi-iteration + std dev + DB logging. Reinventing that helps no one. |
| Observability | `agno.tracing.setup_tracing` + Agno DB | Langfuse + self-hosted docker compose service | Langfuse is the right answer at scale, but Agno DB traces are queryable via psql today and already write to the shared `agno-storage`. Defer Langfuse to P1 unless the JSON traces prove unusable. |
| Observability | Agno OTel spans | Custom OTel instrumentation | `openinference-instrumentation-agno` already covers all Agno primitives with OpenInference semantic conventions. No gap to fill. |
| Skills format | Agno `LocalSkills` (Anthropic spec) | Custom YAML + Jinja registry | Agno's `LocalSkills` validates against the Anthropic Agent Skills spec (`SKILL.md` + frontmatter + scripts/references + progressive disclosure). Inventing a parallel format loses compatibility with upstream Anthropic tooling and every other Agno project. |
| Subprocess wrapper | stdlib `subprocess.run` / `asyncio.subprocess` | `pexpect`, `sh`, `plumbum`, `sarge` | Already working with stdlib in `ibmi_cli.py`. No streaming or PTY requirements. Extra deps = extra failure modes on multi-arch (ppc64le) builds. |
| Retry | `tenacity` (already transitively installed) | `backoff`, DIY loops | `tenacity` is already in the venv. `backoff` is older and less maintained. DIY retry loops lose observability. |
| CLI experiment runner | `pytest` + `pytest.mark.parametrize` | `click`-based custom runner, Jupyter notebook | pytest is already the test runner, already installed, parametrizes cleanly, has JSON output plugins, and runs in CI. Jupyter adds a UI layer nobody asked for. |
| Hot reload | `Skills.reload()` + uvicorn `--reload` | `watchdog` + custom file watcher | Agno's reload is explicit (call `skills.reload()`), which is actually better for experimentation — you control when context refreshes. uvicorn `--reload` on Agno's `AgentOS` already watches Python files. Adding watchdog duplicates this. |
| Findings capture | Disk JSON + git-tracked markdown | Weights & Biases, MLflow | Massive overkill. Milestone output is "did we learn enough to pattern-design v1.2?" — git-tracked markdown + JSON answers that. |

## Risks to Validate

| Risk | Severity | Mitigation / Test |
|------|----------|-------------------|
| `setup_tracing()` + Langfuse OTel exporter coexistence not explicitly documented by Agno | MEDIUM | Test empirically before adding Langfuse. Both attach processors to the same `TracerProvider`; in principle works. Fallback: use Langfuse alone and skip Agno DB export. |
| `ReliabilityEval` is new (v2.5.13, Apr 2026) — could have rough edges | LOW | Source-reviewed locally. API looks stable. Early reports in release notes mention argument validation improvements. Use `allow_additional_tool_calls=True` during exploration to avoid false negatives. |
| `AccuracyEval` default evaluator model is OpenAI `o4-mini` — requires `OPENAI_API_KEY` in the experiment runner env | MEDIUM | Override with Anthropic Claude judge: `AccuracyEval(model=Anthropic(id="claude-sonnet-4-6"))`. Ixora already has Anthropic creds in dev. |
| Agno's `DatabaseSpanExporter` writes to PostgreSQL on every span — may slow hot iteration | LOW | Use `batch_processing=True` in `setup_tracing()` for async batching. Default is `SimpleSpanProcessor` (immediate), fine for CLI runs but switch to batch in long runs. |
| `Skills.reload()` is not automatic — you must call it after editing SKILL.md | LOW | Document this in the experiment harness README. Add a `--reload-skills` flag to the CLI runner that calls `skills.reload()` before each question. |
| Running `pytest` against real IBM i system is slow and flaky | MEDIUM | Use `@pytest.mark.slow` + `-k "not slow"` for fast inner loop. Reserve full parametrize grids for CI or on-demand runs. |
| `ibmi` CLI binary availability varies across dev containers | LOW | Already handled by `_run_cli` helper (`FileNotFoundError` → structured JSON error). Document in the experiment harness setup that CLI must be installed + configured. |

## Sources

### Verified (HIGH confidence)

- **Agno source (local editable install)** — `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/agno-dev/agno/libs/agno/agno/` — read `skills/`, `eval/`, `tracing/`, `metrics.py` directly
- **Agno PyPI** — [pypi.org/project/agno](https://pypi.org/project/agno/) — latest 2.5.16 (2026-04-10), installed locally 2.5.14
- **Agno Releases** — [github.com/agno-agi/agno/releases](https://github.com/agno-agi/agno/releases) — v2.5.13 (Apr 1 2026) introduced `ReliabilityEval` with subset matching + argument validation
- **Agno Langfuse integration** — [docs.agno.com/integrations/observability/langfuse](https://docs.agno.com/integrations/observability/langfuse) — confirms OTLP exporter path
- **Agno Reliability Eval docs** — [docs.agno.com/concepts/evals/reliability](https://docs.agno.com/concepts/evals/reliability)
- **Anthropic "Seeing Like an Agent"** — [claude.com/blog/seeing-like-an-agent](https://claude.com/blog/seeing-like-an-agent) — Thariq Shihipar, April 2026 — core philosophy driving issue #87
- **Anthropic Agent Skills spec** — [claude.com/blog/equipping-agents-for-the-real-world-with-agent-skills](https://claude.com/blog/equipping-agents-for-the-real-world-with-agent-skills) — SKILL.md + frontmatter + progressive disclosure (3 tiers)
- **openinference-instrumentation-agno 0.1.28** — verified via `uv pip show`
- **opentelemetry-sdk 1.40.0** — verified via `uv pip show`
- **Python asyncio subprocess docs** — [docs.python.org/3/library/asyncio-subprocess.html](https://docs.python.org/3/library/asyncio-subprocess.html) — `communicate()` pattern for avoiding deadlock
- **pytest parametrize docs** — [docs.pytest.org/en/stable/how-to/parametrize.html](https://docs.pytest.org/en/stable/how-to/parametrize.html)
- **tenacity 9.1.2** — verified via `uv pip show`

### MEDIUM confidence

- **Langfuse Python SDK v3 GA June 2025** — [langfuse.com/changelog/2025-06-05-python-sdk-v3-generally-available](https://langfuse.com/changelog/2025-06-05-python-sdk-v3-generally-available) — OTEL-native, compatible with OTLP
- **Langfuse + OpenTelemetry integration** — [langfuse.com/integrations/native/opentelemetry](https://langfuse.com/integrations/native/opentelemetry)
- **Inspect AI framework** — [inspect.aisi.org.uk](https://inspect.aisi.org.uk/) — UK AISI; latest 0.3.205 (2026-04-04). Excellent but wrong fit for this milestone.
- **Agno vs competitors (instantiation speed claims)** — [agno.com](https://www.agno.com) — marketing content, not a hard benchmark

### LOW confidence / unused

- Third-party "best LLM eval platform 2025" listicles — all converge on Braintrust/LangSmith/Langfuse/Phoenix. Used only to confirm those are the names in the ecosystem; not authoritative on technical fit.

---

*Stack research for: v1.1 Agent Design Experimentation milestone*
*Researched: 2026-04-13*
*Key insight: the entire stack is already installed. The work is wiring, not adding.*
