// Preload (node --import) that records the CLI's HTTP requests from undici's
// diagnostics channels, for runs against a remote instance where the WAN
// proxy's log is not available. Writes JSON to $IXORA_PERF_TRACE on exit:
// {connections: [{at_ms, connect_ms}], requests: [{method, path, start_ms, ttfb_ms, bytes_down}]}
// Times are milliseconds since process start; nothing about headers or bodies
// is recorded but the response's content-length.

import diagnostics from "node:diagnostics_channel";
import { writeFileSync } from "node:fs";

const out = process.env.IXORA_PERF_TRACE;
if (out) {
  const now = () => Math.round(performance.now());
  const connections = [];
  const requests = [];
  // Connects complete in the order they start often enough; pair them FIFO.
  const pendingConnect = [];
  const byRequest = new WeakMap();

  diagnostics.subscribe("undici:client:beforeConnect", () => {
    pendingConnect.push(now());
  });
  diagnostics.subscribe("undici:client:connected", () => {
    const started = pendingConnect.shift() ?? now();
    connections.push({ at_ms: started, connect_ms: now() - started });
  });
  diagnostics.subscribe("undici:request:create", ({ request }) => {
    const entry = { method: request.method, path: request.path, start_ms: now(), ttfb_ms: null, bytes_down: null };
    byRequest.set(request, entry);
    requests.push(entry);
  });
  diagnostics.subscribe("undici:request:headers", ({ request, response }) => {
    const entry = byRequest.get(request);
    if (!entry) return;
    entry.ttfb_ms = now() - entry.start_ms;
    const headers = response.headers ?? [];
    for (let i = 0; i < headers.length; i += 2) {
      if (String(headers[i]).toLowerCase() === "content-length") entry.bytes_down = Number(String(headers[i + 1]));
    }
  });
  process.on("exit", () => writeFileSync(out, JSON.stringify({ connections, requests })));
}
