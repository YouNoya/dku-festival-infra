const { createHash, createHmac, randomBytes, timingSafeEqual } = require("node:crypto");

const ORIGIN = "https://dku-festival-review-2026.vercel.app";
const COOKIE = "__Host-festival-owner";
const SESSION_SECONDS = 8 * 60 * 60;
const SESSION_MS = SESSION_SECONDS * 1000;
const COOKIE_ATTRIBUTES = "; Path=/; HttpOnly; Secure; SameSite=Strict";

function createOwner(setting, clock = Date.now) {
  const configuration = /^([a-f0-9]{64})\.([a-f0-9]{64})$/.exec(setting ?? "");
  const expected = configuration && Buffer.from(configuration[1], "hex");
  const key = configuration && Buffer.from(configuration[2], "hex");

  function sign(claims) {
    return createHmac("sha256", key).update("festival-owner-session:" + claims).digest();
  }
  function signedIn(headers) {
    if (!key || typeof headers.cookie !== "string") return false;
    const entry = headers.cookie.split(";").map(part => part.trim())
      .find(part => part.startsWith(COOKIE + "="));
    const ticket = entry?.slice(COOKIE.length + 1);
    const match = /^((\d{13})\.([0-9a-f]{32}))\.([0-9a-f]{64})$/.exec(ticket ?? "");
    if (!match) return false;
    const now = clock();
    const expires = Number(match[2]);
    if (expires <= now || expires > now + SESSION_MS + 5000) return false;
    return timingSafeEqual(sign(match[1]), Buffer.from(match[4], "hex"));
  }
  function login(password) {
    if (!expected || typeof password !== "string" || !/^[a-f0-9]{64}$/.test(password)) return null;
    if (!timingSafeEqual(expected, createHash("sha256").update(password).digest())) return null;
    const claims = (clock() + SESSION_MS) + "." + randomBytes(16).toString("hex");
    return COOKIE + "=" + claims + "." + sign(claims).toString("hex")
      + COOKIE_ATTRIBUTES + "; Max-Age=" + SESSION_SECONDS;
  }
  return { configured: Boolean(key), signedIn, login, clearCookie: COOKIE + "=" + COOKIE_ATTRIBUTES + "; Max-Age=0" };
}

const owner = createOwner(process.env.REVIEW_FESTIVAL_OWNER_SECRET);
module.exports = { ORIGIN, COOKIE, owner, createOwner };
