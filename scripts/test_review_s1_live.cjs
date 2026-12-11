const assert = require("node:assert/strict");
const test = require("node:test");
const { createHandler } = require("../review-site/api/s1-live.js");

const token = "x".repeat(40);

async function request(handler, method, headers = {}, body) {
  const response = {
    setHeader() {},
    end(data) { this.body = JSON.parse(data); },
  };
  await handler({ method, headers, body }, response);
  return response;
}

test("public S1 feed is read-only and published events use an allowlist", async () => {
  let stored;
  const handler = createHandler({ token, read: async () => stored, write: async (data) => { stored = data; } });
  assert.equal((await request(handler, "GET")).body.phase, "idle");
  assert.equal((await request(handler, "POST")).statusCode, 405);
  assert.equal((await request(handler, "PUT")).statusCode, 401);
  assert.equal(stored, undefined);
  const data = {
    run_id: "a".repeat(16), running: true, phase: "outage", source_path: "private",
    events: [{ phase: "outage", at: new Date().toISOString(), http: 503, backend: "private",
      secret: "private" }],
  };
  const auth = { authorization: "Bearer " + token };
  assert.equal((await request(handler, "PUT", auth, data)).statusCode, 200);
  const publicData = (await request(handler, "GET")).body;
  assert.deepEqual(publicData.events, [{ phase: "outage", at: data.events[0].at, http: 503 }]);
  assert.equal(publicData.source_path, undefined);
  assert.equal((await request(handler, "PUT", auth, { ...data, phase: "complete" })).statusCode, 422);
  stored.events[0].at = new Date(Date.now() - 400_000).toISOString();
  assert.equal((await request(handler, "GET")).body.phase, "stale");
});
