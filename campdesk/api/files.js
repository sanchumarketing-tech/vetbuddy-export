// GET -> the units this login may see and today's files (no phone numbers in this answer)
const lib = require("./_lib");

module.exports = (req, res) => {
  const login = lib.session(req);
  if (!login) return lib.send(res, 401, { message: "Signed out" });
  const m = lib.manifest(), day = lib.campDay(), units = lib.unitsOf(login);
  lib.send(res, 200, {
    user: login.name, day, now: Date.now(), units,
    themes: { AM: m.themes[day + " AM"] || "", PM: m.themes[day + " PM"] || "" },
    files: m.files.filter((f) => f.day === day && units.includes(f.unit))
      .map(({ id, slot, unit, name, count, other }) => ({ id, slot, unit, name, count, other })),
  });
};
