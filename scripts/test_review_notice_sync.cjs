const assert = require("node:assert/strict");
const test = require("node:test");
const { publicNotices, parseSnapshot } = require("../review-site/lib/notice-snapshot.js");
const { createNoticesApi } = require("../review-site/api/notices.js");
const { createPublisher } = require("../review-site/api/publish-notices.js");

const announcement = { id: 3, title: "[긴급] Demo", body: "Public body", created_at: "2026-12-09T09:03:00Z" };

function responseStub() {
  return { setHeader() {}, end(body) { this.body = JSON.parse(body); } };
}

test("public notice IDs remain stable after removing bundled samples", () => {
  const notices = publicNotices(parseSnapshot({ notices: [announcement] }));
  assert.deepEqual(notices.map(item => item.id), [1000003]);
  assert.equal(notices[0].title, "[긴급] Demo");
  assert.throws(() => parseSnapshot({ notices: [announcement, announcement] }));
});

test("a missing publication returns unavailable; a published empty list stays empty", async () => {
  const empty = createNoticesApi({ read: async () => ({ notices: [] }) });
  const offline = createNoticesApi({ read: async () => { throw new Error("unavailable"); } });
  const req = { method: "GET", url: "/notices" };
  const available = responseStub();
  const unavailable = responseStub();
  await empty(req, available);
  await offline(req, unavailable);
  assert.equal(available.statusCode, 200);
  assert.deepEqual(available.body.items, []);
  assert.equal(unavailable.statusCode, 503);
});

test("only the authorized snapshot is stored; anonymous or invalid writes are rejected", async () => {
  const token = "a".repeat(48);
  const calls = [];
  const publish = createPublisher({ token, store: async item => calls.push(item) });
  const body = { notices: [announcement] };
  for (const [method, bearer, content, status] of [
    ["GET", token, body, 405],
    ["PUT", "b".repeat(48), body, 401],
    ["PUT", token, { notices: [announcement, announcement] }, 422],
    ["PUT", token, body, 200],
  ]) {
    const res = responseStub();
    await publish({ method, headers: { authorization: "Bearer " + bearer,
                         "content-type": "application/json" }, body: content }, res);
    assert.equal(res.statusCode, status);
  }
  assert.deepEqual(calls, [{ notices: [announcement] }]);
});

test("trial responses are forwarded without falling back to the published notice", async () => {
  const relay = { id: "a".repeat(16), host: "notice.region.lhr.life" };
  let reads = 0;
  let failTransport = false;
  const app = createNoticesApi({
    read: async () => { reads++; return { notices: [announcement] }; },
    findRelay: async () => relay,
    fetchTrial: async (_relay, path) => {
      if (failTransport) throw new Error("unavailable");
      assert.equal(path, "/notices/1000003");
      return { status: 503, body: { detail: "actual trial was unavailable" }, backend: null };
    },
  });
  const req = { method: "GET", url: "/notices?notice_id=1000003" };
  const response = () => ({
    headers: {},
    setHeader(name, value) { this.headers[name] = value; },
    end(body) { this.body = JSON.parse(body); },
  });
  const failed = response();
  await app(req, failed);
  assert.equal(failed.statusCode, 503);
  assert.equal(failed.headers["X-Notice-Source"], "solid-cloud-trial");
  failTransport = true;
  const unavailable = response();
  await app(req, unavailable);
  assert.equal(unavailable.statusCode, 502);
  assert.equal(unavailable.headers["X-Notice-Source"], "trial-transport-error");
  assert.equal(reads, 0);
});

test("the base live route is used on the first request and never masked by published data", async () => {
  const live = { id: "b".repeat(16), host: "notice.region.lhr.life" };
  let available = true;
  const app = createNoticesApi({
    read: async () => { throw new Error("published data must not be read"); },
    findLiveRoute: async () => live,
    fetchLive: async (route, path) => {
      assert.equal(route, live);
      assert.equal(path, "/notices/1000003");
      if (!available) throw new Error("transport offline");
      return { status: 200, body: { id: 1000003 }, backend: null };
    },
  });
  const req = { method: "GET", url: "/notices?notice_id=1000003" };
  const first = responseStub();
  const headers = {};
  first.setHeader = (name, value) => { headers[name] = value; };
  await app(req, first);
  assert.equal(first.statusCode, 200);
  assert.equal(headers["X-Notice-Source"], "solid-cloud-live");
  available = false;
  const offline = responseStub();
  await app(req, offline);
  assert.equal(offline.statusCode, 502);
});

test("only the authorized and verified base live route is registered", async () => {
  const { createHmac } = require("node:crypto");
  const { createRegistrar } = require("../review-site/api/festival-route.js");
  const secret = "b".repeat(64);
  const credential = createHmac("sha256", secret).update("festival-live-register").digest("hex");
  const route = { id: "b".repeat(16), host: "notice.region.lhr.life" };
  let ready = false;
  let probeCalls = 0;
  const written = [];
  const api = createRegistrar({
    secret,
    probe: async (candidate, path) => {
      probeCalls++;
      assert.deepEqual(candidate, route);
      assert.equal(path, "/notices?page=1&page_size=1");
      return { status: ready ? 200 : 503, body: { items: [] } };
    },
    save: async (route) => { written.push(route); },
  });
  async function put(body, authorization) {
    const response = responseStub();
    await api({ method: "PUT", headers: { authorization }, body }, response);
    return response.statusCode;
  }
  assert.equal(await put(route), 401);
  assert.equal(await put({ ...route, host: "localhost" }, "Bearer " + credential), 422);
  assert.equal(probeCalls, 0);
  assert.equal(await put(route, "Bearer " + credential), 503);
  assert.deepEqual(written, []);
  ready = true;
  assert.equal(await put(route, "Bearer " + credential), 200);
  assert.deepEqual(written, [route]);
});
