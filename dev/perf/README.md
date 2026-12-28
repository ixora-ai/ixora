# Latency eval

Times `ixora` CLI commands end to end against a dev sandbox whose API sits
behind a proxy that behaves like a WAN: 100 ms RTT, 2-RTT connection setup
(TCP + TLS 1.3), TCP slow start. A cold `GET /health` through it takes
~305 ms, against ~330 ms measured on the OpenShift route.

| File | Does |
|---|---|
| `wan-proxy.mjs` | The proxy; its control port resets and returns the request log |
| `seed.sh` | Applies a fixed agent set (16 agents) to a sandbox |
| `cases.json` | The commands timed; `tags[0]` is the split stratum |
| `run.mjs` | Runs every case R times as a fresh process; one row per (case, rep) |
| `score.mjs` | Mean of per-case medians per split, paired bootstrap CI vs a reference |
| `normalize.mjs` | Masks timings, ages and timestamps for the output guardrail |
| `trace-fetch.mjs` | Preload that records the CLI's own requests, for remote runs |

## Run

```bash
dev/sandbox/sbx --name perf up --ixora "$PWD" --cli ../ixora-cli
dev/perf/seed.sh perf
node dev/perf/wan-proxy.mjs --listen 28299 --upstream 127.0.0.1:28200 --rtt 100 --control 28298 &
HOME=dev/sandbox/.state/perf/home node <cli>/dist/index.js instances add --id wan \
  --agentos-url http://127.0.0.1:28299 --agentos-key-stdin < dev/sandbox/.state/perf/admin-token
node dev/perf/score.mjs --flow .project/hillclimb/api-perf --split
node dev/perf/run.mjs --flow .project/hillclimb/api-perf --variant baseline --reps 7 \
  --cli <cli>/dist/index.js --home dev/sandbox/.state/perf/home
node dev/perf/score.mjs --flow .project/hillclimb/api-perf v1 --cases
```

Against a remote instance, pass `--no-proxy --instance <id> --home ~`: the CLI
records its own requests through `trace-fetch.mjs` (a `--import` preload on
undici's diagnostics channels: connect time, time to first byte, size); there
is no server time without the proxy.

Results live under `.project/` (gitignored). Rerun a no-change control before
trusting a delta: identical code lands within about ±15 ms.

## API and containers

`api/` times the API itself: the agent and team lists, single views, agent runs
and how long `/health` waits while a list is built. It needs an instance of its
own with throwaway data, whose Postgres loads `pg_stat_statements`
(`-c shared_preload_libraries=pg_stat_statements`), an instance `postgres`
connection named `shop` to a database with an `orders` table, and a stand-in
model (`IXORA_ENDPOINTS`, an OpenAI-compatible server that answers at once), so
a run costs nothing and shows the API's own time.

| File | Does |
|---|---|
| `api/seed.py N [T]` | Applies N agents and T teams of four |
| `api/api_bench.py` | Median, worst case, SQL statements and size per route; runs per second at 1, 8 and 32 at once |
| `api/snapshot.py DIR` | Saves what the lists answer, as an admin and as a member, to compare two builds with `diff -r` |

```bash
export PERF_URL=http://127.0.0.1:48000 PERF_KEY_FILE=<file with an admin key> PERF_DB=<Postgres container>
uv run python dev/perf/api/seed.py 300 20
uv run python dev/perf/api/api_bench.py --json before.json
```

Compare the statement counts first: they do not depend on how busy the machine is.
