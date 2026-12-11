const { parseSnapshot } = require("./notice-snapshot.js");
const PATHNAME = "review/solid-cloud-public-notices.json";

async function readNotices() {
  if (!process.env.BLOB_STORE_ID && !process.env.BLOB_READ_WRITE_TOKEN) throw new Error("Notice store is unavailable");
  const { get } = require("@vercel/blob");
  const result = await get(PATHNAME, { access: "private", useCache: false });
  if (result?.statusCode !== 200 || !result.stream) throw new Error("Notice store read failed");
  return parseSnapshot(await new Response(result.stream).json());
}

async function writeNotices(snapshot) {
  const { put } = require("@vercel/blob");
  await put(PATHNAME, JSON.stringify(snapshot), {
    access: "private", contentType: "application/json", addRandomSuffix: false, allowOverwrite: true,
  });
}

module.exports = { readNotices, writeNotices };
