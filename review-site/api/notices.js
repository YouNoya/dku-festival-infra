const { publicNotices } = require("../lib/notice-snapshot.js");
const { readNotices } = require("../lib/notice-storage.js");
const { readTrial, readLive, readStandby } = require("../lib/s1-relay.js");
const { liveRoute, standbyRoute } = require("./festival-route.js");
const { readActiveRelay } = require("./s1-control.js");

function send(response, status, data) {
  response.statusCode = status;
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("Cache-Control", "no-store");
  response.end(JSON.stringify(data));
}

function positiveInteger(value, fallback, max) {
  if (value === undefined || value === null) return fallback;
  if (typeof value !== "string" || !/^[1-9]\d*$/.test(value)) return null;
  const parsed = Number(value);
  return parsed <= max ? parsed : null;
}

function createNoticesApi({
  read = readNotices, source = "solid-cloud-publication", findRelay = async () => null,
  findLiveRoute = async () => null,
  findStandbyRoute = async () => null,
  fetchTrial = (relay, path) => readTrial(relay, path, process.env.REVIEW_S1_CONTROL_TOKEN),
  fetchLive = (relay, path) => readLive(relay, path, process.env.REVIEW_NOTICE_SYNC_TOKEN),
  fetchStandby = (relay, path) => readStandby(relay, path, process.env.REVIEW_STANDBY_TOKEN),
} = {}) {
  return async function noticesApi(request, response) {
    const start = performance.now();
    const timing = [];
    async function timed(name, operation) {
      const before = performance.now();
      try {
        return await operation();
      } finally {
        timing.push(name + ";dur=" + (performance.now() - before).toFixed(1));
      }
    }
    function reply(code, data) {
      timing.push("handler;dur=" + (performance.now() - start).toFixed(1));
      response.setHeader("Server-Timing", timing.join(", "));
      return send(response, code, data);
    }
    if (request.method !== "GET") {
      response.setHeader("Allow", "GET");
      return reply(405, { detail: "공개 공지는 조회 전용입니다." });
    }

    const params = new URL(request.url, "http://127.0.0.1").searchParams;
    const rawId = request.query?.notice_id ?? params.get("notice_id");
    if (rawId !== null && (typeof rawId !== "string" || !/^[1-9]\d{0,18}$/.test(rawId))) {
      return reply(422, { detail: "공지 번호가 올바르지 않습니다." });
    }
    const page = positiveInteger(request.query?.page ?? params.get("page"), 1, 1000000);
    const pageSize = positiveInteger(request.query?.page_size ?? params.get("page_size"), 20, 100);
    if (rawId === null && (page === null || pageSize === null)) {
      return reply(422, { detail: "페이지 번호 또는 크기가 올바르지 않습니다." });
    }

    const path = rawId === null ? "/notices?page=" + page + "&page_size=" + pageSize : "/notices/" + rawId;
    let notices;
    let publishedAt;
    let fallback = false;
    try {
      // Start both metadata reads, but only contact a backend after the trial decision.
      const liveRoutePending = timed("route", findLiveRoute).catch(() => null);
      const trial = await timed("control", findRelay);
      if (trial) {
        const approval = trial.kind === "approval";
        const growth = trial.kind === "growth";
        try {
          const actual = await timed("trial", () => fetchTrial(trial, path));
          if (approval) response.setHeader("X-Notice-S1", trial.id);
          if (growth) {
            if (!["s2-0", "s2-4"].includes(actual.backend)) throw new Error("Unexpected growth source");
            response.setHeader("X-Notice-S2", trial.id);
            response.setHeader("X-Notice-Pool", actual.backend.slice(-1));
            if (actual.transfer) response.setHeader("X-Notice-Transfer", actual.transfer);
            if (Number.isFinite(actual.vmMs)) response.setHeader("X-Notice-VM-Ms", String(actual.vmMs));
            if (trial.target) response.setHeader("X-Notice-Target", String(trial.target));
          }
          response.setHeader("X-Notice-Source", "solid-cloud-trial");
          if (actual.backend) response.setHeader("X-Notice-Backend", actual.backend);
          return reply(actual.status, actual.body);
        } catch {
          // An in-flight request can straddle the worker closing its tunnel.
          // S2 transport loss permits ordinary reads. Verified application errors returned above never retry.
          const detached = (approval || growth) && (await timed("recheck", findRelay).catch(() => trial)) === null;
          if (!detached && growth) {
            response.setHeader("X-Notice-S2", trial.id);
            response.setHeader("X-Notice-S2-Route", "fallback");
            fallback = true;
          } else if (!detached) {
            if (approval) response.setHeader("X-Notice-S1", trial.id);
            response.setHeader("X-Notice-Source", "trial-transport-error");
            return reply(502, { detail: "Solid Cloud 시험 API 연결 경로에서 응답을 받지 못했습니다." });
          }
        }
      }

      const relay = await liveRoutePending;
      if (relay) {
        const actual = await timed("live", () => fetchLive(relay, path)).catch(() => null);
        if (actual && actual.status < 500) {
          response.setHeader("X-Notice-Source", "solid-cloud-live");
          if (actual.transfer) response.setHeader("X-Notice-Transfer", actual.transfer);
          if (actual.backend) response.setHeader("X-Notice-Backend", actual.backend);
          return reply(actual.status, actual.body);
        }
        fallback = true;
      }
      const standby = await timed("standbyRoute", () => findStandbyRoute()).catch(() => null);
      if (standby) {
        const copy = await timed("standby", () => fetchStandby(standby, path)).catch(() => null);
        if (copy?.status === 200 || copy?.status === 404) {
          response.setHeader("X-Notice-Source", "solid-cloud-db-standby");
          return copy.status === 200
            ? reply(200, copy.body)
            : reply(503, { detail: "복제본에서 이 공지를 확인할 수 없습니다." });
        }
        fallback = true;
      }
      const snapshot = await timed("snapshot", () => read());
      notices = publicNotices(snapshot);
      publishedAt = snapshot.publishedAt;
    } catch {
      return reply(503, { detail: "공개 공지를 읽지 못했습니다." });
    }

    response.setHeader("X-Notice-Source", fallback ? "solid-cloud-publication-fallback" : source);
    if (fallback && publishedAt) response.setHeader("X-Notice-Published-At", publishedAt);
    if (rawId !== null) {
      const match = notices.find(notice => String(notice.id) === rawId);
      if (match) return reply(200, match);
      if (fallback) return reply(503, { detail: "저장된 공개 공지에서 이 공지를 확인할 수 없습니다." });
      return reply(404, { detail: "공지를 찾을 수 없습니다." });
    }
    const offset = (page - 1) * pageSize;
    return reply(200, {
      items: notices.slice(offset, offset + pageSize),
      page,
      page_size: pageSize,
      has_next: offset + pageSize < notices.length,
    });
  };
}

module.exports = createNoticesApi({ findRelay: readActiveRelay, findLiveRoute: liveRoute, findStandbyRoute: standbyRoute });
module.exports.createNoticesApi = createNoticesApi;
