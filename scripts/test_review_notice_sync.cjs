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

test("base route outage serves the actual posted data and direct reads resume on recovery", async () => {
  const live = { id: "b".repeat(16), host: "notice.region.lhr.life" };
  const publishedAt = "2026-12-09T09:05:00.000Z";
  const current = { ...announcement, id: 1000003, title: "Current notice" };
  let status = 200;
  let reads = 0;
  const app = createNoticesApi({
    read: async () => {
      reads++;
      return { notices: [announcement], publishedAt };
    },
    findLiveRoute: async () => live,
    fetchLive: async () => {
      if (status === 0) throw new Error("transport offline");
      return { status, body: current, backend: null };
    },
  });
  const get = async (url) => {
    const res = {
      ...responseStub(),
      headers: {},
      setHeader(name, value) { this.headers[name] = value; },
    };
    await app({ method: "GET", url }, res);
    return res;
  };

  assert.equal((await get("/notices?notice_id=1000003")).body.title, "Current notice");
  assert.equal(reads, 0);

  status = 0;
  const list = await get("/notices?page=1&page_size=20");
  assert.equal(list.statusCode, 200);
  assert.deepEqual(list.body.items, [{ ...announcement, id: 1000003 }]);
  assert.equal(list.headers["X-Notice-Source"], "solid-cloud-publication-fallback");
  assert.equal(list.headers["X-Notice-Published-At"], publishedAt);
  assert.equal(list.headers["Cache-Control"], "no-store");

  status = 503;
  const detail = await get("/notices?notice_id=1000003");
  assert.equal(detail.statusCode, 200);
  assert.deepEqual(detail.body, list.body.items[0]);
  assert.equal(detail.headers["X-Notice-Source"], "solid-cloud-publication-fallback");

  const unpublished = await get("/notices?notice_id=1000004");
  assert.equal(unpublished.statusCode, 503);
  assert.equal(unpublished.headers["X-Notice-Source"], "solid-cloud-publication-fallback");

  status = 404;
  assert.equal((await get("/notices?notice_id=1000003")).statusCode, 404);
  assert.equal(reads, 3);

  status = 200;
  const recovered = await get("/notices?notice_id=1000003");
  assert.equal(recovered.statusCode, 200);
  assert.equal(recovered.body.title, "Current notice");
  assert.equal(recovered.headers["X-Notice-Source"], "solid-cloud-live");
  assert.equal(recovered.headers["X-Notice-Published-At"], undefined);
  assert.equal(reads, 3);
});

test("a failed live route and unavailable publication give 503", async () => {
  const app = createNoticesApi({
    read: async () => { throw new Error("publication offline"); },
    findLiveRoute: async () => ({ id: "b".repeat(16), host: "notice.region.lhr.life" }),
    fetchLive: async () => { throw new Error("transport offline"); },
  });
  const res = responseStub();
  await app({ method: "GET", url: "/notices" }, res);
  assert.equal(res.statusCode, 503);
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

test("published reads try the PostgreSQL standby before the saved publication", async () => {
  const routes = { primary: { id: "a" }, standby: { id: "b" } };
  const notice = { ...announcement, id: 1000003 };
  let primaryStatus = 503;
  let standbyStatus = 200;
  let standbyReads = 0;
  let savedReads = 0;
  const app = createNoticesApi({
    read: async () => { savedReads++; return { notices: [announcement] }; },
    findLiveRoute: async () => routes.primary,
    findStandbyRoute: async () => routes.standby,
    fetchLive: async () => ({ status: primaryStatus, body: notice }),
    fetchStandby: async (route, path) => {
      assert.equal(route, routes.standby);
      assert.equal(path, "/notices/1000003");
      standbyReads++;
      return { status: standbyStatus, body: notice };
    },
  });
  async function get() {
    const headers = {};
    const res = { ...responseStub(), setHeader(name, value) { headers[name] = value; } };
    await app({ method: "GET", url: "/notices?notice_id=1000003" }, res);
    return [res.statusCode, headers["X-Notice-Source"]];
  }

  assert.deepEqual(await get(), [200, "solid-cloud-db-standby"]);
  assert.equal(standbyReads, 1);
  assert.equal(savedReads, 0);
  standbyStatus = 503;
  assert.deepEqual(await get(), [200, "solid-cloud-publication-fallback"]);
  assert.equal(savedReads, 1);
  standbyStatus = 404;
  assert.deepEqual(await get(), [503, "solid-cloud-db-standby"]);
  assert.equal(savedReads, 1);
  primaryStatus = 404;
  assert.deepEqual(await get(), [404, "solid-cloud-live"]);
  assert.equal(standbyReads, 3);
  primaryStatus = 200;
  assert.deepEqual(await get(), [200, "solid-cloud-live"]);
  assert.equal(standbyReads, 3);
});

test("routing overlaps independent lookups but never sends a trial to the main API", async () => {
  let liveStarted = false;
  let liveReads = 0;
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  const handler = createNoticesApi({
    findRelay: () => pending,
    findLiveRoute: async () => { liveStarted = true; return {}; },
    fetchLive: async () => { liveReads++; return null; },
    fetchTrial: async () => ({ status: 503, body: { detail: "trial" } }),
  });
  const response = { ...responseStub(), headers: {}, setHeader(k,v) { this.headers[k]=v; } };
  const done = handler({method: "GET", url: "/notices"}, response);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(liveStarted, true);
  release({});
  await done;
  assert.equal(liveReads, 0);
  assert.equal(response.statusCode, 503);
  assert.equal(response.headers["X-Notice-Source"], "solid-cloud-trial");
  assert.equal(response.headers["Cache-Control"], "no-store");
  assert.match(response.headers["Server-Timing"], /trial;dur=/);
});

test("failed trial lookup cannot fall through to live, standby or snapshot", async () => {
  let calls = 0;
  const unexpected = async () => { calls++; return null; };
  const handler = createNoticesApi({
    findRelay: async () => { throw new Error("storage unavailable"); },
    findLiveRoute: async () => ({}), fetchLive: unexpected,
    findStandbyRoute: unexpected, read: unexpected,
  });
  const response = responseStub();
  await handler({ method: "GET", url: "/notices" }, response);
  assert.equal(response.statusCode, 503);
  assert.equal(calls, 0);
});

test("a warm list needs a fresh matching VM confirmation, scoped to the current route", async () => {
  const { readLive } = require("../review-site/lib/s1-relay.js");
  const live = { id: "e".repeat(16), host: "review.lhr.life" };
  const secret = require("node:crypto").randomBytes(32).toString("hex");
  const path = "/notices?page=1&page_size=20";
  const full = JSON.stringify({ items: [announcement] });
  const reply = (status, data, match, id = live.id) => new Response(data, {
    status, headers: { "x-trial-response": id, "x-notice-match": match || "" }
  });
  await readLive(live, path, secret, async () => reply(200, full));
  const proof = async (url, { headers }) => reply(204, null, headers["X-Notice-Digest"]);
  const ok = await readLive(live, path, secret, proof);
  assert.deepEqual(ok.body, JSON.parse(full));
  assert.equal(ok.transfer, "validated");
  await assert.rejects(readLive(live, path, secret, async () => reply(204, null, "bad")));
  await assert.rejects(readLive({ ...live, host: "other.lhr.life" }, path, secret, proof));
  await assert.rejects(readLive(live, "/notices/1", secret, proof));
  await assert.rejects(readLive(live, path, secret, async () => { throw new Error("down"); }));
  const failed = await readLive(live, path, secret, async () => reply(503, "{}"));
  assert.equal(failed.status, 503);
});
