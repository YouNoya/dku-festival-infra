const { ORIGIN, owner: productionOwner } = require("../lib/festival-owner.js");
const { liveRoute } = require("./festival-route.js");
const { trialIsBusy } = require("./s1-control.js");
const { writeLive } = require("../lib/s1-relay.js");

const SUBMISSION_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

function respond(res, status, body) {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Cache-Control", "no-store");
  res.end(JSON.stringify(body));
}

function readDraft(raw) {
  const data = typeof raw === "string" || Buffer.isBuffer(raw) ? JSON.parse(raw) : raw;
  if (typeof data?.title !== "string" || typeof data.body !== "string" || typeof data.urgent !== "boolean"
      || typeof data.submission_id !== "string" || !SUBMISSION_ID.test(data.submission_id)) return null;
  const title = data.title.trim();
  const body = data.body.trim();
  if (!title || title.length > 110 || !body || body.length > 5000
      || /[\u0000-\u001f\u007f]/u.test(title) || body.includes("\u0000")) return null;
  return { submission_id: data.submission_id, title, body, urgent: data.urgent };
}

function createAdmin({ owner = productionOwner, trialBusy = trialIsBusy, route = liveRoute, publish = writeLive }) {
  return async (req, res) => {
    if (req.method !== "POST") {
      res.setHeader("Allow", "POST");
      return respond(res, 405, { error: "method" });
    }
    if (!owner.configured) return respond(res, 503, { error: "unavailable" });
    if (!owner.signedIn(req.headers)) return respond(res, 401, { error: "access" });
    if (req.headers.origin !== ORIGIN) return respond(res, 403, { error: "origin" });
    let draft;
    try {
      draft = readDraft(req.body);
    } catch {
      return respond(res, 400, { error: "input" });
    }
    if (!draft) return respond(res, 400, { error: "input" });
    let target;
    try {
      if (await trialBusy()) return respond(res, 409, { error: "trial_running" });
      target = await route();
    } catch {
      return respond(res, 503, { error: "unavailable" });
    }
    if (!target) return respond(res, 503, { error: "unavailable" });
    try {
      const result = await publish(target, draft);
      if (result.status === 201 && Number.isSafeInteger(result.body?.id) && result.body.id > 0) {
        return respond(res, 201, { id: result.body.id });
      }
      if (result.status === 409) return respond(res, 409, { error: "check_list" });
    } catch {
      // A transport failure can arrive after PostgreSQL has committed the notice.
    }
    return respond(res, 502, { error: "check_list" });
  };
}

module.exports = createAdmin({});
module.exports.createAdmin = createAdmin;
