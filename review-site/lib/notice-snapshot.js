const MAX_BYTES = 256 * 1024;
const MAX_NOTICES = 100;
const ID_OFFSET = 1000000;

function parseSnapshot(value) {
  const items = value?.notices;
  if (!Array.isArray(items) || items.length > MAX_NOTICES
      || Buffer.byteLength(JSON.stringify(value)) > MAX_BYTES) {
    throw new Error("Invalid notice snapshot size");
  }
  const seen = new Set();
  const notices = items.map(item => {
    const { id, title, body, created_at } = item ?? {};
    if (!Number.isSafeInteger(id) || id <= 0 || id > Number.MAX_SAFE_INTEGER - ID_OFFSET
        || seen.has(id) || typeof title !== "string" || !title.trim() || title.length > 120
        || typeof body !== "string" || !body.trim() || body.length > 10000
        || typeof created_at !== "string" || !/^\d{4}-\d{2}-\d{2}T/.test(created_at)
        || !Number.isFinite(Date.parse(created_at))) {
      throw new Error("Invalid notice in snapshot");
    }
    seen.add(id);
    return { id, title, body, created_at };
  });
  return { notices };
}

function publicNotices(snapshot) {
  const published = snapshot.notices.map(notice => ({ ...notice, id: ID_OFFSET + notice.id }));
  return published.sort(
    (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || b.id - a.id
  );
}

module.exports = { MAX_BYTES, parseSnapshot, publicNotices };
