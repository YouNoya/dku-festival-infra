const assert = require("node:assert/strict");
const { test } = require("node:test");
const { createControl, signature } = require("../review-site/api/s1-control.js");

test("aborted preparation costs nothing and a verified trial is charged only when the fault starts", async () => {
  let state = { armedUntil: 0, issued: 0, job: null };
  let version = 0;
  let now = 1787744000000;
  const secret = "s".repeat(64);
  const api = createControl({
    secret, clock: () => now,
    load: async () => ({ state, etag: version }),
    readUpstream: async (_relay, path) => ({ status: 200, body: { id: Number(path.split("/").at(-1)) }, backend: "a" }),
    save: async (next, tag) => {
      if (tag !== version) throw Object.assign(new Error("race"), { name: "BlobPreconditionFailedError" });
      state = next;
      version++;
    },
  });
  const client = { origin: "https://dku-festival-review-2026.vercel.app" };
  const worker = { authorization: "Bearer " + secret };
  const claims = [now, now + 60_000, "a".repeat(16)].join(".");
  const ticket = claims + "." + signature(secret, claims);
  async function post(op, fields, headers) {
    const response = { setHeader() {}, end(data) { this.data = JSON.parse(data); } };
    await api({ method: "POST", headers, body: { op, ...fields } }, response);
    return response;
  }
  assert.equal((await post("start", { ticket }, {})).statusCode, 401);
  assert.equal((await post("start", { ticket }, client)).statusCode, 503);
  assert.equal((await post("public-start", {}, {})).statusCode, 403);
  assert.equal((await post("public-start", {}, client)).statusCode, 503);
  await post("arm", { until: now + 60_000, live: true, accounting: true }, worker);
  const starts = await Promise.all([post("start", { ticket }, client), post("start", { ticket }, client)]);
  assert.deepEqual(starts.map((reply) => reply.statusCode).sort(), [202, 409]);
  const claimsRace = await Promise.all([post("claim", {}, worker), post("claim", {}, worker)]);
  assert.equal(claimsRace.filter((reply) => reply.statusCode === 200 && reply.data.id).length, 1);
  assert.equal((await post("finish", { id: state.job.id }, worker)).statusCode, 200);
  assert.equal((await post("start", { ticket }, client)).statusCode, 409);

  assert.equal((await post("public-start", {}, client)).statusCode, 202);
  assert.equal((await post("claim", {}, worker)).statusCode, 200);
  assert.equal((await post("fault-start", { id: state.job.id }, worker)).statusCode, 409);
  assert.equal((await post("finish", { id: state.job.id }, worker)).statusCode, 200);
  assert.equal(state.publicSlots, 5);
  const duringCooldown = await post("public-start", {}, client);
  assert.equal(duringCooldown.statusCode, 409);
  assert.equal(duringCooldown.data.error, "cooldown");
  now += 16_000;

  const publicStarts = await Promise.all([post("public-start", {}, client), post("public-start", {}, client)]);
  assert.deepEqual(publicStarts.map((reply) => reply.statusCode).sort(), [202, 409]);
  assert.equal((await post("open-public", {}, worker)).statusCode, 409);
  assert.equal((await post("claim", {}, worker)).statusCode, 200);
  const relay = { id: state.job.id, host: "notice.region.lhr.life", notice_id: 123 };
  assert.equal((await post("relay-on", relay, client)).statusCode, 401);
  assert.equal((await post("relay-on", { ...relay, host: "example.com" }, worker)).statusCode, 422);
  assert.equal((await post("relay-on", relay, worker)).statusCode, 200);
  assert.equal(state.relay.host, relay.host);
  assert.equal(state.publicSlots, 5);
  assert.equal((await post("fault-start", relay, worker)).statusCode, 200);
  assert.equal((await post("fault-start", relay, worker)).statusCode, 200);
  assert.equal(state.publicSlots, 4);
  assert.equal((await post("relay-off", relay, worker)).statusCode, 200);
  assert.equal(state.relay, null);
  assert.equal((await post("finish", { id: state.job.id }, worker)).statusCode, 200);
  for (let left = 3; left >= 0; left--) {
    assert.equal((await post("public-start", {}, client)).statusCode, 202);
    assert.equal((await post("claim", {}, worker)).statusCode, 200);
    const next = { ...relay, id: state.job.id };
    assert.equal((await post("relay-on", next, worker)).statusCode, 200);
    assert.equal((await post("fault-start", next, worker)).statusCode, 200);
    assert.equal(state.publicSlots, left);
    assert.equal((await post("finish", next, worker)).statusCode, 200);
  }
  assert.equal((await post("public-start", {}, client)).statusCode, 409);
  assert.equal((await post("open-public", {}, client)).statusCode, 401);
  assert.equal((await post("open-public", {}, worker)).statusCode, 200);
  const view = { setHeader() {}, end(body) { this.data = JSON.parse(body); } };
  await api({ method: "GET" }, view);
  assert.deepEqual(view.data, { status: "ready", remaining: 5 });
  assert.equal((await post("public-start", {}, client)).statusCode, 202);
});

test("assessment waits for button signals, and route refresh preserves quota and the deadline", async () => {
  const started = 1787744000000;
  const end = started + 21 * 24 * 60 * 60_000;
  const wake = { host: "assessment.region.lhr.life", id: "a".repeat(16) };
  let state = { armedUntil: 0, issued: 0, job: null };
  let now = started;
  let reachable = false;
  const signals = [];
  const secret = "s".repeat(64);
  const api = createControl({
    secret, clock: () => now, load: async () => ({ state }),
    save: async next => { state = next; },
    readUpstream: async (_, path) => ({ status: 200, body: { id: Number(path.split("/").at(-1)) }, backend: "a" }),
    signal: async (endpoint, _, isProbe) => {
      signals.push([endpoint, isProbe]);
      return reachable;
    },
  });
  const worker = { authorization: "Bearer " + secret };
  const client = { origin: "https://dku-festival-review-2026.vercel.app" };
  async function run(body, headers) {
    const result = { setHeader() {}, end(raw) { this.data = JSON.parse(raw); } };
    await api({ method: body ? "POST" : "GET", body, headers }, result);
    return result;
  }

  const prepare = { op: "assessment", until: end, wake };
  assert.equal((await run(prepare, client)).statusCode, 401);
  assert.equal((await run({ ...prepare, wake: { ...wake, host: "example.org" } }, worker)).statusCode, 400);
  assert.equal((await run(prepare, worker)).statusCode, 503);
  reachable = true;
  assert.equal((await run(prepare, worker)).statusCode, 200);
  assert.deepEqual((await run()).data, { status: "ready", remaining: 5 });
  assert.deepEqual(signals.map(item => item[1]), [true, true]);
  assert.equal((await run({ op: "public-start" }, client)).statusCode, 202);
  assert.deepEqual(signals.at(-1), [wake, false]);
  const id = (await run({ op: "claim" }, worker)).data.id;
  const relay = { id, host: "demo.region.lhr.life", notice_id: 123 };
  await run({ ...relay, op: "relay-on" }, worker);
  assert.equal((await run({ id, op: "fault-start" }, worker)).statusCode, 200);
  await run({ id, op: "finish" }, worker);
  assert.equal(state.publicSlots, 4);
  now += 30 * 60_000;
  const moved = { ...wake, host: "moved.region.lhr.life" };
  assert.equal((await run({ ...prepare, wake: moved }, worker)).statusCode, 200);
  assert.deepEqual((await run()).data, { status: "ready", remaining: 4 });
  now += 66 * 60_000;
  assert.equal((await run()).data.status, "offline");
  now = end - 60_000;
  assert.equal((await run({ ...prepare, wake: moved }, worker)).statusCode, 200);
  now = end;
  assert.equal((await run()).data.status, "offline");
  assert.equal((await run({ op: "public-start" }, client)).statusCode, 503);
});

test("only the browser that started an isolated approval trial may approve its observed proposal", async () => {
  let now = 1787744000000;
  let state = { armedUntil: 0, job: null };
  const secret = "s".repeat(64);
  const api = createControl({ secret, clock: () => now, load: async () => ({ state }),
    save: async next => { state = next; }, signal: async () => true });
  const worker = { authorization: "Bearer " + secret };
  const client = { origin: "https://dku-festival-review-2026.vercel.app" };
  async function send(op, args, headers = client) {
    const res = { headers: {}, setHeader(k, v) { this.headers[k] = v; }, end(raw) { this.data = JSON.parse(raw); } };
    await api({ method: op ? "POST" : "GET", url: "/api/s1-control?scenario=approval", headers,
      body: op ? { op, ...args } : undefined }, res);
    return res;
  }
  assert.equal((await send("public-approval-start", {})).statusCode, 503);
  const window = { until: now + 86400000, wake: { host: "trial.lhr.life", id: "a".repeat(16) }, approval: true };
  assert.equal((await send("assessment", window, worker)).statusCode, 200);
  const start = await send("public-approval-start", {});
  assert.equal(start.statusCode, 202);
  const id = start.data.id;
  const cookie = start.headers["Set-Cookie"].split(";")[0];
  const owner = { ...client, cookie };
  assert.equal((await send("public-start", {})).statusCode, 409);
  assert.equal((await send("claim", {}, worker)).data.kind, "approval");
  const proposal_id = "b".repeat(32);
  assert.equal((await send("review-approve", { id, proposal_id }, owner)).statusCode, 409);
  assert.equal((await send("approval-fault", { id }, worker)).statusCode, 200);
  const at = new Date(now).toISOString();
  const routes = { live: [200], ready: [503,503,503], list: [503,503,503] };
  const evidence = { proposal_id, at, db: "exited", routes, matched: ["live", "ready", "list"] };
  assert.equal((await send("approval-evidence", { id, evidence }, worker)).statusCode, 200);
  assert.equal((await send(null, null, client)).data.trial.can_approve, false);
  assert.equal((await send(null, null, owner)).data.trial.can_approve, true);
  assert.equal((await send("review-approve", { id, proposal_id })).statusCode, 403);
  assert.equal((await send("review-approve", { id, proposal_id: "c".repeat(32) }, owner)).statusCode, 409);
  assert.equal((await send("review-approve", { id, proposal_id }, owner)).statusCode, 200);
  assert.equal((await send("review-approve", { id, proposal_id }, owner)).statusCode, 409);
  assert.equal((await send("approval-state", { id }, worker)).data.approved, true);
  const execution_id = "f".repeat(32);
  now += 2000;
  const db_started_at = new Date(now).toISOString();
  const step = { id, execution_id, db_started_at };
  assert.equal((await send("approval-progress", step)).statusCode, 401);
  assert.equal((await send("approval-progress", step, worker)).statusCode, 200);
  assert.equal((await send()).data.trial.db_started_at, db_started_at);
  now += 2000;
  const verified_at = new Date(now).toISOString();
  assert.equal((await send("approval-finish", { id, result: { phase: "complete",
    execution_id, starts: 1, live: 200, ready: 200, list: 200, detail: 200, verified_at, duplicate_starts: 0 } }, worker)).statusCode, 200);
  const finished = (await send()).data;
  assert.equal(finished.remaining, 4);
  assert.equal(finished.trial.result.starts, 1);
  assert.equal(finished.trial.result.verified_at, verified_at);
  assert.equal(finished.trial.result.duplicate_starts, 0);
  assert.equal(state.publicSlots, 5);
  assert.equal((await send("open-public", { scenario: "approval" }, client)).statusCode, 401);
  assert.equal((await send("open-public", { scenario: "approval" }, worker)).statusCode, 200);
  assert.equal((await send()).data.remaining, 5);
  assert.equal(state.publicSlots, 5);
});

test("S2 shares the execution lock and publishes only bounded measured results", async () => {
  const now = 1787744000000;
  let state = { armedUntil: 0, job: null };
  const secret = "s".repeat(64);
  const api = createControl({ secret, clock: () => now, load: async () => ({ state }),
    save: async next => { state = next; }, signal: async () => true });
  const worker = { authorization: "Bearer " + secret };
  const client = { origin: "https://dku-festival-review-2026.vercel.app" };
  async function send(op, fields, headers = client) {
    const res = { setHeader() {}, end(raw) { this.data = JSON.parse(raw); } };
    await api({ method: op ? "POST" : "GET", url: "/api/s1-control?scenario=growth", headers,
      body: op ? { op, ...fields } : undefined }, res);
    return res;
  }
  assert.equal((await send("public-growth-start", {})).statusCode, 503);
  await send("assessment", { until: now + 86400000, wake: { host: "trial.lhr.life", id: "a".repeat(16) }, growth: true }, worker);
  const started = await send("public-growth-start", {});
  assert.equal(started.statusCode, 202);
  const id = started.data.id;
  assert.equal((await send("public-start", {})).statusCode, 409);
  assert.equal((await send("public-approval-start", {})).statusCode, 409);
  assert.equal((await send("claim", {}, worker)).data.kind, "growth");
  assert.equal((await send("growth-stage", { id, index: 0 })).statusCode, 401);
  assert.equal((await send("growth-stage", { id, index: 1 }, worker)).statusCode, 409);
  for (let index = 0; index < 5; index++) {
    assert.equal((await send("growth-stage", { id, index }, worker)).statusCode, 200);
  }
  const stages = [2,5,10,20,2].map(target => ({
    target, sent: target * 15, ok: target * 15, actual: target, pc_p95: 42.9, vm_p95: 19.9,
    db_sessions: 9, matched: target * 15, cpu_peak: 48.2, mem_min: 890, stop: null, extra: "private field",
  }));
  assert.equal((await send("growth-finish", { id, result: { phase: "complete", cleaned: true, stages } }, worker)).statusCode, 200);
  const outcome = (await send()).data;
  assert.equal(outcome.remaining, 4);
  assert.equal(outcome.trial.stages[3].target, 20);
  assert.equal(outcome.trial.stages[3].extra, undefined);
  assert.equal(state.approvalSlots, 5);
  assert.equal(state.publicSlots, 5);
});

test("growth evidence is published by the assigned worker and stays bound to its run", async () => {
  const now = 1787744000000;
  const at = new Date(now - 1000).toISOString();
  const id = "a".repeat(16);
  const requestId = "5bea1791-7123-4fcc-b968-1f0463afd86b";
  const secret = "s".repeat(64);
  const worker = { authorization: "Bearer " + secret };
  const documents = new Map();
  let state = {
    job: { id, kind: "growth", stage: "running", lease: now + 60_000 },
    growthTrial: { id, phase: "measuring", started_at: at, index: 0 },
  };
  const api = createControl({
    secret, clock: () => now, load: async () => ({ state, etag: 1 }),
    save: async next => { state = next; },
    saveEvidence: async (key, data) => { documents.set(key, data); },
    loadEvidence: async key => documents.get(key),
  });
  async function request(method, url, body, headers = {}) {
    const res = { headers: {}, setHeader(key, value) { this.headers[key] = value; },
      end(raw) { this.data = JSON.parse(raw); } };
    await api({ method, url, body, headers }, res);
    return res;
  }
  const url = "/api/s1-control?scenario=growth";
  const evidenceUrl = url + "&evidence=" + id;
  const stage = { index: 0, target: 2, sent: 1, ok: 1, matched: 1, stop: "health_after", actual: 0.067,
    pc_p95: 3, vm_p95: 2, db_sessions: 1, cpu_peak: 10, mem_min: 100 };
  const sample = { started_at_utc: at, request_id: requestId, status: 200, client_ms: 3, error: null,
    body: "private-notice", ip: "internal-ip", vm_log: { request_id: requestId, timestamp: at, status_code: 200,
      duration_ms: 2, path: "/notices", authorization: "private-token" } };
  const finish = { op: "growth-finish", id, result: { phase: "partial", cleaned: true, stages: [stage],
    evidence: [{ index: 0, started_at_utc: at, window_s: 15, samples: [sample] }] } };
  assert.equal((await request("GET", evidenceUrl)).statusCode, 404);
  assert.equal((await request("POST", url, finish)).statusCode, 401);
  const wrong = structuredClone(finish);
  wrong.result.evidence[0].samples[0].vm_log.request_id = "16df06e0-e264-4b0b-8b25-ca23a6ff9c10";
  assert.equal((await request("POST", url, wrong, worker)).statusCode, 422);
  assert.equal((await request("POST", url, finish, worker)).statusCode, 200);
  const view = await request("GET", url);
  assert.equal(view.data.trial.has_evidence, true);
  assert.equal(view.data.trial.evidence, undefined);
  const evidence = await request("GET", evidenceUrl + "&download=1");
  assert.equal(evidence.statusCode, 200);
  assert.equal(evidence.headers["Content-Disposition"], 'attachment; filename="s2-' + id + '.json"');
  assert.equal(evidence.data.run_id, id);
  assert.equal(evidence.data.stages[0].samples[0].request_id, requestId);
  assert.equal(evidence.data.stages[0].samples[0].vm_log.request_id, requestId);
  assert.doesNotMatch(JSON.stringify(evidence.data), /private-notice|internal-ip|private-token/);
  state.growthTrial = { id: "b".repeat(16), phase: "preparing" };
  assert.equal((await request("GET", evidenceUrl)).data.run_id, id);
  assert.equal((await request("GET", url + "&evidence=" + state.growthTrial.id)).statusCode, 404);
});


test("extended S2 requires the 40 RPS stage, bounds its samples and retains a low-load fallback", async () => {
  const now = 1787744000000;
  const id = "a".repeat(16);
  const secret = "s".repeat(64);
  const worker = { authorization: "Bearer " + secret };
  const initial = {
    job: { id, kind: "growth", stage: "running", lease: now + 60000 },
    growthTrial: { id, phase: "preparing", started_at: new Date(now).toISOString(), index: -1 },
    growthSlots: 2,
  };
  let state = initial;
  const api = createControl({ secret, clock: () => now,
    load: async () => ({ state }), save: async next => { state = next; } });
  async function send(op, fields = {}) {
    const res = { setHeader() {}, end(raw) { this.data = JSON.parse(raw); } };
    await api({ method: op ? "POST" : "GET", url: "/api/s1-control?scenario=growth", headers: worker,
      body: op ? { op, id, ...fields } : undefined }, res);
    return res;
  }
  const targets = [2, 5, 10, 20, 40, 2];
  const rows = targets.map((target, index) => ({
    index, target, sent: target * 15, ok: target * 15, matched: target * 15, stop: null, actual: target,
    pc_p95: 4, vm_p95: 2, db_sessions: 1, cpu_peak: 25, mem_min: 1100,
  }));
  assert.equal((await send("growth-stage", { index: 0, profile: "arbitrary" })).statusCode, 409);
  assert.equal((await send("growth-stage", { index: 0, profile: "extended-40" })).statusCode, 200);
  assert.deepEqual((await send()).data.trial.targets, targets);
  for (const index of [1, 2, 3, 4, 5]) {
    assert.equal((await send("growth-stage", { index })).statusCode, 200);
  }
  const finish = stages => send("growth-finish", { result: { phase: "complete", stages, cleaned: true } });
  assert.equal((await finish(rows.filter(row => row.target !== 40))).statusCode, 422);
  const tooMany = rows.map(row => row.target === 40 ? { ...row, sent: 601 } : row);
  assert.equal((await finish(tooMany)).statusCode, 422);
  assert.equal((await finish(rows)).statusCode, 200);
  assert.equal((await send()).data.trial.stages[4].sent, 600);

  state = initial;
  assert.equal((await send("growth-stage", { index: 0, profile: "extended-40" })).statusCode, 200);
  assert.equal((await send("growth-stage", { index: 5 })).statusCode, 200);
  assert.equal((await send("growth-finish", { result: { phase: "partial",
    stages: [{...rows[0], stop: "repeated_ready_failure"}, rows[5]] } })).statusCode, 200);
});


test("festival S2 enforces both pool sizes and virtual user limits", async () => {
  const now = 1787744000000;
  const id = "a".repeat(16);
  const secret = "s".repeat(64);
  const worker = { authorization: "Bearer " + secret };
  const initial = {
    job: { id, kind: "growth", stage: "running", lease: now + 60000 },
    growthTrial: { id, phase: "preparing", started_at: new Date(now).toISOString(), index: -1 },
    growthSlots: 2,
  };
  let state = initial;
  const api = createControl({ secret, clock: () => now,
    load: async () => ({ state }), save: async next => { state = next; } });
  async function send(op, fields = {}) {
    const res = { setHeader() {}, end(raw) { this.data = JSON.parse(raw); } };
    await api({ method: op ? "POST" : "GET", url: "/api/s1-control?scenario=growth", headers: worker,
      body: op ? { op, id, ...fields } : undefined }, res);
    return res;
  }
  const targets = [2,5,10,20,2,2,5,10,20,40,2];
  const rows = targets.map((target, index) => ({
    index, target, sent: target * 15, ok: target * 15, matched: target * 15, stop: null, actual: target,
    pc_p95: 4, vm_p95: 2, db_sessions: 1, cpu_peak: 25, mem_min: 1100,
    visitors: target * 5, pool_size: index < 5 ? 0 : 4, notice_count: 6,
  }));
  for (const index of targets.keys()) {
    const fields = index === 0 ? {index,profile:"festival-pair"} : {index};
    assert.equal((await send("growth-stage", fields)).statusCode, 200);
  }
  const finish = stages => send("growth-finish", { result: { phase:"complete", stages, cleaned:true } });
  assert.equal((await finish(rows.slice(5))).statusCode, 422);
  assert.equal((await finish([{...rows[0], visitors:11},...rows.slice(1)])).statusCode, 422);
  assert.equal((await finish([{...rows[0], pool_size:4},...rows.slice(1)])).statusCode, 422);
  assert.equal((await finish(rows)).statusCode, 200);
  assert.equal((await send()).data.trial.stages[8].visitors,100);
});
