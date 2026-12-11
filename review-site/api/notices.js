const { publicNotices } = require("../lib/notice-snapshot.js");
const { readNotices } = require("../lib/notice-storage.js");
const { readTrial, readLive } = require("../lib/s1-relay.js");
const { liveRoute } = require("./festival-route.js");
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
  fetchTrial = (relay, path) => readTrial(relay, path, process.env.REVIEW_S1_CONTROL_TOKEN),
  fetchLive = (relay, path) => readLive(relay, path, process.env.REVIEW_NOTICE_SYNC_TOKEN),
} = {}) {
  return async function noticesApi(request, response) {
    if (request.method !== "GET") {
      response.setHeader("Allow", "GET");
      return send(response, 405, { detail: "공개 공지는 조회 전용입니다." });
    }

    const params = new URL(request.url, "http://127.0.0.1").searchParams;
    const rawId = request.query?.notice_id ?? params.get("notice_id");
    if (rawId !== null && (typeof rawId !== "string" || !/^[1-9]\d{0,18}$/.test(rawId))) {
      return send(response, 422, { detail: "공지 번호가 올바르지 않습니다." });
    }
    const page = positiveInteger(request.query?.page ?? params.get("page"), 1, 1000000);
    const pageSize = positiveInteger(request.query?.page_size ?? params.get("page_size"), 20, 100);
    if (rawId === null && (page === null || pageSize === null)) {
      return send(response, 422, { detail: "페이지 번호 또는 크기가 올바르지 않습니다." });
    }

    let notices;
    try {
      const trial = await findRelay();
      const relay = trial || await findLiveRoute();
      if (relay) {
        const path = rawId === null ? "/notices?page=" + page + "&page_size=" + pageSize : "/notices/" + rawId;
        try {
          const actual = await (trial ? fetchTrial : fetchLive)(relay, path);
          response.setHeader("X-Notice-Source", trial ? "solid-cloud-trial" : "solid-cloud-live");
          if (actual.backend) response.setHeader("X-Notice-Backend", actual.backend);
          return send(response, actual.status, actual.body);
        } catch {
          response.setHeader("X-Notice-Source", trial ? "trial-transport-error" : "live-transport-error");
          return send(response, 502, { detail: "Solid Cloud 공지 API 연결 경로에서 응답을 받지 못했습니다." });
        }
      }
      notices = publicNotices(await read());
    } catch {
      return send(response, 503, { detail: "공개 공지를 읽지 못했습니다." });
    }
    response.setHeader("X-Notice-Source", source);
    if (rawId !== null) {
      const match = notices.find(notice => String(notice.id) === rawId);
      return match ? send(response, 200, match) : send(response, 404, { detail: "공지를 찾을 수 없습니다." });
    }
    const offset = (page - 1) * pageSize;
    return send(response, 200, {
      items: notices.slice(offset, offset + pageSize),
      page,
      page_size: pageSize,
      has_next: offset + pageSize < notices.length,
    });
  };
}

module.exports = createNoticesApi({ findRelay: readActiveRelay, findLiveRoute: liveRoute });
module.exports.createNoticesApi = createNoticesApi;
