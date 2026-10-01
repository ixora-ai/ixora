#!/usr/bin/env node
// Time every case in dev/perf/cases.json as a fresh CLI process against the
// WAN-emulated sandbox, and record per (case, rep) rows in the hill-climb
// layout (see the claude-api eval-hillclimb guide):
//
//   <flow>/<variant>/results.jsonl   one row per (case, rep), appended as it lands
//   <flow>/<variant>/summary.json    description + environment fingerprint
//   <flow>/<variant>/traces/<id>_rep<k>.json   request log per run (train ids only)
//   <flow>/<variant>/outputs/<id>.txt          normalized stdout of rep 0
//
//   node dev/perf/run.mjs --flow .project/hillclimb/api-perf --variant baseline \
//     --reps 7 --cli <ixora-cli>/dist/index.js --home dev/sandbox/.state/perf/home \
//     --description "baseline"
//
// Resumable: (case, rep) pairs already in results.jsonl are skipped. Runs are
// sequential (latency is the metric) and case order is shuffled per rep so
// drift spreads over every case.

import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { appendFileSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { normalize, shape } from "./normalize.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const opt = Object.fromEntries(
  process.argv.slice(2).reduce((acc, a, i, all) => (a.startsWith("--") ? [...acc, [a.slice(2), all[i + 1]]] : acc), []),
);
const flow = resolve(opt.flow ?? ".project/hillclimb/api-perf");
const variant = opt.variant ?? "baseline";
const reps = Number(opt.reps ?? 7);
const cli = resolve(opt.cli);
const home = resolve(opt.home);
const instance = opt.instance ?? "wan";
const control = `http://127.0.0.1:${opt.control ?? 28298}`;
// --no-proxy: a real remote instance (no WAN proxy, so no request counters).
const noProxy = process.argv.includes("--no-proxy");
const baselineDir = join(flow, opt.compare ?? "baseline");
const out = join(flow, variant);
const HARNESS = ["wan-proxy.mjs", "run.mjs", "normalize.mjs", "cases.json", "seed.sh", "trace-fetch.mjs"];
const traceFile = join(tmpdir(), `ixora-perf-trace-${process.pid}.json`);

const { cases } = JSON.parse(readFileSync(join(here, "cases.json"), "utf8"));
const state = existsSync(join(flow, "_state.json")) ? JSON.parse(readFileSync(join(flow, "_state.json"), "utf8")) : {};
const trainIds = new Set(state.train_ids ?? cases.map((c) => c.id));

mkdirSync(join(out, "traces"), { recursive: true });
mkdirSync(join(out, "outputs"), { recursive: true });
const resultsPath = join(out, "results.jsonl");
const done = new Set(
  existsSync(resultsPath)
    ? readFileSync(resultsPath, "utf8").split("\n").filter(Boolean).map((l) => {
        const r = JSON.parse(l);
        return `${r.prompt_id}#${r.rep}`;
      })
    : [],
);

function sha(text) {
  return createHash("sha256").update(text).digest("hex").slice(0, 16);
}
function git(dir, ...args) {
  try {
    return execFileSync("git", ["-C", dir, ...args], { encoding: "utf8" }).trim();
  } catch {
    return "";
  }
}
function fingerprint(dir) {
  return { head: git(dir, "rev-parse", "--short", "HEAD"), dirty: sha(git(dir, "diff", "HEAD")) };
}

function mulberry32(seed) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function shuffled(list, seed) {
  const rand = mulberry32(seed);
  const a = [...list];
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

function runOnce(args) {
  const env = { ...process.env, HOME: home, IXORA_NO_IDENTITY: "1", NO_COLOR: "1", COLUMNS: "150" };
  if (noProxy) {
    // No proxy log against a remote instance: the CLI process records its own requests.
    env.NODE_OPTIONS = `${env.NODE_OPTIONS ?? ""} --import ${join(here, "trace-fetch.mjs")}`.trim();
    env.IXORA_PERF_TRACE = traceFile;
    rmSync(traceFile, { force: true });
  }
  delete env.FORCE_COLOR;
  delete env.COLORTERM;
  return new Promise((resolvePromise) => {
    const start = performance.now();
    // A case naming the sandbox's instance ("wan") names the one under test.
    const argv = args.map((a) => (a === "wan" ? instance : a));
    const child = spawn(process.execPath, [cli, "-i", instance, ...argv, "-o", "table"], { env });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (d) => (stdout += d));
    child.stderr.on("data", (d) => (stderr += d));
    child.on("close", (code) => resolvePromise({ code, ms: performance.now() - start, stdout, stderr }));
  });
}

async function proxy(path, method = "GET") {
  if (noProxy) {
    if (method !== "GET") return "";
    // Shaped like the proxy's log, from the CLI's own record (no server time).
    const t = existsSync(traceFile) ? JSON.parse(readFileSync(traceFile, "utf8")) : { connections: [], requests: [] };
    return {
      connections: t.connections.length,
      bytes_down: t.requests.reduce((s, r) => s + (r.bytes_down ?? 0), 0),
      requests: t.requests.map((r) => ({ ...r, conn: "?", server_ms: null })),
      connect_ms: t.connections.map((c) => c.connect_ms),
    };
  }
  const res = await fetch(`${control}${path}`, { method });
  return method === "GET" ? res.json() : res.text();
}

const summaryPath = join(out, "summary.json");
if (!existsSync(summaryPath)) {
  const cliDir = resolve(dirname(cli), "..");
  writeFileSync(
    summaryPath,
    JSON.stringify(
      {
        description: opt.description ?? variant,
        target: "code",
        env: {
          ixora: fingerprint(resolve(here, "../..")),
          cli: fingerprint(cliDir),
          harness_sha: sha(HARNESS.map((f) => readFileSync(join(here, f), "utf8")).join("\0")),
          reps,
          node: process.version,
        },
      },
      null,
      2,
    ),
  );
}

// Warm the sign-in cache and the page cache so rep 0 is not a cold outlier.
for (let i = 0; i < 2; i++) await runOnce(["whoami"]);

const total = cases.length * reps;
let landed = done.size;
for (let rep = 0; rep < reps; rep++) {
  for (const c of shuffled(cases, 1000 + rep)) {
    if (done.has(`${c.id}#${rep}`)) continue;
    await proxy("/reset", "POST");
    const run = await runOnce(c.args);
    const stats = await proxy("/stats");
    const norm = c.compare === "shape" ? shape(run.stdout) : normalize(run.stdout);
    if (rep === 0) writeFileSync(join(out, "outputs", `${c.id}.txt`), norm);
    const basePath = join(baselineDir, "outputs", `${c.id}.txt`);
    const sameOutput = existsSync(basePath) ? Number(readFileSync(basePath, "utf8") === norm) : 1;
    const row = {
      prompt_id: c.id,
      rep,
      prompt: `ixora ${c.args.join(" ")}`,
      tags: c.tags,
      grade: {
        latency_ms: Math.round(run.ms),
        requests: stats.requests.length,
        connections: stats.connections,
        kb_down: Math.round(stats.bytes_down / 102.4) / 10,
        server_ms: Math.round(stats.requests.reduce((s, r) => s + (r.server_ms ?? 0), 0)),
        same_output: run.code === 0 ? sameOutput : 0,
      },
      exit_code: run.code,
      model: "n/a",
      latency_s: Math.round(run.ms) / 1000,
      usage: { input_tokens: 0, output_tokens: 0 },
    };
    appendFileSync(resultsPath, `${JSON.stringify(row)}\n`);
    if (trainIds.has(c.id)) {
      const turns = [
        { role: "user", content: row.prompt },
        ...stats.requests.flatMap((r) => [
          { role: "tool_call", name: "http", content: `${r.method} ${r.path}  (conn ${r.conn}, sent at +${Math.round(r.start_ms)} ms)` },
          {
            role: "tool_result",
            name: "http",
            content: `first byte +${Math.round(r.ttfb_ms ?? -1)} ms after send; server ${Math.round(r.server_ms ?? -1)} ms; ${r.bytes_down} bytes`,
          },
        ]),
        { role: "assistant", content: `exit ${run.code} in ${Math.round(run.ms)} ms, ${stats.connections} connection(s)${stats.connect_ms ? ` (connect ms: ${stats.connect_ms.join(", ")})` : ""}\n\n${run.stdout}${run.stderr ? `\n[stderr]\n${run.stderr}` : ""}` },
      ];
      writeFileSync(join(out, "traces", `${c.id}_rep${rep}.json`), JSON.stringify(turns, null, 1));
    }
    landed++;
    if (landed % 22 === 0 || landed === total) {
      const line = `${landed}/${total} done`;
      writeFileSync(join(out, "progress.txt"), `${line}\n`);
      process.stderr.write(`${line}\n`);
    }
  }
}
