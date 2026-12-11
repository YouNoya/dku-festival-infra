const { ORIGIN, owner } = require("../lib/festival-owner.js");

function createSession(account) {
  return (req, res) => {
    res.setHeader("Cache-Control", "private, no-store");
    res.setHeader("Content-Type", "application/json; charset=utf-8");
    res.setHeader("Vary", "Cookie");
    function respond(status, data) {
      res.statusCode = status;
      res.end(JSON.stringify(data));
    }

    if (req.method === "GET") return respond(200, { signedIn: account.signedIn(req.headers) });
    if (req.method !== "POST" && req.method !== "DELETE") {
      res.setHeader("Allow", "GET, POST, DELETE");
      return respond(405, { error: "method" });
    }
    if (req.headers.origin !== ORIGIN) return respond(403, { error: "origin" });
    if (req.method === "DELETE") {
      res.setHeader("Set-Cookie", account.clearCookie);
      return respond(200, { signedIn: false });
    }
    if (!account.configured) return respond(503, { error: "unavailable" });

    let body;
    try {
      body = typeof req.body === "string" || Buffer.isBuffer(req.body) ? JSON.parse(req.body) : req.body;
    } catch {
      return respond(400, { error: "input" });
    }
    const cookie = account.login(body?.password);
    if (!cookie) return respond(401, { error: "access" });
    res.setHeader("Set-Cookie", cookie);
    return respond(200, { signedIn: true });
  };
}

module.exports = createSession(owner);
module.exports.createSession = createSession;
