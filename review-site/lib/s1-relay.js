const { createHash, createHmac } = require("node:crypto");

const MAX_BODY = 1024 * 1024;
// One hot, public page per warm function. Never serve it without a fresh VM match.
let lastList;

function validRelayHost(host) {
  return typeof host === "string" && /^(?:[a-z0-9-]{1,63}\.){1,3}lhr\.life$/.test(host);
}

function relayCredential(secret, scope, id) {
  return createHmac("sha256", secret).update(scope + id).digest("hex");
}

async function readViaRelay(relay, path, secret, scope, allowedHost, fetcher = fetch) {
  if (!allowedHost(relay.host) || !/^[0-9a-f]{16}$/.test(relay.id)
      || !/^\/notices(?:\/[1-9]\d{0,18}|\?page=[1-9]\d*&page_size=[1-9]\d*)$/.test(path)
      || typeof secret !== "string" || secret.length < 32) {
    throw new Error("Invalid trial route");
  }
  const live = scope === "festival-live-read:";
  const firstPage = live && path === "/notices?page=1&page_size=20";
  const key = relay.host + "/" + relay.id;
  const prior = firstPage && lastList?.key === key && lastList.until > Date.now() ? lastList : null;
  const headers = { Authorization: "Bearer " + relayCredential(secret, scope, relay.id), Accept: "application/json" };
  if (live || relay.kind === "growth") {
    headers["X-Notice-Transfer"] = "gzip-v1";
    headers["Accept-Encoding"] = "gzip";
    if (prior) headers["X-Notice-Digest"] = prior.digest;
  }
  const response = await fetcher("https://" + relay.host + path, {
    signal: AbortSignal.timeout(6500), redirect: "error", cache: "no-store",
    headers,
  });
  const verified = response.headers.get("x-trial-response") === relay.id;
  if (response.status === 204) {
    if (!verified || !prior || response.headers.get("x-notice-match") !== prior.digest) {
      throw new Error("Unverified list match");
    }
    return { status: 200, body: JSON.parse(prior.text), backend: null, transfer: "validated" };
  }
  if (!verified || !response.body) {
    const error = new Error("Unverified notice transport response");
    error.upstreamStatus = response.status;
    throw error;
  }
  const chunks = [];
  let size = 0;
  for await (const part of response.body) {
    size += part.length;
    if (size > MAX_BODY) throw new Error("Trial response is too large");
    chunks.push(Buffer.from(part));
  }
  const text = Buffer.concat(chunks).toString("utf-8");
  const body = JSON.parse(text);
  if (firstPage && response.status === 200 && Array.isArray(body?.items)) {
    lastList = { key, text, digest: createHash("sha256").update(text).digest("hex"), until: Date.now() + 60000 };
  }
  const backend = response.headers.get("x-notice-backend");
  return {
    status: response.status,
    body,
    transfer: response.headers.get("content-encoding") === "gzip" ? "gzip" : "full",
    backend: ["a", "b", "s2-0", "s2-4"].includes(backend) ? backend : null,
    ...(/^\d{1,6}\.\d{3}$/.test(response.headers.get("x-notice-vm-ms") ?? "")
      ? { vmMs: Number(response.headers.get("x-notice-vm-ms")) } : {}),
  };
}

function readTrial(relay, path, secret, fetcher) {
  return readViaRelay(relay, path, secret, "notice-trial-read:", validRelayHost, fetcher);
}

function readLive(relay, path, secret, fetcher) {
  return readViaRelay(relay, path, secret, "festival-live-read:", validRelayHost, fetcher);
}

function readStandby(relay, path, secret, fetcher) {
  return readViaRelay(relay, path, secret, "festival-standby-read:", validRelayHost, fetcher);
}

async function writeLive(relay, draft, secret = process.env.REVIEW_NOTICE_SYNC_TOKEN, fetcher = fetch) {
  if (!validRelayHost(relay?.host) || !/^[0-9a-f]{16}$/.test(relay.id)
      || typeof secret !== "string" || secret.length < 32) throw new Error("Invalid write route");
  const body = JSON.stringify(draft);
  const timestamp = String(Date.now());
  const scope = "festival-owner-write:" + relay.id + "." + timestamp + ".";
  const mac = createHmac("sha256", secret).update(scope).update(body).digest("hex");
  const response = await fetcher("https://" + relay.host + "/write-notice", {
    method: "POST", body, signal: AbortSignal.timeout(7500), redirect: "error", cache: "no-store",
    headers: { Authorization: "Bearer " + timestamp + "." + mac, "Content-Type": "application/json" },
  });
  if (response.headers.get("x-trial-response") !== relay.id) throw new Error("Unverified write response");
  const text = await response.text();
  if (text.length > 1024) throw new Error("Oversize write response");
  return { status: response.status, body: JSON.parse(text) };
}

module.exports = { validRelayHost, readTrial, readLive, readStandby, writeLive };
