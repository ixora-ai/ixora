#!/usr/bin/env node
// A TCP proxy that makes a local API behave like one across a WAN, and
// records what each CLI invocation sent over it.
//
//   node dev/perf/wan-proxy.mjs --listen 28299 --upstream 127.0.0.1:28200 --rtt 100 --control 28298
//
// Per connection it models what dominates a remote instance (measured against
// the OpenShift route, 100 ms RTT, TLS 1.3, HTTP/1.1):
//   - setup: the first bytes wait 2 x RTT (TCP handshake + TLS 1.3 handshake);
//   - latency: every chunk waits RTT/2 in each direction;
//   - TCP slow start: the response direction sends at most cwnd bytes per RTT,
//     cwnd starting at 10 segments and doubling each full window.
// Order within a direction is preserved.
//
// Control port (HTTP): POST /reset clears the log; GET /stats returns
// {connections, requests: [{method, path, conn, start_ms, ttfb_ms, server_ms, bytes_down}], bytes_up, bytes_down}.
// server_ms is the upstream's own time to first byte (no emulated delay).

import http from "node:http";
import net from "node:net";

const args = Object.fromEntries(
  process.argv.slice(2).reduce((acc, a, i, all) => (a.startsWith("--") ? [...acc, [a.slice(2), all[i + 1]]] : acc), []),
);
const LISTEN = Number(args.listen ?? 28299);
const [UP_HOST, UP_PORT] = (args.upstream ?? "127.0.0.1:28200").split(":");
const RTT = Number(args.rtt ?? 100);
const CONTROL = Number(args.control ?? 28298);
const MSS = 1460;
const INIT_CWND = 10 * MSS;

let log;
function reset() {
  log = { t0: performance.now(), connections: 0, requests: [], bytes_up: 0, bytes_down: 0 };
}
reset();

const REQUEST_LINE = /^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) (\S+) HTTP\/1\.[01]\r\n/;

/**
 * A direction's writer: one queue, released in order, each item no earlier
 * than its release time; end() after the last. (One timer per chunk would
 * reorder chunks: Node rounds timer delays to whole milliseconds.)
 */
function orderedWriter(dest) {
  const queue = [];
  let last = 0;
  let timer = null;
  const pump = () => {
    timer = null;
    const now = performance.now();
    while (queue.length && queue[0].at <= now) {
      const item = queue.shift();
      if (item.end) dest.end();
      else if (dest.writable) dest.write(item.chunk);
    }
    if (queue.length) timer = setTimeout(pump, Math.max(1, Math.ceil(queue[0].at - now)));
  };
  const push = (item, earliest) => {
    item.at = last = Math.max(earliest, last);
    queue.push(item);
    if (!timer) timer = setTimeout(pump, Math.max(0, Math.ceil(item.at - performance.now())));
  };
  const write = (chunk, releaseAt) => push({ chunk }, releaseAt);
  write.end = (earliest) => push({ end: true }, earliest);
  return write;
}

net
  .createServer((client) => {
    const conn = ++log.connections;
    const opened = performance.now();
    const ready = opened + 2 * RTT; // TCP + TLS 1.3 handshakes
    const upstream = net.connect(Number(UP_PORT), UP_HOST);
    const toUpstream = orderedWriter(upstream);
    const toClient = orderedWriter(client);
    const pending = []; // requests on this connection awaiting their first response byte
    let cwnd = INIT_CWND;
    let windowStart = 0;
    let sentInWindow = 0;

    client.on("data", (chunk) => {
      log.bytes_up += chunk.length;
      const now = performance.now();
      const text = chunk.toString("latin1");
      const m = REQUEST_LINE.exec(text);
      const releaseAt = Math.max(now, ready) + RTT / 2;
      if (m) {
        const req = { method: m[1], path: m[2], conn, start_ms: now - log.t0, sent_at: releaseAt, ttfb_ms: null, server_ms: null, bytes_down: 0 };
        log.requests.push(req);
        pending.push(req);
      }
      toUpstream(chunk, releaseAt);
    });

    upstream.on("data", (chunk) => {
      const now = performance.now();
      log.bytes_down += chunk.length;
      const req = pending[0] ?? log.requests.findLast((r) => r.conn === conn);
      if (req && req.server_ms === null) {
        req.server_ms = Math.max(0, now - req.sent_at);
        pending.shift();
      }
      if (req) req.bytes_down += chunk.length;
      // Slow start: release in cwnd-sized windows, one RTT apart.
      let offset = 0;
      let at = now + RTT / 2;
      while (offset < chunk.length) {
        if (windowStart === 0 || at - windowStart >= RTT) {
          if (windowStart !== 0 && sentInWindow >= cwnd) cwnd *= 2;
          windowStart = at;
          sentInWindow = 0;
        }
        const room = cwnd - sentInWindow;
        if (room <= 0) {
          at = windowStart + RTT;
          continue;
        }
        const piece = chunk.subarray(offset, offset + room);
        sentInWindow += piece.length;
        offset += piece.length;
        toClient(piece, at);
        if (req && req.ttfb_ms === null) req.ttfb_ms = at - log.t0 - req.start_ms;
      }
    });

    const close = () => {
      client.destroy();
      upstream.destroy();
    };
    client.on("error", close);
    upstream.on("error", close);
    client.on("end", () => toUpstream.end(performance.now() + RTT / 2));
    upstream.on("end", () => toClient.end(performance.now() + RTT / 2));
  })
  .listen(LISTEN, "127.0.0.1");

http
  .createServer((req, res) => {
    if (req.method === "POST" && req.url === "/reset") {
      reset();
      res.end("ok");
      return;
    }
    if (req.url === "/stats") {
      const { t0, ...rest } = log;
      res.setHeader("content-type", "application/json");
      res.end(JSON.stringify({ ...rest, requests: rest.requests.map(({ sent_at, ...r }) => r) }));
      return;
    }
    res.statusCode = 404;
    res.end();
  })
  .listen(CONTROL, "127.0.0.1");

process.stderr.write(`wan-proxy :${LISTEN} -> ${UP_HOST}:${UP_PORT}, rtt ${RTT} ms, control :${CONTROL}\n`);
