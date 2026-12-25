// Shared code of the Camp Desk functions (not a URL itself: the name starts with _).
// The day's files are packed by tools/camp_portal.py into api/_data, encrypted (AES-256-GCM). The key is only in the
// environment of the published version (CAMP_KEY), never in the repository.
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const COOKIE = "camp_session";
const MAX_AGE = 12 * 3600; // seconds
const DIRS = [path.join(process.cwd(), "api", "_data"), path.join(__dirname, "_data")];

function readPacked(name) {
  if (!/^[a-z0-9]{1,40}$/.test(name)) return null;
  const file = DIRS.map((d) => path.join(d, name + ".bin")).find((f) => fs.existsSync(f));
  if (!file || !process.env.CAMP_KEY) return null;
  const b = fs.readFileSync(file);
  const d = crypto.createDecipheriv("aes-256-gcm", Buffer.from(process.env.CAMP_KEY, "hex"), b.subarray(0, 12));
  d.setAAD(Buffer.from(name));
  d.setAuthTag(b.subarray(b.length - 16));
  return Buffer.concat([d.update(b.subarray(12, b.length - 16)), d.final()]);
}

let cached;
function manifest() {
  if (!cached) {
    const b = readPacked("manifest");
    cached = b ? JSON.parse(b.toString("utf8")) : { version: "", files: [], logins: [], units: [], themes: {} };
  }
  return cached;
}

const sign = (text) => crypto.createHmac("sha256", process.env.SESSION_KEY || "").update(text).digest("base64url");
const same = (a, b) => {
  const x = Buffer.from(String(a)), y = Buffer.from(String(b));
  return x.length === y.length && crypto.timingSafeEqual(x, y);
};
const clean = (s) => String(s || "").trim().toLowerCase();

function hashPassword(password, salt) {
  return crypto.scryptSync(clean(password), Buffer.from(salt, "hex"), 32, { N: 16384, r: 8, p: 1 }).toString("hex");
}

// login name + password -> the login, or null (a wrong name takes as long as a wrong password)
function checkLogin(user, password) {
  const l = manifest().logins.find((x) => clean(x.name) === clean(user));
  const ok = same(hashPassword(password, l ? l.salt : "00".repeat(16)), l ? l.hash : "0".repeat(64));
  return l && ok ? l : null;
}

const passwordMark = (l) => l.hash.slice(0, 12); // a changed password ends the old sign-ins

function sessionCookie(l) {
  const body = Buffer.from(JSON.stringify({ u: l.name, p: passwordMark(l), e: Math.floor(Date.now() / 1000) + MAX_AGE })).toString("base64url");
  return `${COOKIE}=${body}.${sign(body)}; Path=/; Max-Age=${MAX_AGE}; HttpOnly; Secure; SameSite=Strict`;
}
const clearCookie = () => `${COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Strict`;

// the signed-in login, or null. The login must still be in today's list with the same password.
function session(req) {
  if (!process.env.SESSION_KEY) return null;
  const raw = String(req.headers.cookie || "").split(";").map((p) => p.trim()).find((p) => p.startsWith(COOKIE + "="));
  const [body, mac] = raw ? raw.slice(COOKIE.length + 1).split(".") : [];
  if (!body || !mac || !same(mac, sign(body))) return null;
  let s;
  try { s = JSON.parse(Buffer.from(body, "base64url").toString("utf8")); } catch { return null; }
  if (!(s.e > Date.now() / 1000)) return null;
  const l = manifest().logins.find((x) => x.name === s.u);
  return l && passwordMark(l) === s.p ? l : null;
}

const unitsOf = (l) => manifest().units.filter((u) => !l.units.length || l.units.includes(u));

// The camp day in India. It changes at 6:00 AM, so the evening file stays there for people working past midnight.
function campDay(ms = Date.now()) {
  return new Date(ms + 5.5 * 3600e3 - 6 * 3600e3).toISOString().slice(0, 10);
}

function send(res, status, body, headers = {}) {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Cache-Control", "no-store");
  for (const [k, v] of Object.entries(headers)) res.setHeader(k, v);
  res.end(JSON.stringify(body));
}

async function readBody(req) {
  if (req.body !== undefined) return typeof req.body === "object" && req.body ? req.body : JSON.parse(req.body || "{}");
  let text = "";
  for await (const chunk of req) { text += chunk; if (text.length > 5000) return {}; }
  return JSON.parse(text || "{}");
}

module.exports = { manifest, readPacked, checkLogin, session, sessionCookie, clearCookie, unitsOf, campDay, send, readBody, clean };
