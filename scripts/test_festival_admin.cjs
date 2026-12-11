const { test } = require("node:test");
const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const { createAdmin } = require("../review-site/api/festival-admin.js");
const { createSession } = require("../review-site/api/festival-session.js");
const { createOwner, COOKIE, ORIGIN } = require("../review-site/lib/festival-owner.js");

const now = 1800000000000;
const password = "a".repeat(64);
const key = createHash("sha256").update(password).digest("hex") + "." + "b".repeat(64);
const draft = { submission_id: "abcdef12-1234-4abc-8bcd-abcdef123456", title: "Festival hours", body: "From 10 am", urgent: false };

async function send(handler, { method = "POST", headers = { origin: ORIGIN }, body } = {}) {
  const response = {
    headers: {},
    setHeader(name, value) { this.headers[name] = value; },
    end(raw) { this.body = raw ? JSON.parse(raw) : null; },
  };
  await handler({ method, headers, body }, response);
  return response;
}

test("only the owner password creates a time-limited session", async () => {
  let current = now;
  const handle = createSession(createOwner(key, () => current));
  assert.equal((await send(handle, { method: "GET" })).body.signedIn, false);
  assert.equal((await send(handle, { body: { password: "c".repeat(64) } })).statusCode, 401);
  assert.equal((await send(handle, { headers: { origin: "https://example.org" }, body: { password } })).statusCode, 403);
  const login = await send(handle, { body: { password } });
  assert.equal(login.statusCode, 200);
  const setCookie = login.headers["Set-Cookie"];
  assert.match(setCookie, /; Path=\/; HttpOnly; Secure; SameSite=Strict; Max-Age=28800$/);
  const cookie = setCookie.split(";")[0];
  assert.ok(cookie.startsWith(COOKIE + "="));
  assert.equal((await send(handle, { method: "GET", headers: { cookie } })).body.signedIn, true);
  assert.equal((await send(handle, { method: "GET", headers: { cookie: cookie + "0" } })).body.signedIn, false);
  assert.match((await send(handle, { method: "DELETE", headers: { origin: ORIGIN, cookie } })).headers["Set-Cookie"], /Max-Age=0$/);
  current += 28800000;
  assert.equal((await send(handle, { method: "GET", headers: { cookie } })).body.signedIn, false);
});

test("only a signed-in owner can post to the base route; old invitations have no write access", async () => {
  const calls = [];
  let busy = false;
  const owner = createOwner(key, () => now);
  const { headers } = await send(createSession(owner), { body: { password } });
  const cookie = headers["Set-Cookie"].split(";")[0];
  const handle = createAdmin({ owner, trialBusy: async () => busy, route: async () => ({ id: "base" }),
    publish: async (route, data) => {
      calls.push([route, data]);
      return { status: 201, body: { id: 1000001 } };
    },
  });
  assert.equal((await send(handle, { body: draft })).statusCode, 401);
  assert.equal((await send(handle, { headers: { origin: ORIGIN, authorization: "Bearer retired-invitation" }, body: draft })).statusCode, 401);
  assert.equal((await send(handle, { headers: { origin: "https://example.org", cookie }, body: draft })).statusCode, 403);
  const authenticated = { origin: ORIGIN, cookie };
  assert.equal((await send(handle, { headers: authenticated, body: { ...draft, urgent: "yes" } })).statusCode, 400);
  assert.equal((await send(handle, { headers: authenticated, body: { ...draft, title: "   " } })).statusCode, 400);
  assert.equal((await send(handle, { method: "GET", headers: authenticated })).statusCode, 405);
  busy = true;
  assert.equal((await send(handle, { headers: authenticated, body: draft })).statusCode, 409);
  assert.equal(calls.length, 0);
  busy = false;
  assert.deepEqual((await send(handle, { headers: authenticated, body: draft })).body, { id: 1000001 });
  assert.deepEqual(calls, [[{ id: "base" }, draft]]);
});
