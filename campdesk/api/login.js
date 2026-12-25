// POST {user, password} -> session cookie (12 hours)
const lib = require("./_lib");

const tries = new Map(); // address -> [time of each wrong try]
const WINDOW = 10 * 60e3, LIMIT = 8;

module.exports = async (req, res) => {
  if (req.method !== "POST") return lib.send(res, 405, { message: "Use POST" });
  const from = String(req.headers["x-forwarded-for"] || "").split(",")[0].trim() || "?";
  const recent = (tries.get(from) || []).filter((t) => Date.now() - t < WINDOW);
  if (recent.length >= LIMIT) return lib.send(res, 429, { message: "Too many wrong tries. Wait 10 minutes and try again." });
  let body = {};
  try { body = await lib.readBody(req); } catch { /* not JSON: treated as an empty form */ }
  const login = lib.checkLogin(body.user, body.password);
  if (!login) {
    tries.set(from, [...recent, Date.now()]);
    if (tries.size > 5000) tries.clear();
    await new Promise((ok) => setTimeout(ok, 600));
    return lib.send(res, 401, { message: "Wrong login name or password." });
  }
  tries.delete(from);
  lib.send(res, 200, { ok: true, user: login.name }, { "Set-Cookie": lib.sessionCookie(login) });
};
