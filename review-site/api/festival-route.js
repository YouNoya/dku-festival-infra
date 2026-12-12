const { createHmac, timingSafeEqual } = require("node:crypto");
const { readLive, readStandby, validRelayHost } = require("../lib/s1-relay.js");

const PATH = "review/festival-live-route.json";
const STANDBY = "review/festival-standby-route.json";

async function readRoute(path) {
  const { get } = require("@vercel/blob");
  const blob = await get(path, { access: "private", useCache: false });
  if (blob === null) return null;
  if (blob.statusCode !== 200 || !blob.stream) throw new Error("Live route is unreadable");
  return new Response(blob.stream).json();
}

const liveRoute = () => readRoute(PATH);
const standbyRoute = () => readRoute(STANDBY);

async function saveRoute(route, path = PATH) {
  const { put } = require("@vercel/blob");
  await put(path, JSON.stringify(route), {
    access: "private", contentType: "application/json", addRandomSuffix: false, allowOverwrite: true,
  });
}

function canRegister(header, secret, scope) {
  if (typeof header !== "string" || typeof secret !== "string" || secret.length < 32) return false;
  const expected = Buffer.from("Bearer " + createHmac("sha256", secret).update(scope).digest("hex"));
  const actual = Buffer.from(header);
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}

function respond(res, status, data) {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Cache-Control", "no-store");
  res.end(JSON.stringify(data));
}

function createRegistrar({ secret, probe = readLive, save = saveRoute, scope = "festival-live-register" }) {
  return async (req, res) => {
    if (req.method !== "PUT") {
      res.setHeader("Allow", "PUT");
      return respond(res, 405, { error: "method" });
    }
    if (!canRegister(req.headers.authorization, secret, scope)) return respond(res, 401, { error: "auth" });
    let body;
    try {
      body = typeof req.body === "string" || Buffer.isBuffer(req.body) ? JSON.parse(req.body) : req.body;
    } catch {
      return respond(res, 422, { error: "address" });
    }
    if (!validRelayHost(body?.host) || !/^[a-f0-9]{16}$/.test(body?.id ?? "")) {
      return respond(res, 422, { error: "address" });
    }
    const route = { host: body.host, id: body.id };
    try {
      const proof = await probe(route, "/notices?page=1&page_size=1", secret);
      if (proof.status !== 200 || !Array.isArray(proof.body?.items)) {
        return respond(res, 503, { error: "source", stage: "api", status: proof.status });
      }
      await save(route);
      return respond(res, 200, { registered: true });
    } catch (error) {
      const code = error.cause?.code;
      const dnsCodes = ["ENOTFOUND", "EAI_AGAIN"];
      const stage = dnsCodes.includes(code) ? "dns" : error.upstreamStatus ? "response" : "connection";
      return respond(res, 503, { error: "source", stage, status: error.upstreamStatus });
    }
  };
}

const registerLive = createRegistrar({ secret: process.env.REVIEW_NOTICE_SYNC_TOKEN });
const registerStandby = createRegistrar({
  secret: process.env.REVIEW_STANDBY_TOKEN,
  scope: "festival-standby-register",
  probe: readStandby,
  save: route => saveRoute(route, STANDBY),
});

module.exports = (req, res) => {
  const target = new URL(req.url ?? "/", "http://127.0.0.1").searchParams.get("target");
  return (target === "standby" ? registerStandby : registerLive)(req, res);
};
module.exports.liveRoute = liveRoute;
module.exports.standbyRoute = standbyRoute;
module.exports.createRegistrar = createRegistrar;
