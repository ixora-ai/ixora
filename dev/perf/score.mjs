#!/usr/bin/env node
// Score hill-climb variants from their results.jsonl (never from a stored
// aggregate): per split, the mean over cases of each case's median latency,
// the paired difference against a reference variant with a bootstrap 95% CI
// (resampling reps within each case), and the guardrail columns.
//
//   node dev/perf/score.mjs --flow .project/hillclimb/api-perf [--ref baseline] v1 v2 ...
//   node dev/perf/score.mjs --flow ... --split   # write a stratified train/test split to _state.json

import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const argv = process.argv.slice(2);
const flag = (name, dflt) => {
  const i = argv.indexOf(`--${name}`);
  return i === -1 ? dflt : argv[i + 1];
};
const flow = resolve(flag("flow", ".project/hillclimb/api-perf"));
const ref = flag("ref", "baseline");
const statePath = join(flow, "_state.json");

function mulberry32(seed) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

if (argv.includes("--split")) {
  const { cases } = JSON.parse(readFileSync(join(here, "cases.json"), "utf8"));
  const rand = mulberry32(20260930);
  const byTag = new Map();
  for (const c of cases) byTag.set(c.tags[0], [...(byTag.get(c.tags[0]) ?? []), c.id]);
  const train = [];
  const test = [];
  for (const ids of byTag.values()) {
    const s = [...ids].sort(() => rand() - 0.5);
    const half = Math.floor(s.length / 2);
    train.push(...s.slice(0, half));
    test.push(...s.slice(half));
  }
  const state = existsSync(statePath) ? JSON.parse(readFileSync(statePath, "utf8")) : {};
  Object.assign(state, { train_ids: train, test_ids: test });
  writeFileSync(statePath, JSON.stringify(state, null, 2));
  console.log(`train (${train.length}): ${train.join(", ")}\ntest (${test.length}): ${test.join(", ")}`);
  process.exit(0);
}

const state = JSON.parse(readFileSync(statePath, "utf8"));
const splits = { test: new Set(state.test_ids), train: new Set(state.train_ids) };

function load(variant) {
  const path = join(flow, variant, "results.jsonl");
  const rows = existsSync(path) ? readFileSync(path, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)) : [];
  const byCase = new Map();
  for (const r of rows) byCase.set(r.prompt_id, [...(byCase.get(r.prompt_id) ?? []), r]);
  return byCase;
}
const median = (xs) => {
  const s = [...xs].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};
const mean = (xs) => xs.reduce((a, b) => a + b, 0) / xs.length;

function splitStats(byCase, ids) {
  const cs = [...ids].filter((id) => byCase.has(id));
  const col = (k) => mean(cs.map((id) => median(byCase.get(id).map((r) => r.grade[k]))));
  return {
    n: cs.length,
    latency: col("latency_ms"),
    requests: col("requests"),
    connections: col("connections"),
    kb: col("kb_down"),
    server: col("server_ms"),
    same: mean(cs.flatMap((id) => byCase.get(id).map((r) => r.grade.same_output))),
    rows: cs.reduce((s, id) => s + byCase.get(id).length, 0),
  };
}

/** Paired mean-of-medians difference (variant - ref) with a bootstrap 95% CI over reps. */
function paired(a, b, ids) {
  const cs = [...ids].filter((id) => a.has(id) && b.has(id));
  const la = cs.map((id) => a.get(id).map((r) => r.grade.latency_ms));
  const lb = cs.map((id) => b.get(id).map((r) => r.grade.latency_ms));
  const point = mean(cs.map((_, i) => median(la[i]) - median(lb[i])));
  const rand = mulberry32(7);
  const draw = (xs) => xs.map(() => xs[Math.floor(rand() * xs.length)]);
  const boots = [];
  for (let k = 0; k < 2000; k++) boots.push(mean(cs.map((_, i) => median(draw(la[i])) - median(draw(lb[i])))));
  boots.sort((x, y) => x - y);
  return { point, lo: boots[50], hi: boots[1949] };
}

const variants = argv.filter((a, i) => !a.startsWith("--") && !argv[i - 1]?.startsWith("--"));
const refData = load(ref);
const fmt = (x, d = 0) => (Number.isFinite(x) ? x.toFixed(d) : "-");
console.log("| variant | test ms | Δ test vs " + ref + " (95% CI) | train ms | Δ train | req | conns | KB | server ms | same output | rows |");
console.log("|---|---|---|---|---|---|---|---|---|---|---|");
for (const v of [ref, ...variants.filter((v) => v !== ref)]) {
  const d = load(v);
  const te = splitStats(d, splits.test);
  const tr = splitStats(d, splits.train);
  const all = splitStats(d, new Set([...splits.test, ...splits.train]));
  const dt = v === ref ? null : paired(d, refData, splits.test);
  const dr = v === ref ? null : paired(d, refData, splits.train);
  const delta = (p) => (p ? `${fmt(p.point)} [${fmt(p.lo)}, ${fmt(p.hi)}]` : "-");
  console.log(
    `| ${v} | ${fmt(te.latency)} | ${delta(dt)} | ${fmt(tr.latency)} | ${delta(dr)} | ${fmt(all.requests, 1)} | ${fmt(all.connections, 1)} | ${fmt(all.kb, 1)} | ${fmt(all.server)} | ${fmt(all.same * 100)}% | ${all.rows} |`,
  );
}
if (argv.includes("--cases")) {
  console.log("\n| case | split | " + [ref, ...variants.filter((v) => v !== ref)].join(" | ") + " |");
  console.log("|---|---|" + [ref, ...variants].map(() => "---").join("|") + "|");
  const data = [ref, ...variants.filter((v) => v !== ref)].map(load);
  for (const id of [...splits.test, ...splits.train]) {
    const cells = data.map((d) => (d.has(id) ? fmt(median(d.get(id).map((r) => r.grade.latency_ms))) : "-"));
    console.log(`| ${id} | ${splits.test.has(id) ? "test" : "train"} | ${cells.join(" | ")} |`);
  }
}
