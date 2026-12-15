/* Admin helpers (not needed for daily use) */
function buildGuideSheets() { writeHowItWorks(); refreshSummary(); }
/* One-off: add MADURAI / TRICHY VET ON WHEELS (run once) */
function addMaduraiTrichyVow() {
  var ss = SpreadsheetApp.getActive(), st = ss.getSheetByName(SH.SETTINGS);
  var n = Math.max(st.getLastRow() - 2, 1), v = st.getRange(3, 1, n, 12).getValues();
  // 1. units list: insert the two VOW units after CBE VET ON WHEELS, TRICHY clinic (hidden until it starts billing)
  var units = v.map(function (r) { return [r[0], r[1]]; }).filter(function (r) { return String(r[0]).trim() !== ''; });
  var names = units.map(function (r) { return String(r[0]).trim().toUpperCase(); });
  var add = [['MADURAI VET ON WHEELS', 'Y'], ['TRICHY VET ON WHEELS', 'Y']].filter(function (r) { return names.indexOf(r[0]) < 0; });
  var at = names.indexOf('CBE VET ON WHEELS') + 1 || units.length;
  units = units.slice(0, at).concat(add).concat(units.slice(at));
  if (names.indexOf('TRICHY') < 0) units.push(['TRICHY', 'N']);
  // 2. clinic map: Madurai -> MADURAI VET ON WHEELS, Trichy keywords
  var cm = v.map(function (r) { return [r[3], r[4], r[5]]; }).filter(function (r) { return String(r[0]).trim() !== ''; });
  cm.forEach(function (r) { if (String(r[1]).trim().toUpperCase() === 'MADURAI') r[2] = 'MADURAI VET ON WHEELS'; });
  ['Trichy', 'Tiruchirappalli', 'Tiruchy'].forEach(function (k) {
    if (!cm.some(function (r) { return String(r[0]).trim().toLowerCase() === k.toLowerCase(); })) cm.push([k, 'TRICHY', 'TRICHY VET ON WHEELS']);
  });
  var rows = Math.max(units.length, cm.length, n);
  ensureSize_(st, rows + 3, 15);
  st.getRange(3, 1, rows, 2).clearContent(); st.getRange(3, 4, rows, 3).clearContent();
  st.getRange(3, 1, units.length, 2).setValues(units);
  st.getRange(3, 4, cm.length, 3).setValues(cm);
  Logger.log('Units: ' + units.map(function (r) { return r[0] + ':' + r[1]; }).join(', '));
  Logger.log('Clinic map: ' + cm.map(function (r) { return r.join('/'); }).join(', '));
  writeHowItWorks();
  Logger.log(reapplyVowSplit_().msg);
}

function coverage() {
  var ss = SpreadsheetApp.getActive(), C = CoreFactory(), f = function (n, c) { var o = {}; readVowList_(ss, n, c).forEach(function (r) { o[r[0]] = 1; }); return Object.keys(o).map(Number).sort().map(function (d) { return C.ymd(d).m + '/' + C.ymd(d).d; }).join(' '); };
  Logger.log('VBINV ' + f(SH.VOWI, 7)); Logger.log('GFBILLS ' + f(SH.VOWB, 10));
  var u = {}; readTable_(ss, SH.DATA, 6).forEach(function (r) { if (+r[0] >= 46296 && /VET ON WHEELS/.test(r[1])) { var k = C.monthKey(+r[0]) + ' ' + r[1]; u[k] = Math.round((u[k] || 0) + (+r[2] || 0) + (+r[3] || 0) + (+r[5] || 0)); } });
  Logger.log('VOWTOT ' + JSON.stringify(u));
}
