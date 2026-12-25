const lib = require("./_lib");

module.exports = (req, res) => {
  if (req.method !== "POST") return lib.send(res, 405, { message: "Use POST" });
  lib.send(res, 200, { ok: true }, { "Set-Cookie": lib.clearCookie() });
};
