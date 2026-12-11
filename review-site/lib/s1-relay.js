const { createHmac } = require("node:crypto");

const MAX_BODY = 1024 * 1024;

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
  const response = await fetcher("https://" + relay.host + path, {
    signal: AbortSignal.timeout(6500), redirect: "error", cache: "no-store",
    headers: { Authorization: "Bearer " + relayCredential(secret, scope, relay.id), Accept: "application/json" },
  });
  if (response.headers.get("x-trial-response") !== relay.id || !response.body) {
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
  const backend = response.headers.get("x-notice-backend");
  return {
    status: response.status,
    body: JSON.parse(Buffer.concat(chunks).toString("utf-8")),
    backend: backend === "a" || backend === "b" ? backend : null,
  };
}

function readTrial(relay, path, secret, fetcher) {
  return readViaRelay(relay, path, secret, "notice-trial-read:", validRelayHost, fetcher);
}

function readLive(relay, path, secret, fetcher) {
  return readViaRelay(relay, path, secret, "festival-live-read:", validRelayHost, fetcher);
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

module.exports = { validRelayHost, readTrial, readLive, writeLive };
