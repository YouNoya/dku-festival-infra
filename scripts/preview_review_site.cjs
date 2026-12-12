const { createServer } = require("node:http");
const { readFile } = require("node:fs/promises");
const { extname, join, resolve } = require("node:path");
const previewNotices = require("./festival-notices.json").map((notice, index) => ({
  ...notice, id: index + 1, created_at: new Date(Date.UTC(2026, 11, 1, 9, index + 1)).toISOString(),
}));

const types = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".png": "image/png",
  ".webp": "image/webp",
};
const staticPaths = new Set([
  "/index.html", "/assets/review.css", "/festival/index.html",
  "/festival/assets/campus-stage.webp", "/festival/assets/festival.css", "/festival/assets/festival.js",
  "/festival/admin.html", "/festival/assets/admin.css", "/festival/assets/admin.js",
  "/festival/assets/owner-button.js",
  "/demo/index.html", "/demo/archive.html", "/demo/timeline.js", "/demo/styles.css", "/demo/app.js", "/demo/data/s1.json",
  "/demo/approval.html", "/demo/approval.js", "/demo/growth.html", "/demo/growth.js",
  "/demo/assets/s1-recovery.png", "/demo/live.html", "/demo/live.css", "/demo/live.js",
]);

function createReviewServer(bundle) {
  const directory = resolve(bundle);
  const { createNoticesApi } = require(join(directory, "api", "notices.js"));
  const notices = createNoticesApi({ read: async () => ({ notices: previewNotices }), source: "local-preview" });
  const { createHandler } = require(join(directory, "api", "s1-live.js"));
  const live = createHandler({ read: async () => null });
  const { createSession } = require(join(directory, "api", "festival-session.js"));
  const { createOwner } = require(join(directory, "lib", "festival-owner.js"));
  const session = createSession(createOwner(null));
  return createServer(async (request, response) => {
    let url;
    try {
      url = new URL(request.url, "http://127.0.0.1");
    } catch {
      response.writeHead(400).end();
      return;
    }
    const detail = /^\/notices\/([^/]+)$/.exec(url.pathname);
    if (detail || ["/notices", "/api/notices"].includes(url.pathname)) {
      if (detail) url.searchParams.set("notice_id", detail[1]);
      request.url = "/api/notices" + url.search;
      notices(request, response);
      return;
    }
    if (url.pathname === "/api/festival-session") {
      session(request, response);
      return;
    }
    if (url.pathname === "/api/s1-live") {
      await live(request, response);
      return;
    }
    const path = { "/": "/index.html", "/festival": "/festival/index.html", "/festival/admin": "/festival/admin.html" }[url.pathname] ?? url.pathname;
    if (!staticPaths.has(path)) {
      response.writeHead(404).end();
      return;
    }
    if (request.method !== "GET") {
      response.writeHead(405, { Allow: "GET" }).end();
      return;
    }
    try {
      const data = await readFile(join(directory, "public", path.slice(1)));
      const body = path === "/festival/index.html"
        ? data.toString().replace("Solid Cloud 축제 공지 · 조회 전용", "로컬 검증용 예시 공지")
        : data;
      response.writeHead(200, { "Content-Type": types[extname(path)] }).end(body);
    } catch {
      response.writeHead(404).end();
    }
  });
}

module.exports = { createReviewServer };
if (require.main === module) {
  const [, , bundle, requestedPort = "18766"] = process.argv;
  if (!bundle) throw new Error("Supply a path from build_review_site.py.");
  const server = createReviewServer(bundle);
  server.listen(Number(requestedPort), "127.0.0.1", () => {
    console.log("http://127.0.0.1:" + server.address().port + "/");
  });
}
