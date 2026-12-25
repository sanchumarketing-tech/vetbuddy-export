// GET -> a fingerprint of the published files, so the publishing job can tell whether something is new
const lib = require("./_lib");

module.exports = (req, res) => lib.send(res, 200, { app: "campdesk", version: lib.manifest().version });
