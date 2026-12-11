const { timingSafeEqual } = require("node:crypto");

const PATH = "review/live-s1.json";
const PHASES = new Set(["preparing", "ready", "stopping", "outage", "recovering", "recovered", "rejoining", "complete", "failed", "aborted"]);
const IDLE = { phase: "idle", running: false, events: [] };

function parseSnapshot(input) {
  if (!input || !/^[0-9a-f]{16}$/.test(input.run_id) || typeof input.running !== "boolean"
      || !Array.isArray(input.events) || input.events.length < 1 || input.events.length > 16) {
    throw new Error("Invalid S1 snapshot");
  }
  const events = input.events.map(({ phase, at, http, backend, notice_id, elapsed_s, reason }) => {
    if (!PHASES.has(phase) || typeof at !== "string" || !Number.isFinite(Date.parse(at))) {
      throw new Error("Invalid S1 event");
    }
    const event = { phase, at };
    if (Number.isInteger(http) && http >= 100 && http <= 599) event.http = http;
    if (backend === "a" || backend === "b") event.backend = backend;
    if (Number.isSafeInteger(notice_id) && notice_id > 0) event.notice_id = notice_id;
    if (Number.isFinite(elapsed_s) && elapsed_s >= 0) event.elapsed_s = elapsed_s;
    if (phase === "aborted" && ["read-route", "preflight"].includes(reason)) event.reason = reason;
    return event;
  });
  if (events.at(-1).phase !== input.phase || input.running === ["complete", "failed", "aborted"].includes(input.phase)) {
    throw new Error("Invalid S1 phase");
  }
  return { run_id: input.run_id, running: input.running, phase: input.phase, events };
}

function respond(response, code, data) {
  response.statusCode = code;
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("Cache-Control", "no-store");
  response.end(JSON.stringify(data));
}

function canPublish(header, token) {
  if (typeof header !== "string" || typeof token !== "string" || token.length < 32) return false;
  const received = Buffer.from(header);
  const expected = Buffer.from("Bearer " + token);
  return received.length === expected.length && timingSafeEqual(received, expected);
}

async function readSnapshot() {
  if (!process.env.BLOB_STORE_ID && !process.env.BLOB_READ_WRITE_TOKEN) return null;
  const { get } = require("@vercel/blob");
  const result = await get(PATH, { access: "private", useCache: false });
  if (result === null) return null;
  if (result.statusCode !== 200 || !result.stream) throw new Error("S1 storage unavailable");
  return new Response(result.stream).json();
}

async function writeSnapshot(snapshot) {
  const { put } = require("@vercel/blob");
  await put(PATH, JSON.stringify(snapshot), {
    access: "private", contentType: "application/json", addRandomSuffix: false, allowOverwrite: true,
  });
}

function createHandler({ token, workerToken, read, write }) {
  return async (request, response) => {
    if (request.method === "GET") {
      try {
        const data = await read();
        if (!data) return respond(response, 200, IDLE);
        const snapshot = parseSnapshot(data);
        if (snapshot.running && Date.now() - Date.parse(snapshot.events.at(-1).at) > 360_000) {
          return respond(response, 200, { ...snapshot, running: false, phase: "stale" });
        }
        return respond(response, 200, snapshot);
      } catch {
        return respond(response, 503, { detail: "실측 기록을 불러오지 못했습니다." });
      }
    }
    if (request.method !== "PUT") {
      response.setHeader("Allow", "GET, PUT");
      return respond(response, 405, { detail: "지원하지 않는 요청입니다." });
    }
    if (!canPublish(request.headers.authorization, token) && !canPublish(request.headers.authorization, workerToken)) {
      return respond(response, 401, { detail: "인증이 필요합니다." });
    }
    let snapshot;
    try {
      const body = request.body;
      const data = typeof body === "string" || Buffer.isBuffer(body) ? JSON.parse(body) : body;
      snapshot = parseSnapshot(data);
    } catch {
      return respond(response, 422, { detail: "실측 기록 형식이 올바르지 않습니다." });
    }
    try {
      await write(snapshot);
      return respond(response, 200, { published: true });
    } catch {
      return respond(response, 503, { detail: "실측 기록을 저장하지 못했습니다." });
    }
  };
}

module.exports = createHandler({ token: process.env.REVIEW_NOTICE_SYNC_TOKEN,
  workerToken: process.env.REVIEW_S1_CONTROL_TOKEN, read: readSnapshot, write: writeSnapshot });
module.exports.createHandler = createHandler;
