// GET ?id=... -> the Excel file. A plain link, so it also works inside phone browsers.
const lib = require("./_lib");

module.exports = (req, res) => {
  const login = lib.session(req);
  if (!login) { res.statusCode = 302; res.setHeader("Location", "/"); res.setHeader("Cache-Control", "no-store"); return res.end(); }
  const id = new URL(req.url, "http://x").searchParams.get("id") || "";
  const f = lib.manifest().files.find((x) => x.id === id);
  const data = f && lib.unitsOf(login).includes(f.unit) ? lib.readPacked(f.id) : null;
  if (!data) return lib.send(res, 404, { message: "This file is no longer available. Open the page again to see today's files." });
  res.statusCode = 200;
  res.setHeader("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
  res.setHeader("Content-Disposition", `attachment; filename="${f.name.replace(/[^\w .()-]/g, "_")}"`);
  res.setHeader("Content-Length", data.length);
  res.setHeader("Cache-Control", "no-store");
  res.end(data);
};
