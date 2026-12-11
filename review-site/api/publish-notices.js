const { timingSafeEqual } = require("node:crypto");
const { MAX_BYTES, parseSnapshot } = require("../lib/notice-snapshot.js");
const { writeNotices } = require("../lib/notice-storage.js");

function respond(response, status, value) {
  response.statusCode = status;
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("Cache-Control", "no-store");
  response.end(JSON.stringify(value));
}

function authorized(header, token) {
  if (typeof header !== "string" || !header.startsWith("Bearer ")) return false;
  const value = Buffer.from(header.slice(7), "utf8");
  const expected = Buffer.from(token, "utf8");
  return value.length === expected.length && timingSafeEqual(value, expected);
}

async function readBody(request) {
  const received = request.body;
  if (received !== undefined && typeof received === "object" && !Buffer.isBuffer(received)) return received;
  if (typeof received === "string" || Buffer.isBuffer(received)) {
    if (Buffer.byteLength(received) > MAX_BYTES) throw new Error("Snapshot is too large");
    return JSON.parse(received.toString());
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > MAX_BYTES) throw new Error("Snapshot is too large");
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

function createPublisher({ token, store }) {
  return async (request, response) => {
    if (request.method !== "PUT") {
      response.setHeader("Allow", "PUT");
      return respond(response, 405, { detail: "지원하지 않는 요청입니다." });
    }
    if (typeof token !== "string" || token.length < 32) {
      return respond(response, 503, { detail: "공지 동기화를 사용할 수 없습니다." });
    }
    if (!authorized(request.headers.authorization, token)) {
      return respond(response, 401, { detail: "인증이 필요합니다." });
    }
    if (!/^application\/json(?:\s*;|$)/i.test(request.headers["content-type"] ?? "")) {
      return respond(response, 415, { detail: "JSON 요청이 필요합니다." });
    }
    let snapshot;
    try {
      snapshot = parseSnapshot(await readBody(request));
    } catch {
      return respond(response, 422, { detail: "공지 동기화 데이터가 올바르지 않습니다." });
    }
    try {
      await store(snapshot);
    } catch {
      return respond(response, 503, { detail: "공지 동기화 저장소에 연결하지 못했습니다." });
    }
    return respond(response, 200, { count: snapshot.notices.length });
  };
}

module.exports = createPublisher({ token: process.env.REVIEW_NOTICE_SYNC_TOKEN, store: writeNotices });
module.exports.createPublisher = createPublisher;
