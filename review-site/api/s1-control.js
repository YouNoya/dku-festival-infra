const { createHash, createHmac, randomBytes, timingSafeEqual } = require("node:crypto");
const { readTrial, validRelayHost } = require("../lib/s1-relay.js");

const PATH = "review/s1-control.json";
const ORIGIN = "https://dku-festival-review-2026.vercel.app";
const MAX_WINDOW = 2 * 60 * 60_000;
const MAX_ASSESSMENT = 32 * 24 * 60 * 60_000;
const WAKE_LEASE = 65 * 60_000;
const START_DEADLINE = 45_000;
const MIN_WINDOW = 20_000;
const RUN_DEADLINE = 8 * 60_000;
const REVIEWER_RUNS = 10;
const APPROVAL_RUNS = 10;
const NEW_STATE = { armedUntil: 0, issued: 0, publicSlots: 0, liveCapable: false, job: null, relay: null };

function matches(value, expected) {
  if (typeof value !== "string") return false;
  const left = Buffer.from(value);
  const right = Buffer.from(expected);
  return left.length === right.length && timingSafeEqual(left, right);
}

function signature(secret, claims) {
  return createHmac("sha256", secret).update("notice-s1-link:" + claims).digest("hex");
}

function authenticateTicket(ticket, secret, now) {
  const match = /^(\d{13})\.(\d{13})\.([0-9a-f]{16})\.([0-9a-f]{64})$/.exec(ticket ?? "");
  if (!match) return null;
  const [, issued, expires, nonce, mac] = match;
  if (+issued > now + 5000 || +expires <= now || +expires - +issued > MAX_WINDOW) return null;
  return matches(mac, signature(secret, [issued, expires, nonce].join("."))) ? +issued : null;
}

function respond(res, code, body) {
  res.statusCode = code;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Cache-Control", "no-store");
  res.end(JSON.stringify(body));
}

function bodyOf(req) {
  const body = req.body;
  if (typeof body === "string" || Buffer.isBuffer(body)) return JSON.parse(body);
  return body;
}

async function read() {
  const { get } = require("@vercel/blob");
  // The conditional write must use the storage ETag for the uncompressed representation.
  const item = await get(PATH, { access: "private", useCache: false, headers: { "Accept-Encoding": "identity" } });
  if (item === null) return { state: NEW_STATE, etag: null };
  if (item.statusCode !== 200 || !item.stream || !item.blob.etag) throw new Error("Read failed");
  return { state: await new Response(item.stream).json(), etag: item.blob.etag };
}

async function write(state, etag) {
  const { put } = require("@vercel/blob");
  await put(PATH, JSON.stringify(state), {
    access: "private", contentType: "application/json", addRandomSuffix: false,
    allowOverwrite: Boolean(etag), ...(etag ? { ifMatch: etag } : {}),
  });
}

function windowOpen(state, now) {
  return state.liveCapable && state.accountingVersion === 2 && state.armedUntil > now + MIN_WINDOW
    && (!state.wake || state.wakeValidUntil > now);
}

async function signalWorker(wake, secret, probe) {
  const mac = createHmac("sha256", secret).update("notice-s1-wake:" + wake.id).digest("hex");
  const reply = await fetch("https://" + wake.host + (probe ? "/probe" : "/wake"), {
    method: "POST", redirect: "error", cache: "no-store", signal: AbortSignal.timeout(4200),
    headers: { Authorization: "Bearer " + mac },
  });
  return reply.status === 204 && reply.headers.get("x-trial-response") === wake.id;
}

function publicStatus(state, now) {
  if (state.job?.lease > now) return "busy";
  if (!windowOpen(state, now)) return "offline";
  if (state.retryAfter > now) return "cooldown";
  return state.publicSlots > 0 ? "ready" : "used";
}

const APPROVAL_COOKIE = "__Host-notice-s1-review";
const APPROVAL_WAIT = 85_000;
const validProposal = value => typeof value === "string" && /^[0-9a-f]{32}$/.test(value);
const visitorDigest = value => createHash("sha256").update(value).digest("hex");

function ownsApproval(headers, trial) {
  if (typeof headers.cookie !== "string" || !trial) return false;
  const raw = headers.cookie.split(";").map(part => part.trim()).find(part => part.startsWith(APPROVAL_COOKIE + "="));
  const value = raw?.slice(APPROVAL_COOKIE.length + 1);
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value)
    && matches(visitorDigest(value), trial.visitorHash);
}

function approvalView(state, headers, now) {
  let status = publicStatus({ ...state, publicSlots: state.approvalSlots }, now);
  if (!state.approvalEnabled) status = "offline";
  if (status === "ready" && !(state.approvalSlots > 0)) status = "used";
  const trial = state.approvalTrial;
  if (!trial) return { status, remaining: state.approvalSlots ?? 0, trial: null };
  const owned = ownsApproval(headers, trial);
  const active = state.job?.id === trial.id && state.job.lease > now;
  return { status, remaining: state.approvalSlots ?? 0, trial: {
    id: trial.id, phase: active || trial.result ? trial.phase : "expired", started_at: trial.started_at,
    evidence: trial.evidence ?? null, result: trial.result ?? null, approved_at: trial.approved_at ?? null,
    db_requested_at: trial.db_requested_at ?? null, db_started_at: trial.db_started_at ?? null, owned,
    decision_channel: trial.decision_channel ?? null, rejected_at: trial.rejected_at ?? null,
    visitor_route: activeRelay(state, now)?.kind === "approval",
    approve_until: trial.approve_until ?? null,
    can_approve: active && owned && trial.phase === "awaiting" && trial.approve_until > now,
  }};
}

function recordedTime(value, floor, ceiling) {
  if (typeof value !== "string" || !value.includes("T")) return null;
  const epoch = Date.parse(value);
  return Number.isFinite(epoch) && floor <= epoch && epoch <= ceiling ? new Date(epoch).toISOString() : null;
}

function approvalEvidence(value, now) {
  if (!value || !validProposal(value.proposal_id) || value.db !== "exited"
      || !Number.isFinite(Date.parse(value.at)) || Math.abs(Date.parse(value.at) - now) > 30_000) return null;
  const routes = {};
  for (const [name, code, count] of [["live", 200, 1], ["ready", 503, 3], ["list", 503, 3]]) {
    const rows = value.routes?.[name];
    if (!Array.isArray(rows) || rows.length !== count || rows.some(status => status !== code)) return null;
    routes[name] = rows;
  }
  const matched = ["live", "ready", "list"].filter(name => Array.isArray(value.matched) && value.matched.includes(name));
  const confirmed = Date.parse(value.at);
  const first_503_at = recordedTime(value.first_503_at, confirmed - 30_000, confirmed);
  const proposal_at = recordedTime(value.proposal_at, confirmed, now + 5000);
  return { proposal_id: value.proposal_id, at: value.at, db: "exited", routes, matched,
    ...(first_503_at && { first_503_at }), ...(proposal_at && { proposal_at }) };
}

const GROWTH_TARGETS = [2, 5, 10, 20, 2];
const GROWTH_TARGETS_EXTENDED = [2, 5, 10, 20, 40, 2];
const FESTIVAL_PAIR = [...GROWTH_TARGETS, ...GROWTH_TARGETS_EXTENDED];
const growthTargets = profile => profile === "festival-pair" ? FESTIVAL_PAIR : profile === "extended-40" ? GROWTH_TARGETS_EXTENDED : GROWTH_TARGETS;
const GROWTH_SECONDS = 15;
const GROWTH_STOPS = new Set(["health_before", "health_after", "repeated_ready_failure", "timeout_or_5xx_limit"]);

const GROWTH_RUN_ID = /^[a-f0-9]{16}$/;
const REQUEST_ID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const GROWTH_PATH = "review/s2-evidence/";
const isHttpStatus = value => Number.isInteger(value) && value >= 100 && value <= 599;
const isDuration = value => Number.isFinite(value) && value >= 0;

async function readGrowthEvidence(id) {
  const { get } = require("@vercel/blob");
  const item = await get(GROWTH_PATH + id + ".json", { access: "private" });
  if (item === null) return null;
  if (item.statusCode !== 200 || !item.stream) throw new Error("Evidence read failed");
  return new Response(item.stream).json();
}

async function writeGrowthEvidence(id, evidence) {
  const { put } = require("@vercel/blob");
  await put(GROWTH_PATH + id + ".json", JSON.stringify(evidence), {
    access: "private", contentType: "application/json", addRandomSuffix: false, allowOverwrite: true,
  });
}

function growthEvidence(id, trial, phase, stages, evidence, now) {
  if (!Array.isArray(evidence) || evidence.length !== stages.length || stages.length === 0) return null;
  const readTime = value => recordedTime(value, Date.parse(trial.started_at) - 30_000, now + 30_000);
  const result = [];
  for (const [position, stage] of stages.entries()) {
    const measurements = evidence[position];
    if (measurements?.index !== stage.index || !Array.isArray(measurements.samples)
        || measurements.samples.length !== stage.sent || !isDuration(measurements.window_s)
        || measurements.window_s > 60) return null;
    const started_at_utc = readTime(measurements.started_at_utc);
    if (!started_at_utc && stage.sent) return null;
    const samples = [];
    const slots = new Set();
    const visitors = new Set();
    const ids = new Set();
    let successes = 0;
    let matches = 0;
    for (const row of measurements.samples) {
      const started = readTime(row?.started_at_utc);
      if (!started || !isDuration(row.client_ms) || (row.status !== null && !isHttpStatus(row.status))
          || ![null, "timeout", "request_error"].includes(row.error)
          || (row.request_id !== null && (typeof row.request_id !== "string" || !REQUEST_ID.test(row.request_id)
            || ids.has(row.request_id)))) return null;
      if (row.request_id) ids.add(row.request_id);
      const vm = row.vm_log;
      let vm_log = null;
      if (vm != null) {
        const timestamp = readTime(vm.timestamp);
        if (!row.request_id || vm.request_id !== row.request_id || !timestamp || vm.path !== "/notices"
            || !isHttpStatus(vm.status_code) || vm.status_code !== row.status || !isDuration(vm.duration_ms)) return null;
        vm_log = { request_id: vm.request_id, timestamp, path: "/notices", status_code: vm.status_code,
          duration_ms: vm.duration_ms };
      }
      if (row.status === 200 && row.error === null) {
        successes++;
        if (vm_log) matches++;
      }
      const extra = {};
      if (trial.profile === "festival-pair") {
        if (!Number.isInteger(row.slot) || row.slot < 0 || row.slot >= stage.target * GROWTH_SECONDS
            || slots.has(row.slot) || row.visitor !== 1 + row.slot % (5 * stage.target)
            || (row.response_bytes !== null && (!Number.isSafeInteger(row.response_bytes) || row.response_bytes < 0))) return null;
        slots.add(row.slot);
        visitors.add(row.visitor);
        Object.assign(extra, { slot: row.slot, visitor: row.visitor, response_bytes: row.response_bytes });
      }
      samples.push({ ...extra, started_at_utc: started, status: row.status, request_id: row.request_id,
        client_ms: row.client_ms, error: row.error, vm_log });
    }
    if (trial.profile === "festival-pair" && visitors.size !== stage.visitors) return null;
    if (successes !== stage.ok || matches !== stage.matched) return null;
    result.push({ ...stage, started_at_utc, window_s: measurements.window_s, samples });
  }
  return { schema_version: 1, run_id: id, phase, started_at_utc: trial.started_at,
    measurement_path: "solid-cloud-isolated-vm-loopback", method: "GET", path: "/notices?page=1&page_size=20",
    ...(trial.policy && { policy: trial.policy, switched_at: trial.switched_at ?? null }),
    percentile_method: "nearest-rank", stages: result };
}

function growthView(state, now) {
  let status = publicStatus({ ...state, publicSlots: state.growthSlots }, now);
  if (!state.growthEnabled) status = "offline";
  const trial = state.growthTrial;
  const active = trial && state.job?.id === trial.id && state.job.lease > now;
  return { status, remaining: state.growthSlots ?? 0, trial: trial ? {
    ...trial, visitor_route: activeRelay(state, now)?.kind === "growth", targets: growthTargets(trial.profile), phase: active || trial.stages ? trial.phase : "expired",
  } : null };
}

function growthRows(rows, targets, noticeCount = 6) {
  if (!Array.isArray(rows) || rows.length > targets.length) return null;
  let prior = -1;
  const result = [];
  for (const row of rows) {
    const index = row?.index ?? prior + 1;
    if (!Number.isInteger(index) || index <= prior || index >= targets.length || targets[index] !== row?.target
        || !Number.isInteger(row.sent) || row.sent < 0 || row.sent > row.target * GROWTH_SECONDS
        || !Number.isInteger(row.ok) || row.ok < 0 || row.ok > row.sent
        || !Number.isInteger(row.matched) || row.matched < 0 || row.matched > row.ok) return null;
    if (row.stop != null && !GROWTH_STOPS.has(row.stop)) return null;
    const metrics = {};
    for (const key of ["actual", "pc_p95", "vm_p95", "db_sessions", "cpu_peak", "mem_min"]) {
      const value = row[key];
      if (value !== null && (!Number.isFinite(value) || value < 0)) return null;
      metrics[key] = value;
    }
    if (targets === FESTIVAL_PAIR) {
      if (!Number.isInteger(row.visitors) || row.visitors < 0 || row.visitors > Math.min(row.sent, row.target * 5)
          || row.pool_size !== (index < 5 ? 0 : 4) || row.notice_count !== noticeCount) return null;
      Object.assign(metrics, { visitors: row.visitors, pool_size: row.pool_size, notice_count: row.notice_count });
    }
    result.push({ index, target: row.target, sent: row.sent, ok: row.ok, matched: row.matched, stop: row.stop ?? null, ...metrics });
    prior = index;
  }
  return result;
}

async function trialIsBusy() {
  const { state } = await read();
  return state.job?.lease > Date.now();
}

function activeRelay({ job, relay, approvalTrial, growthTrial }, now) {
  if (job?.stage !== "running" || !(job.lease > now) || relay?.id !== job.id) return null;
  if (job.kind === "approval") {
    return relay.kind === "approval" && relay.until > now && approvalTrial?.id === job.id ? relay : null;
  }
  if (job.kind === "growth") {
    return relay.kind === "growth" && relay.until > now && growthTrial?.id === job.id ? relay : null;
  }
  return !job.kind && !relay.kind ? relay : null;
}

async function readActiveRelay() {
  return activeRelay((await read()).state, Date.now());
}

function createControl({ secret, load = read, save = write, clock = Date.now, readUpstream = readTrial, signal = signalWorker,
  loadEvidence = readGrowthEvidence, saveEvidence = writeGrowthEvidence }) {
  return async (req, res) => {
    if (req.method !== "POST" && req.method !== "GET") {
      res.setHeader("Allow", "GET, POST");
      return respond(res, 405, { error: "method" });
    }
    if (typeof secret !== "string" || secret.length < 32) return respond(res, 503, { error: "offline" });
    const now = clock();
    if (req.method === "GET") {
      try {
        const query = new URL(req.url ?? "/", ORIGIN).searchParams;
        const scenario = query.get("scenario");
        if (scenario === "growth" && query.has("evidence")) {
          const id = query.get("evidence");
          if (!GROWTH_RUN_ID.test(id)) return respond(res, 400, { error: "run" });
          const evidence = await loadEvidence(id);
          if (evidence?.run_id !== id) return respond(res, 404, { error: "evidence" });
          if (query.get("download") === "1") {
            res.setHeader("Content-Disposition", 'attachment; filename="s2-' + id + '.json"');
          }
          return respond(res, 200, evidence);
        }
        const { state } = await load();
        if (scenario === "visitor") return respond(res, 200, { s1: activeRelay(state, now)?.kind === "approval", s2: activeRelay(state, now)?.kind === "growth" });
        if (scenario === "approval") return respond(res, 200, approvalView(state, req.headers ?? {}, now));
        if (scenario === "growth") return respond(res, 200, growthView(state, now));
        return respond(res, 200, { status: publicStatus(state, now), remaining: state.publicSlots ?? 0 });
      } catch {
        return respond(res, 503, { error: "offline" });
      }
    }
    let body;
    try {
      body = bodyOf(req);
    } catch {
      return respond(res, 400, { error: "body" });
    }
    if (!body || typeof body.op !== "string") return respond(res, 400, { error: "body" });
    let issued;
    let approvalCookie;
    if (body.op === "start") {
      issued = req.headers.origin === ORIGIN ? authenticateTicket(body.ticket, secret, now) : null;
      if (issued === null) return respond(res, 401, { error: "ticket" });
    } else if (["public-start", "public-approval-start", "public-growth-start", "review-approve"].includes(body.op)) {
      if (req.headers.origin !== ORIGIN) return respond(res, 403, { error: "origin" });
    } else if (body.op === "slack-decision") {
      if (!GROWTH_RUN_ID.test(body.id) || !validProposal(body.proposal_id)
          || !["approved", "rejected"].includes(body.decision)) return respond(res, 400, { error: "decision" });
      // The receiver only has the domain-separated key, never the worker credential.
      const key = createHmac("sha256", secret).update("public-s1-slack-v1").digest();
      const mac = createHmac("sha256", key).update([body.id, body.proposal_id, body.decision].join(":")).digest("hex");
      if (!matches(req.headers.authorization, "Bearer " + mac)) return respond(res, 401, { error: "slack" });
    } else if (!matches(req.headers.authorization, "Bearer " + secret)) {
      return respond(res, 401, { error: "worker" });
    }
    let operationStage = "state_read";
    try {
      const { state, etag } = await load();
      operationStage = "state_update";
      const running = state.job?.lease > now;
      const next = { ...state };
      const currentTrial = state.approvalTrial;
      const approvalRun = running && state.job.kind === "approval" && currentTrial?.id === state.job.id;
      const growthTrial = state.growthTrial;
      const growthRun = running && state.job.kind === "growth" && growthTrial?.id === state.job.id;
      const separateTrial = approvalRun || growthRun;
      switch (body.op) {
        case "assessment": {
          if (!validRelayHost(body.wake?.host) || !/^[0-9a-f]{16}$/.test(body.wake?.id ?? "")
              || !Number.isSafeInteger(body.until) || body.until <= now || body.until - now > MAX_ASSESSMENT) {
            return respond(res, 400, { error: "window" });
          }
          const wake = { host: body.wake.host, id: body.wake.id };
          const continuing = Boolean(state.wake) && body.until === state.armedUntil;
          if (running && !continuing) return respond(res, 409, { error: "busy" });
          if (!await signal(wake, secret, true)) return respond(res, 503, { error: "offline" });
          next.armedUntil = body.until;
          next.liveCapable = true;
          next.accountingVersion = 2;
          next.wake = wake;
          next.wakeValidUntil = now + WAKE_LEASE;
          next.approvalEnabled = body.approval === true;
          if (!continuing || state.approvalSlots === undefined) next.approvalSlots = APPROVAL_RUNS;
          next.growthEnabled = body.growth === true;
          if (!continuing || state.growthSlots === undefined) next.growthSlots = REVIEWER_RUNS;
          if (!continuing) {
            next.publicSlots = REVIEWER_RUNS;
            next.retryAfter = 0;
            next.relay = null;
          }
          break;
        }
        case "arm":
          if (!Number.isSafeInteger(body.until) || body.until <= now || body.until - now > MAX_WINDOW) {
            return respond(res, 400, { error: "window" });
          }
          if (running) return respond(res, 409, { error: "busy" });
          next.armedUntil = body.until;
          next.liveCapable = body.live === true && body.accounting === true;
          next.accountingVersion = next.liveCapable ? 2 : 0;
          next.retryAfter = 0;
          next.publicSlots = next.liveCapable ? REVIEWER_RUNS : 0;
          next.relay = null;
          next.wake = null;
          next.wakeValidUntil = 0;
          next.approvalEnabled = false;
          next.growthEnabled = false;
          break;
        case "open-public":
          if (running) return respond(res, 409, { error: "busy" });
          if (!windowOpen(state, now)) return respond(res, 503, { error: "offline" });
          if (body.scenario === "approval") {
            if (!state.approvalEnabled) return respond(res, 503, { error: "offline" });
            next.approvalSlots = APPROVAL_RUNS;
          } else if (body.scenario === "growth") {
            if (!state.growthEnabled) return respond(res, 503, { error: "offline", stage: "growth_worker" });
            next.growthSlots = REVIEWER_RUNS;
          } else {
            next.publicSlots = REVIEWER_RUNS;
            next.retryAfter = 0;
          }
          break;
        case "public-growth-start": {
          if (running) return respond(res, 409, { error: "busy" });
          if (!windowOpen(state, now)) return respond(res, 503, { error: "offline", stage: "window" });
          if (!state.growthEnabled) return respond(res, 503, { error: "offline", stage: "growth_worker" });
          if (!(state.growthSlots > 0)) return respond(res, 409, { error: "used" });
          const id = randomBytes(8).toString("hex");
          next.job = { id, kind: "growth", stage: "queued", lease: now + START_DEADLINE };
          next.growthTrial = { id, phase: "preparing", started_at: new Date(now).toISOString(), index: -1 };
          next.relay = null;
          break;
        }
        case "growth-on":
        case "growth-reconnect": {
          const renewal = body.op === "growth-reconnect";
          if (!growthRun || state.job.stage !== "running" || body.id !== growthTrial.id ||
              (!renewal && (growthTrial.phase !== "preparing" || !(state.growthSlots > 0)))) {
            return respond(res, 409, { error: "run" });
          }
          if (renewal && (state.relay?.kind !== "growth" || state.relay.id !== body.id ||
              body.notice_id !== state.relay.notice || growthTrial.notice_count !== body.count ||
              ![0,4].includes(body.pool_size) || (body.pool_size === 4 && !growthTrial.policy?.triggered) ||
              (body.pool_size === 0 && growthTrial.switched_at))) {
            return respond(res, 409, { error: "route" });
          }
          if (!validRelayHost(body.host) || !Number.isSafeInteger(body.notice_id) || body.notice_id <= 0 ||
              !Number.isInteger(body.count) || body.count < 1 || body.count > 100) return respond(res, 422, { error: "relay" });
          const candidate = { host: body.host, id: body.id, kind: "growth", notice: body.notice_id };
          const check = await readUpstream(candidate, "/notices/" + body.notice_id, secret);
          if (check.status !== 200 || check.body?.id !== body.notice_id || check.backend !== (renewal && body.pool_size === 4 ? "s2-4" : "s2-0")) {
            return respond(res, 503, { error: "source" });
          }
          next.relay = { ...candidate, ...(renewal && { target: state.relay.target ?? null }), until: clock() + 65000 };
          next.growthTrial = { ...growthTrial, notice_count: body.count,
            ...(renewal && body.host !== state.relay.host && { reconnects: (growthTrial.reconnects ?? 0) + 1 }) };
          break;
        }
        case "growth-policy": {
          if (!growthRun || body.id !== growthTrial.id || state.job.stage !== "running" ||
              !activeRelay(state, now) || growthTrial.index !== 4 || growthTrial.policy ||
              body.observation?.index !== 3) return respond(res, 409, { error: "run" });
          const row = growthRows([body.observation], FESTIVAL_PAIR, growthTrial.notice_count)?.[0];
          if (!row) return respond(res, 422, { error: "observation" });
          const triggered = !row.stop && row.actual >= 19 && row.sent >= 285 && row.ok >= row.sent * .99 &&
            row.matched === row.ok && row.vm_p95 != null && row.db_sessions != null && row.db_sessions >= row.ok * .8;
          if (triggered !== body.triggered) return respond(res, 422, { error: "policy" });
          next.growthTrial = { ...growthTrial, policy: { triggered, observed: row, decided_at: new Date(now).toISOString() } };
          next.relay = { ...state.relay, target: null, until: now + 65000 };
          break;
        }
        case "growth-switched": {
          if (!growthRun || state.job.stage !== "running" || body.id !== growthTrial.id || !activeRelay(state, now) ||
              !growthTrial.policy?.triggered || (growthTrial.switched_at && body.retry !== true) || state.relay.notice !== body.notice_id) {
            return respond(res, 409, { error: "run" });
          }
          const check = await readUpstream(state.relay, "/notices/" + body.notice_id, secret);
          if (check.status !== 200 || check.body?.id !== body.notice_id || check.backend !== "s2-4") {
            return respond(res, 503, { error: "source" });
          }
          next.growthTrial = { ...growthTrial, switched_at: growthTrial.switched_at ?? new Date(clock()).toISOString() };
          break;
        }
        case "growth-off":
          if (!growthRun || state.job.stage !== "running" || body.id !== growthTrial.id) return respond(res, 409, { error: "run" });
          next.relay = null;
          break;
        case "growth-stage": {
          if (body.profile !== undefined && (body.index !== 0 || !["extended-40", "festival-pair"].includes(body.profile))) {
            return respond(res, 409, { error: "profile" });
          }
          const profile = body.profile ?? growthTrial?.profile;
          const targets = growthTargets(profile);
          const last = targets.length - 1;
          if (!growthRun || body.id !== growthTrial.id || state.job.stage !== "running"
              || !Number.isInteger(body.index) || !targets[body.index]
              || !(body.index === growthTrial.index + 1 || (growthTrial.index >= 0 && (body.index === last || (profile === "festival-pair" && body.index === 4)) && growthTrial.index < body.index))) {
            return respond(res, 409, { error: "stage" });
          }
          if (growthTrial.notice_count) {
            if (!activeRelay(state, now) || profile !== "festival-pair" || (body.index >= 5 && !growthTrial.switched_at)) {
              return respond(res, 409, { error: "route" });
            }
            next.relay = { ...state.relay, target: targets[body.index], until: now + 65000 };
          }
          if (body.index === 0) {
            if (!(state.growthSlots > 0)) return respond(res, 409, { error: "used" });
            next.growthSlots -= 1;
          }
          next.growthTrial = { ...growthTrial, phase: "measuring", index: body.index, ...(profile ? { profile } : {}) };
          break;
        }
        case "growth-finish": {
          if (!growthRun || body.id !== growthTrial.id || state.job.stage !== "running") {
            return respond(res, 409, { error: "run" });
          }
          const result = body.result;
          if (!result || !["complete", "partial", "failed"].includes(result.phase)) return respond(res, 422, { error: "result" });
          const targets = growthTargets(growthTrial.profile);
          const stages = growthRows(result.stages, targets, growthTrial.notice_count);
          if (growthTrial.notice_count && result.phase === "complete" && (!growthTrial.switched_at ||
              JSON.stringify(stages?.[3]) !== JSON.stringify(growthTrial.policy?.observed))) {
            return respond(res, 422, { error: "policy" });
          }
          next.relay = null;
          if (!stages || (result.phase === "complete" && (stages.length !== targets.length
              || growthTrial.index !== targets.length - 1 || stages.some(stage => stage.stop)))) return respond(res, 422, { error: "result" });
          let has_evidence = false;
          if (result.evidence != null) {
            const proof = growthEvidence(body.id, growthTrial, result.phase, stages, result.evidence, now);
            if (!proof) return respond(res, 422, { error: "evidence" });
            try {
              await saveEvidence(body.id, proof);
              has_evidence = true;
            } catch (error) {
              console.error("Growth evidence unavailable", error.name);
            }
          }
          next.growthTrial = { ...growthTrial, phase: result.phase, stages, cleaned: result.cleaned === true, has_evidence };
          next.job = { ...state.job, stage: "finished", lease: 0 };
          break;
        }
        case "public-approval-start": {
          if (running) return respond(res, 409, { error: "busy" });
          if (!windowOpen(state, now) || !state.approvalEnabled) return respond(res, 503, { error: "offline" });
          if (!(state.approvalSlots > 0)) return respond(res, 409, { error: "used" });
          const id = randomBytes(8).toString("hex");
          const visitor = randomBytes(32).toString("hex");
          next.job = { id, kind: "approval", stage: "queued", lease: now + START_DEADLINE };
          next.approvalTrial = { id, visitorHash: visitorDigest(visitor), phase: "preparing", started_at: new Date(now).toISOString() };
          next.relay = null;
          approvalCookie = APPROVAL_COOKIE + "=" + visitor + "; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=1800";
          break;
        }
        case "slack-decision":
        case "review-approve": {
          const slack = body.op === "slack-decision";
          if (!slack && !ownsApproval(req.headers, currentTrial)) return respond(res, 403, { error: "browser" });
          const decided = clock();
          if (!approvalRun || state.job.stage !== "running" || state.job.lease <= decided
              || body.id !== currentTrial.id || currentTrial.phase !== "awaiting"
              || !(currentTrial.approve_until > decided) || body.proposal_id !== currentTrial.evidence.proposal_id) {
            return respond(res, 409, { error: "proposal" });
          }
          // Both paths commit via the same conditional ETag write below.
          const at = new Date(decided).toISOString();
          next.approvalTrial = { ...currentTrial, decision_channel: slack ? "slack" : "web",
            ...(slack && body.decision === "rejected" ? { phase: "rejected", rejected_at: at }
              : { phase: "approved", approved_at: at }) };
          break;
        }
        case "approval-on": {
          if (!approvalRun || state.job.stage !== "running" || body.id !== currentTrial.id ||
              currentTrial.phase !== "preparing" || !(state.approvalSlots > 0)) {
            return respond(res, 409, { error: "run" });
          }
          if (!validRelayHost(body.host) || !Number.isSafeInteger(body.notice_id) || body.notice_id <= 0) {
            return respond(res, 422, { error: "relay" });
          }
          const candidate = { host: body.host, id: body.id, kind: "approval" };
          const check = await readUpstream(candidate, "/notices/" + body.notice_id, secret);
          if (check.status !== 200 || check.body?.id !== body.notice_id) {
            return respond(res, 503, { error: "relay" });
          }
          next.relay = { ...candidate, until: clock() + 35_000 };
          break;
        }
        case "approval-off":
          if (!approvalRun || state.job.stage !== "running" || body.id !== currentTrial.id) {
            return respond(res, 409, { error: "run" });
          }
          next.relay = null;
          break;
        case "approval-fault":
          if (!approvalRun || state.job.stage !== "running" || body.id !== currentTrial.id
              || currentTrial.phase !== "preparing" || !(state.approvalSlots > 0) || !activeRelay(state, now)) {
            return respond(res, 409, { error: "preflight" });
          }
          // Independent of the worker's longer job lease, even if the VM disappears.
          next.relay = { ...state.relay, until: now + 140_000 };
          next.approvalTrial = { ...currentTrial, phase: "observing" };
          next.approvalSlots -= 1;
          break;
        case "approval-evidence": {
          if (!approvalRun || state.job.stage !== "running" || body.id !== currentTrial.id
              || currentTrial.phase !== "observing") return respond(res, 409, { error: "run" });
          const evidence = approvalEvidence(body.evidence, now);
          if (!evidence) return respond(res, 422, { error: "evidence" });
          next.approvalTrial = { ...currentTrial, phase: "awaiting", evidence, approve_until: now + APPROVAL_WAIT };
          break;
        }
        case "approval-state":
          if (!approvalRun || state.job.stage !== "running" || body.id !== currentTrial.id) {
            return respond(res, 409, { error: "run" });
          }
          return respond(res, 200, { approved: currentTrial.phase === "approved", rejected: currentTrial.phase === "rejected",
            channel: currentTrial.decision_channel,
            proposal_id: currentTrial.evidence?.proposal_id ?? null });
        case "approval-progress": {
          if (!approvalRun || state.job.stage !== "running" || body.id !== currentTrial.id
              || currentTrial.phase !== "approved" || !validProposal(body.execution_id)) {
            return respond(res, 409, { error: "run" });
          }
          const at = recordedTime(body.db_started_at, Date.parse(currentTrial.approved_at) - 5000, now + 5000);
          const requested = recordedTime(body.db_requested_at, Date.parse(currentTrial.approved_at) - 5000, Date.parse(at));
          if (!at || (body.db_requested_at != null && !requested)) return respond(res, 422, { error: "time" });
          if (currentTrial.db_started_at) {
            return respond(res, currentTrial.progress_execution_id === body.execution_id ? 200 : 409, { id: currentTrial.id });
          }
          next.approvalTrial = { ...currentTrial, ...(requested && { db_requested_at: requested }), db_started_at: at, progress_execution_id: body.execution_id };
          break;
        }
        case "approval-time-backfill": {
          if (!currentTrial || currentTrial.id !== body.id || currentTrial.phase !== "complete"
              || currentTrial.result?.execution_id !== body.execution_id) return respond(res, 409, { error: "run" });
          const at = recordedTime(body.db_started_at, Date.parse(currentTrial.approved_at) - 5000, now);
          const verified = recordedTime(body.verified_at, Date.parse(at), now);
          if (!at || !verified) return respond(res, 422, { error: "time" });
          if (currentTrial.db_started_at && currentTrial.result.verified_at) return respond(res, 200, { id: currentTrial.id });
          next.approvalTrial = { ...currentTrial, db_started_at: currentTrial.db_started_at ?? at,
            result: { ...currentTrial.result, verified_at: currentTrial.result.verified_at ?? verified,
              ...(body.duplicate_starts === 0 && { duplicate_starts: 0 }) } };
          break;
        }
        case "approval-finish": {
          if (!approvalRun || state.job.stage !== "running" || body.id !== currentTrial.id) {
            return respond(res, 409, { error: "run" });
          }
          const input = body.result;
          if (!input || !["complete", "expired", "failed", "rejected"].includes(input.phase)
              || (input.phase === "rejected" && currentTrial.phase !== "rejected")) {
            return respond(res, 422, { error: "result" });
          }
          const result = { cleaned: input.cleaned === true };
          if (input.phase === "complete") {
            if (currentTrial.phase !== "approved" || !validProposal(input.execution_id) || input.starts !== 1
                || !["live", "ready", "list", "detail"].every(name => input[name] === 200)) {
              return respond(res, 422, { error: "result" });
            }
            if (currentTrial.progress_execution_id && currentTrial.progress_execution_id !== input.execution_id) {
              return respond(res, 409, { error: "execution" });
            }
            const earliest = Date.parse(currentTrial.approved_at) - 5000;
            const started = currentTrial.db_started_at ?? recordedTime(input.db_started_at, earliest, now + 5000);
            const verified = recordedTime(input.verified_at, started ? Date.parse(started) : earliest, now + 5000);
            Object.assign(result, { execution_id: input.execution_id, starts: 1, live: 200, ready: 200, list: 200, detail: 200,
              ...(typeof input.visitor_verified === "boolean" && { visitor_verified: input.visitor_verified }),
              ...(input.consecutive === 3 && { consecutive: input.consecutive }),
              ...(verified && { verified_at: verified }),
              ...(input.duplicate_starts === 0 && { duplicate_starts: 0 }) });
            next.approvalTrial = { ...currentTrial, phase: input.phase, result, ...(started && { db_started_at: started }) };
          } else {
            next.approvalTrial = { ...currentTrial, phase: input.phase, result };
          }
          if (currentTrial.phase === "approved" && !currentTrial.db_requested_at && input.db_requested_at != null) {
            const upper = next.approvalTrial.db_started_at;
            const requested = recordedTime(input.db_requested_at, Date.parse(currentTrial.approved_at) - 5000,
              upper ? Date.parse(upper) : now + 5000);
            if (requested) next.approvalTrial.db_requested_at = requested;
          }
          next.job = { ...state.job, stage: "finished", lease: 0 };
          next.relay = null;
          break;
        }
        case "start":
        case "public-start":
          if (running) return respond(res, 409, { error: "busy" });
          if (!windowOpen(state, now)) {
            return respond(res, 503, { error: "offline" });
          }
          if (body.op === "public-start") {
            if (!(state.publicSlots > 0)) return respond(res, 409, { error: "used" });
            if (state.retryAfter > now) return respond(res, 409, { error: "cooldown" });
          } else {
            if (issued <= state.issued) return respond(res, 409, { error: "used" });
            next.issued = issued;
          }
          next.job = { id: randomBytes(8).toString("hex"), stage: "queued",
            lease: now + START_DEADLINE, public: body.op === "public-start" };
          next.relay = null;
          break;
        case "claim":
          if (!running || state.job.stage !== "queued" || state.armedUntil <= now) {
            return respond(res, 200, { id: null });
          }
          next.job = { ...state.job, stage: "running", lease: now + RUN_DEADLINE };
          break;
        case "relay-on": {
          if (separateTrial || state.job?.id !== body.id || state.job.stage !== "running" || !running) {
            return respond(res, 409, { error: "run" });
          }
          if (!validRelayHost(body.host) || !Number.isSafeInteger(body.notice_id) || body.notice_id <= 0) {
            return respond(res, 422, { error: "relay" });
          }
          const candidate = { host: body.host, id: body.id };
          const check = await readUpstream(candidate, "/notices/" + body.notice_id, secret);
          if (check.status !== 200 || check.body.id !== body.notice_id || !check.backend) {
            return respond(res, 503, { error: "relay" });
          }
          next.relay = candidate;
          break;
        }
        case "fault-start":
          if (separateTrial || state.job?.id !== body.id || state.job.stage !== "running" || !running) {
            return respond(res, 409, { error: "run" });
          }
          if (state.job.disruptionStarted) return respond(res, 200, { id: state.job.id });
          if (state.relay?.id !== state.job.id || (state.job.public && !(state.publicSlots > 0))) {
            return respond(res, 409, { error: "preflight" });
          }
          next.job = { ...state.job, disruptionStarted: true };
          if (state.job.public) next.publicSlots -= 1;
          break;
        case "relay-off":
          if (separateTrial || state.job?.id !== body.id || state.job.stage !== "running") {
            return respond(res, 409, { error: "run" });
          }
          next.relay = null;
          break;
        case "finish":
          if (separateTrial || state.job?.id !== body.id || state.job.stage !== "running") {
            return respond(res, 409, { error: "run" });
          }
          next.job = { ...state.job, stage: "finished", lease: 0 };
          if (state.job.public && !state.job.disruptionStarted) next.retryAfter = now + 15_000;
          next.relay = null;
          break;
        default:
          return respond(res, 400, { error: "action" });
      }
      operationStage = "state_write";
      await save(next, etag);
      const starting = ["start", "public-start", "public-approval-start", "public-growth-start"].includes(body.op);
      if (approvalCookie) res.setHeader("Set-Cookie", approvalCookie);
      if (starting && next.wake) {
        try {
          await signal(next.wake, secret, false);
        } catch {
          // A queued request expires without spending a run if the worker cannot claim it.
        }
      }
      return respond(res, starting ? 202 : 200, { id: next.job?.id ?? null,
        ...(body.op === "claim" && next.job?.kind ? { kind: next.job.kind } : {}) });
    } catch (error) {
      if (error.name === "BlobPreconditionFailedError" || error.name === "BlobAlreadyExistsError"
          || /already exists|precondition failed: etag mismatch/i.test(error.message ?? "")) {
        return respond(res, 409, { error: "busy" });
      }
      const message = String(error.message ?? "").slice(0, 220)
        .replace(/https?:\/\/\S+/gi, "[url]").replace(/[a-z0-9_\-]{18,}/gi, "[id]");
      console.error("Trial control unavailable", operationStage, error.name, message);
      return respond(res, 503, { error: "offline", stage: operationStage });
    }
  };
}

module.exports = createControl({ secret: process.env.REVIEW_S1_CONTROL_TOKEN });
module.exports.createControl = createControl;
module.exports.signature = signature;
module.exports.readActiveRelay = readActiveRelay;
module.exports.activeRelay = activeRelay;
module.exports.trialIsBusy = trialIsBusy;
