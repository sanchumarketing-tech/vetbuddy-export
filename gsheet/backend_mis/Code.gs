/* ===================================================================
   BACKEND MIS REPORT  (day -1, no database)                                       7 Dec 2026
   Agent-wise backend report (appointments booked, VetBuddy status, visited, revenue) from two SharePoint files
   (Sales Reports Sanchu library, SalesTeam site). Corefactor call data is NOT used.
     Appointment Status Archive /  VetBuddy_AppointmentStatus_<day>.xlsx      every VetBuddy appointment of that day + status
     CRM Upload (or CRM Archive) / VetBuddy_GoodsServices_MTD_<from>_to_<to>.xlsx   the Sales Report file (bills)
   One tab: Agent Wise Report - per backend agent: appointments, VetBuddy status, visited, visit revenue. Day -1.
   Change the yellow Period cell - the tab rebuilds.
   Hidden tabs: Agents (VetBuddy login -> agent; front-desk logins Include = No), Run Log, Appt Data, Bills Cache, Lists.

   Rules
   - Appointments are counted on the APPOINTMENT day, for the agent whose VetBuddy login created them (Created By).
     Status from VetBuddy: Completed (Check Out / Completed), No Show, Cancelled, Others (waiting / attending / pending).
   - Visited = that customer (phone) has a VetBuddy bill on the appointment day (Sales Report file).
     Revenue = Net Sales - Net Return of those bills, split by the Billed Clinic (same as the Sales Report units).
   - Day -1: every morning yesterday is added and the day before is recalculated (late files / late bills).
     If yesterday's files are not in SharePoint yet, it tries again every hour until 6 PM.

   OWNER SETUP (once):
     1. Extensions > Apps Script > paste this file > Save > reload the sheet.
     2. Menu Backend MIS > 1. Set SharePoint login (the same Azure app values as the Sales Report sheet) > Allow.
     3. Menu Backend MIS > 2. Full rebuild (every day since 1 Nov 2026).
     4. Menu Backend MIS > 3. Turn ON daily refresh (9:30 AM).
   =================================================================== */

var BM = {
  TZ: 'Asia/Kolkata',
  START: '2026-11-01',
  SITE: 'sanchuhospital.sharepoint.com:/sites/SalesTeam',
  LIBRARY: 'Sales Reports Sanchu',
  AP_FOLDER: 'Appointment Status Archive',
  VB_FOLDERS: ['CRM Upload', 'CRM Archive'],
  AP_RE: /^VetBuddy_AppointmentStatus_(\d{4}-\d{2}-\d{2})\.xlsx$/i,
  CR_RE: /^VetBuddy_AppointmentsCreated_(\d{4}-\d{2}-\d{2})\.xlsx$/i,   // 9 Dec 2026: appointments created that day
  VB_RE: /^VetBuddy_GoodsServices_MTD_(\d{4}-\d{2}-\d{2})_to_(\d{4}-\d{2}-\d{2})\.xlsx$/i,
  SHEETJS: 'https://cdn.jsdelivr.net/npm/xlsx@0.18.5/dist/xlsx.full.min.js',
  RUN_HOUR: 9, RUN_MIN: 30, LAST_RETRY_HOUR: 18,
  FONT: 'Arial'
};
// backend agents and their VetBuddy logins (from the Call Desk agent list)
var PREFILL = [];   // [name, team, 'login1,login2']

var T = { AG: 'Agent Wise Report', DW: 'Date Wise Report', CB: 'Created vs Booked', AGT: 'Agents', LOG: 'Run Log', AD: 'Appt Data', CD: 'Created Data', BC: 'Bills Cache', LISTS: 'Lists' };
var ORDER = [T.AG, T.DW, T.CB, T.AGT, T.LOG, T.AD, T.CD, T.BC, T.LISTS];
var HIDDEN = [T.AGT, T.LOG, T.AD, T.CD, T.BC, T.LISTS];
// tabs made by earlier versions of this script - removed
var OLD_TABS = ['Appointment Report', 'Appointment List', 'Charts', 'Inbound Report', 'Outbound Report', 'Inbound Hourly', 'Outbound Hourly',
  'Not Connected List', 'Visited List', 'Agg', 'Missed Data', 'Visit Data', 'Calls'];
var BC_H = ['File', 'Phone|Date', 'Amount', 'Units (json)'];
var LIMIT_MS = 240000;   // stop and continue in a fresh run after 4 minutes (Google stops a run at 6)
var REPORTS = [T.AG, T.DW, T.CB];

var AD_H = ['Appt Date', 'Appt Time', 'Appointment ID', 'Created By', 'Client', 'Patient', 'Phone', 'Status', 'Status Group',
  'Appointment Type', 'Clinic', 'Visited', 'Bill Amount', 'Billed Unit', 'Creation Time'];
var A = { D: 0, TM: 1, ID: 2, BY: 3, CL: 4, PT: 5, PH: 6, ST: 7, SG: 8, TY: 9, UN: 10, VIS: 11, AMT: 12, BU: 13, CR: 14 };
var AGT_H = ['Source', 'ID', 'Agent Name (edit)', 'Team (edit)', 'Include (Yes / No)', 'Records (last 30 days)', 'Last Seen'];
var SRC_CF = 'Corefactor number', SRC_VB = 'VetBuddy login';

var PERIODS = ['Yesterday', 'Last 7 days', 'This month', 'Last month', 'Salary month', 'Last salary month', 'All data', 'Custom range'];
// salary month (9 Dec 2026): 21st of a month to the 20th of the next, e.g. 21 Nov - 20 Dec
function bmSalary_(ymd) {
  var d = +ymd.slice(8, 10), m1 = ymd.slice(0, 8) + '21';
  var f = d >= 21 ? m1 : bmAdd_(ymd.slice(0, 8) + '01', -1).slice(0, 8) + '21';
  var n = bmAdd_(f.slice(0, 8) + '28', 7).slice(0, 8) + '20';
  return { f: f, t: n };
}
var SG = ['Completed', 'No Show', 'Cancelled', 'Others'];
var ALL_AG = 'All agents', ALL_UNITS = 'All units', ALL_PROC = 'All processes';
// unit of an appointment: where the customer was billed (visited), else the clinic it was booked at
function bmApUnit_(r) { return r[A.VIS] === 'Yes' && String(r[A.BU]).trim() ? String(r[A.BU]).trim() : String(r[A.UN]).trim(); }
var C = { title: '#1f3864', head: '#1f4e78', headTxt: '#ffffff', sec: '#d9e1f2', yellow: '#fff2cc', total: '#e2efda', note: '#595959', band: '#f7f9fc' };
var IND_FMT = '[>=10000000]##\\,##\\,##\\,##0;[>=100000]##\\,##\\,##0;##,##0';

// =================================================================== menu
function onOpen() {
  SpreadsheetApp.getUi().createMenu('Backend MIS')
    .addItem('1. Set SharePoint login', 'bmSetLogin')
    .addItem('2. Full rebuild (every day since 1 Nov 2026)', 'bmFullRebuild')
    .addItem('3. Turn ON daily refresh (9:30 AM)', 'bmDailyOn')
    .addSeparator()
    .addItem('Refresh now (yesterday + day before)', 'bmRefreshNow')
    .addItem('Rebuild report tabs only', 'bmRebuildReports')
    .addItem('Turn OFF daily refresh', 'bmDailyOff')
    .addItem('Status', 'bmStatus')
    .addToUi();
  try { bmEnsureTabs_(); } catch (e) {}
}

function bmSetLogin() {
  if (ScriptApp.requireAllScopes) ScriptApp.requireAllScopes(ScriptApp.AuthMode.FULL);
  var ui = SpreadsheetApp.getUi(), p = PropertiesService.getScriptProperties();
  var keys = [['SP_TENANT_ID', 'Directory (tenant) ID'], ['SP_CLIENT_ID', 'Application (client) ID'], ['SP_CLIENT_SECRET', 'Client secret VALUE']];
  for (var i = 0; i < keys.length; i++) {
    var r = ui.prompt('SharePoint login (' + (i + 1) + '/3)', keys[i][1] + ' of the Azure app "VetBuddy Export" (same as the Sales Report sheet)' +
      (p.getProperty(keys[i][0]) ? '\n(already set - leave empty to keep it)' : ''), ui.ButtonSet.OK_CANCEL);
    if (r.getSelectedButton() !== ui.Button.OK) return;
    var v = r.getResponseText().trim();
    if (v) p.setProperty(keys[i][0], v);
  }
  bmEnsureTabs_();
  try { var g = bmGraph_(); var n = bmList_(g, BM.AP_FOLDER, BM.AP_RE).length; ui.alert('SharePoint login works. Appointment Status files found: ' + n); }
  catch (e) { ui.alert('SharePoint login did NOT work:\n' + e.message); }
}

function bmFullRebuild() {
  bmEnsureTabs_();
  var ss = SpreadsheetApp.getActive();
  [T.AD].forEach(function (n) { var sh = ss.getSheetByName(n); if (sh.getLastRow() > 1) sh.getRange(2, 1, sh.getLastRow() - 1, sh.getLastColumn()).clearContent(); });
  bmStart_(BM.START, 'FULL REBUILD');
}
function bmRefreshNow() { bmDaily(); try { SpreadsheetApp.getActive().toast('Backend MIS refreshed', 'Backend MIS', 5); } catch (e) {} }
function bmDaily() { var y = bmYesterday_(), f = bmAdd_(y, -1); bmStart_(f < BM.START ? BM.START : f, 'DAILY'); }
function bmRetry() { bmClearTrig_('bmRetry'); bmDaily(); }
function bmStart_(from, mode) {
  var p = PropertiesService.getScriptProperties();
  p.setProperty('BM_CURSOR', from + '|' + mode); p.deleteProperty('BM_STATS');
  bmContinue();
}

// Works day by day from the saved cursor up to yesterday. Out of time -> books itself again in 1 minute.
function bmContinue() {
  var lock = LockService.getScriptLock(); if (!lock.tryLock(30000)) return;
  var ss = SpreadsheetApp.getActive();
  try {
    bmClearTrig_('bmContinue');
    var p = PropertiesService.getScriptProperties(), cur = (p.getProperty('BM_CURSOR') || '').split('|');
    if (!cur[0]) return;
    bmEnsureTabs_();
    var t0 = Date.now(), y = bmYesterday_(), d = cur[0], mode = cur[1] || 'DAILY';
    var st = JSON.parse(p.getProperty('BM_STATS') || '{"from":"","days":0,"appts":0,"missing":[]}');
    if (!st.from) st.from = d;
    var g = bmGraph_();
    var files = { ap: bmIndex_(bmList_(g, BM.AP_FOLDER, BM.AP_RE)), vb: bmVbFiles_(g) };
    var bills = {}, adSh = ss.getSheetByName(T.AD), ad = bmReadAd_(), byDay = {};
    ad.forEach(function (r) { (byDay[r[A.D]] = byDay[r[A.D]] || []).push(r); });
    var pause = function () {   // save what is done, carry on in a fresh run in 1 minute
      bmWriteAd_(adSh, byDay);
      p.setProperty('BM_CURSOR', d + '|' + mode); p.setProperty('BM_STATS', JSON.stringify(st));
      ScriptApp.newTrigger('bmContinue').timeBased().after(60 * 1000).create();
    };
    while (d <= y) {
      if (Date.now() - t0 > LIMIT_MS) { pause(); return; }
      var ait = files.ap[d];
      if (ait) {
        var mk = d.slice(0, 7);
        if (!bills[mk]) {
          var bf = files.vb[mk];
          if (bf && !bmBillsCached_(bf) && Date.now() - t0 > 60000) { pause(); return; }   // a big Sales Report file gets a fresh run
          bills[mk] = bmBills_(bf);
        }
        var appts = bmParseAp_(bmDownload_(ait).getBytes(), d, bills[mk]);
        byDay[d] = appts;
        st.appts += appts.length;
        if (!bills[mk].has[d]) st.missing.push('bills ' + d);
      } else st.missing.push('appointments ' + d);
      st.days++;
      d = bmAdd_(d, 1);
    }
    bmWriteAd_(adSh, byDay);
    try { bmLoadCreated_(g, mode === 'DAILY' ? st.from : BM.START, y); } catch (e) { st.missing.push('created ' + String(e.message || e).slice(0, 60)); }
    p.deleteProperty('BM_CURSOR'); p.deleteProperty('BM_STATS');
    bmUpdateAgents_();
    var now = Utilities.formatDate(new Date(), BM.TZ, 'dd-MMM-yyyy hh:mm a');
    var miss = st.missing.filter(function (x) { return x.indexOf(y) >= 0; });
    p.setProperty('BM_LAST', JSON.stringify({ at: now, upto: y, days: st.days, appts: st.appts, missing: miss.join(', ') }));
    bmRebuildAll_();
    ss.getSheetByName(T.LOG).appendRow([now, mode, bmFmtD_(st.from) + ' to ' + bmFmtD_(y), st.days, st.appts,
      st.missing.length ? 'Not in SharePoint yet: ' + st.missing.slice(-12).join(', ') : 'OK']);
    // yesterday's files late -> try again in an hour (until 6 PM)
    if (mode === 'DAILY' && miss.length && Number(Utilities.formatDate(new Date(), BM.TZ, 'H')) < BM.LAST_RETRY_HOUR) {
      bmClearTrig_('bmRetry'); ScriptApp.newTrigger('bmRetry').timeBased().after(60 * 60 * 1000).create();
    }
  } catch (e) {
    ss.getSheetByName(T.LOG).appendRow([Utilities.formatDate(new Date(), BM.TZ, 'dd-MMM-yyyy hh:mm a'), 'ERROR', '', '', '', String(e.message || e).slice(0, 400)]);
    throw e;
  } finally { lock.releaseLock(); }
}

function bmRebuildReports() { bmEnsureTabs_(); bmUpdateAgents_(); bmRebuildAll_(); }
function bmDailyOn() {
  bmClearTrig_('bmDaily');
  ScriptApp.newTrigger('bmDaily').timeBased().atHour(BM.RUN_HOUR).nearMinute(BM.RUN_MIN).everyDays(1).inTimezone(BM.TZ).create();
  SpreadsheetApp.getUi().alert('Daily refresh is ON (about 9:30 AM; if yesterday\'s files are late it tries again every hour until 6 PM).');
}
function bmDailyOff() { bmClearTrig_('bmDaily'); bmClearTrig_('bmRetry'); SpreadsheetApp.getUi().alert('Daily refresh is OFF.'); }
function bmStatus() {
  var p = PropertiesService.getScriptProperties(), l = JSON.parse(p.getProperty('BM_LAST') || '{}');
  var on = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'bmDaily'; });
  SpreadsheetApp.getUi().alert('SharePoint login: ' + (p.getProperty('SP_CLIENT_SECRET') ? 'set' : 'NOT SET') + '\nDaily refresh: ' + (on ? 'ON' : 'OFF') +
    '\nLast refresh: ' + (l.at || '-') + '\nData up to: ' + (l.upto ? bmFmtD_(l.upto) : '-') + (l.missing ? '\nNot in SharePoint yet: ' + l.missing : ''));
}
function bmClearTrig_(fn) { ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === fn) ScriptApp.deleteTrigger(t); }); }

// =================================================================== SharePoint
function bmToken_() {
  var p = PropertiesService.getScriptProperties();
  var t = p.getProperty('SP_TENANT_ID'), id = p.getProperty('SP_CLIENT_ID'), sec = p.getProperty('SP_CLIENT_SECRET');
  if (!t || !id || !sec) throw new Error('SharePoint login not set. Menu Backend MIS > 1. Set SharePoint login.');
  var r = UrlFetchApp.fetch('https://login.microsoftonline.com/' + encodeURIComponent(t) + '/oauth2/v2.0/token', {
    method: 'post', muteHttpExceptions: true,
    payload: { client_id: id, client_secret: sec, scope: 'https://graph.microsoft.com/.default', grant_type: 'client_credentials' }
  });
  var j = JSON.parse(r.getContentText());
  if (!j.access_token) throw new Error('Microsoft login failed: ' + String(j.error_description || j.error || r.getResponseCode()).split('\r')[0]);
  return j.access_token;
}
function bmGraph_() {
  var token = bmToken_();
  var site = bmGet_('https://graph.microsoft.com/v1.0/sites/' + BM.SITE + '?$select=id', token);
  var drives = bmGet_('https://graph.microsoft.com/v1.0/sites/' + site.id + '/drives?$select=id,name,webUrl', token).value || [];
  var d = drives.filter(function (x) { return x.name === BM.LIBRARY || decodeURIComponent(String(x.webUrl).split('/').pop()) === BM.LIBRARY; })[0];
  if (!d) throw new Error('Library "' + BM.LIBRARY + '" not found.');
  return { token: token, drive: d.id };
}
function bmGet_(url, token) {
  var c = 0;
  for (var i = 0; i < 3; i++) {
    var r = UrlFetchApp.fetch(url, { headers: { Authorization: 'Bearer ' + token }, muteHttpExceptions: true });
    c = r.getResponseCode();
    if (c === 200) return JSON.parse(r.getContentText());
    if (c === 404) return { value: [] };
    if (c !== 429 && c < 500) throw new Error('SharePoint ' + c + ': ' + r.getContentText().slice(0, 300));
    Utilities.sleep(4000 * (i + 1));
  }
  throw new Error('SharePoint not answering (' + c + ')');
}
function bmList_(g, folder, re) {
  var url = 'https://graph.microsoft.com/v1.0/drives/' + g.drive + '/root:/' + encodeURIComponent(folder) + ':/children?$top=999', items = [];
  while (url) { var j = bmGet_(url, g.token); items = items.concat(j.value || []); url = j['@odata.nextLink']; }
  return items.filter(function (it) { return it.file && re.test(it.name); });
}
function bmIndex_(items) {   // day -> newest file
  var o = {};
  items.forEach(function (it) { var m = it.name.match(/(\d{4}-\d{2}-\d{2})/); if (!o[m[1]] || it.lastModifiedDateTime > o[m[1]].lastModifiedDateTime) o[m[1]] = it; });
  return o;
}
// month (yyyy-MM) -> the Sales Report file that starts on the 1st and reaches furthest in that month
function bmVbFiles_(g) {
  var o = {};
  BM.VB_FOLDERS.forEach(function (f) {
    bmList_(g, f, BM.VB_RE).forEach(function (it) {
      var m = it.name.match(BM.VB_RE), mk = m[1].slice(0, 7);
      if (m[1].slice(8) !== '01' || m[2].slice(0, 7) !== mk) return;
      it.to = m[2];
      if (!o[mk] || it.to > o[mk].to || (it.to === o[mk].to && it.lastModifiedDateTime > o[mk].lastModifiedDateTime)) o[mk] = it;
    });
  });
  return o;
}
function bmDownload_(item) {
  var r = UrlFetchApp.fetch(item['@microsoft.graph.downloadUrl'], { muteHttpExceptions: true });
  if (r.getResponseCode() !== 200) throw new Error('Download of ' + item.name + ' failed: HTTP ' + r.getResponseCode());
  return r.getBlob();
}
var BM_XLSX_ = null;
function bmXlsx_() {
  if (BM_XLSX_) return BM_XLSX_;
  var src = UrlFetchApp.fetch(BM.SHEETJS).getContentText();
  BM_XLSX_ = new Function('exports', 'module', 'define', 'require', src + '\n;return XLSX;')();
  if (!BM_XLSX_ || !BM_XLSX_.read) throw new Error('Could not load the Excel reader (SheetJS).');
  return BM_XLSX_;
}
// fast read: dense sheet, values only (no text formatting / styles)
function bmAoa_(bytes) {
  var X = bmXlsx_(), wb = X.read(Utilities.base64Encode(bytes), { type: 'base64', dense: true, cellDates: false, cellText: false,
    cellHTML: false, cellFormula: false, cellStyles: false, cellNF: false });
  var ws = wb.Sheets[wb.SheetNames[0]], data = Array.isArray(ws) ? ws : (ws['!data'] || null);
  if (!data) return X.utils.sheet_to_json(ws, { header: 1, raw: true, defval: '' });
  var out = [];
  for (var i = 0; i < data.length; i++) {
    var row = data[i], r = [];
    if (row) for (var j = 0; j < row.length; j++) r.push(row[j] && row[j].v != null ? row[j].v : '');
    out.push(r);
  }
  return out;
}

// =================================================================== reading the files
function bmCol_(head, names) {
  var h = head.map(function (x) { return String(x).trim().toLowerCase(); });
  for (var i = 0; i < names.length; i++) { var k = h.indexOf(names[i].toLowerCase()); if (k >= 0) return k; }
  return -1;
}
function bmPhone_(v) { var s = String(v == null ? '' : v).replace(/\.0+$/, '').replace(/\D/g, ''); return s.length >= 10 ? s.slice(-10) : ''; }
function bmSecs_(v) {
  var s = String(v == null ? '' : v).trim(); if (!s) return 0;
  var m = s.match(/^(\d+):(\d{1,2}):(\d{1,2})$/); if (m) return +m[1] * 3600 + +m[2] * 60 + +m[3];
  return Math.round(Number(s) || 0);
}
function bmBillsKey_(item) { return item.name + ' @ ' + item.lastModifiedDateTime; }
function bmBillsCached_(item) {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.BC);
  return sh.getLastRow() > 1 && sh.getRange(2, 1).getValue() !== '' && sh.getRange(2, 1, sh.getLastRow() - 1, 1).getValues().some(function (r) { return r[0] === bmBillsKey_(item); });
}
// bills of one Sales Report file, read once and kept in the hidden Bills Cache tab (one month per file)
function bmBills_(item) {
  var o = { has: {}, by: {} };
  if (!item) return o;
  var sh = SpreadsheetApp.getActive().getSheetByName(T.BC), key = bmBillsKey_(item), mk = item.name.match(BM.VB_RE)[1].slice(0, 7);
  var n = sh.getLastRow() - 1, rows = n > 0 ? sh.getRange(2, 1, n, 4).getValues() : [], hit = false;
  rows.forEach(function (r) {
    if (r[0] !== key) return; hit = true;
    if (r[1] === '#has') { String(r[3]).split(',').forEach(function (d) { if (d) o.has[d] = 1; }); return; }
    o.by[r[1]] = { amt: Number(r[2]) || 0, units: JSON.parse(r[3] || '{}') };
  });
  if (hit) return o;
  o = bmBillsRead_(item);
  var keep = rows.filter(function (r) {   // other months stay; an older file of the same month goes
    var m = String(r[0]).split(' @ ')[0].match(BM.VB_RE); return m && m[1].slice(0, 7) !== mk;
  });
  var add = [[key, '#has', 0, Object.keys(o.has).join(',')]];
  Object.keys(o.by).forEach(function (k) { add.push([key, k, Math.round(o.by[k].amt), JSON.stringify(o.by[k].units)]); });
  var all = keep.concat(add);
  if (n > 0) sh.getRange(2, 1, n, 4).clearContent();
  if (sh.getMaxRows() < all.length + 1) sh.insertRowsAfter(sh.getMaxRows(), all.length + 1 - sh.getMaxRows());
  sh.getRange(2, 1, all.length, 4).setValues(all);
  return o;
}
function bmBillsRead_(item) {
  var o = { has: {}, by: {} };
  var aoa = bmAoa_(bmDownload_(item).getBytes()), h = -1;
  for (var i = 0; i < Math.min(aoa.length, 30); i++) if (String(aoa[i][0]).trim() === 'Sr No.') { h = i; break; }
  if (h < 0) throw new Error(item.name + ' is not a VetBuddy Goods & Services report (no "Sr No." header)');
  var hd = aoa[h], c = { dt: bmCol_(hd, ['Date']), ph: bmCol_(hd, ['Primary Phone']), cl: bmCol_(hd, ['Billed Clinic']),
    ns: bmCol_(hd, ['Net Sales']), nr: bmCol_(hd, ['Net Return']) };
  for (var r = h + 1; r < aoa.length; r++) {
    var x = aoa[r], dt = x[c.dt];
    if (typeof dt !== 'number') continue;
    var d = bmSerial_(dt).slice(0, 10), ph = bmPhone_(x[c.ph]);
    o.has[d] = 1;
    if (!ph) continue;
    var k = ph + '|' + d, u = bmUnit_(x[c.cl]), amt = (Number(x[c.ns]) || 0) - (Number(x[c.nr]) || 0);
    if (!o.by[k]) o.by[k] = { amt: 0, units: {} };
    o.by[k].amt += amt; o.by[k].units[u] = (o.by[k].units[u] || 0) + amt;
  }
  return o;
}
// Appointment Status file -> Appt Data rows
function bmParseAp_(bytes, day, bills) {
  var aoa = bmAoa_(bytes), h = -1, out = [];
  for (var i = 0; i < Math.min(aoa.length, 30); i++) if (bmCol_(aoa[i], ['Appointment ID']) >= 0 && bmCol_(aoa[i], ['Status']) >= 0) { h = i; break; }
  if (h < 0) return out;
  var hd = aoa[h], c = { id: bmCol_(hd, ['Appointment ID']), cr: bmCol_(hd, ['Creation Time']), at: bmCol_(hd, ['Appointment Time']),
    cl: bmCol_(hd, ['Client']), pt: bmCol_(hd, ['Patient']), ph: bmCol_(hd, ['Phone']), st: bmCol_(hd, ['Status']),
    ty: bmCol_(hd, ['Appointment Type']), by: bmCol_(hd, ['Created By']), un: bmCol_(hd, ['Clinic']) };
  for (var r = h + 1; r < aoa.length; r++) {
    var x = aoa[r]; if (!String(x[c.id]).trim()) continue;
    var ph = bmPhone_(x[c.ph]), st = String(x[c.st] || '').trim(), b = ph ? bills.by[ph + '|' + day] : null;
    var bu = '';
    if (b) { var best = -Infinity; Object.keys(b.units).forEach(function (u) { if (b.units[u] > best) { best = b.units[u]; bu = u; } }); }
    var tm = String(x[c.at] || '').match(/(\d{1,2}:\d{2}\s*[ap]m)/i);
    var cr = x[c.cr]; cr = typeof cr === 'number' ? bmSerial_(cr) : String(cr || '').slice(0, 19);
    out.push([day, tm ? tm[1] : '', String(x[c.id]).trim(), String(x[c.by] || '').trim(), bmTxt_(x[c.cl]), bmTxt_(x[c.pt]), ph,
      st, bmGroupSt_(st), String(x[c.ty] || '').trim(), bmUnit_(x[c.un]), b ? 'Yes' : 'No', b ? Math.round(b.amt) : 0, bu, cr]);
  }
  return out;
}
function bmTxt_(v) { return String(v || '').replace(/&nbsp;?/gi, ' ').replace(/&amp;/gi, '&').replace(/\s+/g, ' ').trim(); }
function bmGroupSt_(s) {
  s = s.toLowerCase();
  if (/complet|check ?out/.test(s)) return SG[0];
  if (/no ?show/.test(s)) return SG[1];
  if (/cancel/.test(s)) return SG[2];
  return SG[3];
}
function bmUnit_(v) {   // "Sanchu Animal Hospital - Anna Nagar (Division of CKR Retail Pvt Ltd)" -> "Anna Nagar"
  var s = String(v || '').trim(); if (!s) return '(no clinic)';
  var m = s.match(/-\s*([^(]+)/); return (m ? m[1] : s).trim();
}
function bmSerial_(n) {   // Excel serial (local time) -> 'yyyy-MM-dd HH:mm:ss'
  return Utilities.formatDate(new Date(Math.round((n - 25569) * 86400) * 1000), 'UTC', 'yyyy-MM-dd HH:mm:ss');
}

// =================================================================== data tabs
function bmReplace_(sh, dcol, f, t, rows, w) {
  var n = sh.getLastRow() - 1, keep = [];
  if (n > 0) keep = sh.getRange(2, 1, n, w).getValues().filter(function (r) { var d = bmYmd_(r[dcol]); return d && (d < f || d > t); });
  var all = keep.concat(rows);
  all.sort(function (a, b) { var x = bmYmd_(a[dcol]), y = bmYmd_(b[dcol]); return x < y ? -1 : x > y ? 1 : 0; });
  if (n > 0) sh.getRange(2, 1, n, w).clearContent();
  if (all.length) {
    if (sh.getMaxRows() < all.length + 1) sh.insertRowsAfter(sh.getMaxRows(), all.length + 1 - sh.getMaxRows());
    sh.getRange(2, 1, all.length, w).setValues(all);
  }
}

function bmWriteAd_(sh, byDay) {
  var all = [];
  Object.keys(byDay).sort().forEach(function (d) { all = all.concat(byDay[d]); });
  var n = sh.getLastRow() - 1;
  if (n > 0) sh.getRange(2, 1, n, AD_H.length).clearContent();
  if (all.length) {
    if (sh.getMaxRows() < all.length + 1) sh.insertRowsAfter(sh.getMaxRows(), all.length + 1 - sh.getMaxRows());
    sh.getRange(2, 1, all.length, AD_H.length).setValues(all);
  }
}

// =================================================================== tabs
function bmEnsureTabs_() {
  var ss = SpreadsheetApp.getActive();
  if (ss.getSpreadsheetTimeZone() !== BM.TZ) ss.setSpreadsheetTimeZone(BM.TZ);
  var made = false;
  ORDER.forEach(function (n) { if (!ss.getSheetByName(n)) { ss.insertSheet(n, ss.getSheets().length); made = true; } });
  OLD_TABS.forEach(function (n) { var o = ss.getSheetByName(n); if (o) ss.deleteSheet(o); });
  var s1 = ss.getSheetByName('Sheet1'); if (s1 && s1.getLastRow() === 0 && ss.getSheets().length > ORDER.length) ss.deleteSheet(s1);
  if (ss.getSheetByName(T.BC).getRange(1, 1).getValue() !== BC_H[0]) bmHeader_(ss.getSheetByName(T.BC), BC_H, 'A:B');
  if (!made && ss.getSheetByName(T.AD).getRange(1, 1).getValue() === AD_H[0]) return;
  bmHeader_(ss.getSheetByName(T.AD), AD_H, 'A:K'); ss.getSheetByName(T.AD).getRange('N:O').setNumberFormat('@');
  var ag = ss.getSheetByName(T.AGT);
  bmHeader_(ag, AGT_H, 'A:E'); ag.setColumnWidths(1, 7, 170); ag.getRange('C:D').setBackground(C.yellow); ag.getRange(1, 1, 1, 7).setBackground(C.head);
  if (ag.getLastRow() < 2 && PREFILL.length) {
    var pre = [];
    PREFILL.forEach(function (a) { String(a[2] || '').split(',').forEach(function (l) { l = l.trim(); if (l) pre.push([SRC_VB, l, a[0], a[1], 'Yes', 0, '']); }); });
    if (pre.length) ag.getRange(2, 1, pre.length, 7).setValues(pre);
  }
  bmHeader_(ss.getSheetByName(T.LOG), ['Run Time', 'Mode', 'Days', 'Days Done', 'Appointments', 'Result'], 'A:C');
  var li = ss.getSheetByName(T.LISTS); li.clear();
  li.getRange(1, 1, 1, 2).setValues([['Period', 'Agent']]);
  li.getRange(2, 1, PERIODS.length, 1).setValues(PERIODS.map(function (x) { return [x]; }));
  REPORTS.forEach(function (n) { bmSetupFilters_(ss.getSheetByName(n), n); });
  ORDER.forEach(function (n, i) { var sh = ss.getSheetByName(n); ss.setActiveSheet(sh); ss.moveActiveSheet(i + 1); });
  HIDDEN.forEach(function (n) { ss.getSheetByName(n).hideSheet(); });
  ss.setActiveSheet(ss.getSheetByName(T.AG));
}
function bmHeader_(sh, h, textCols) {
  sh.getRange(1, 1, 1, h.length).setValues([h]).setFontWeight('bold').setBackground(C.head).setFontColor(C.headTxt).setWrap(true);
  sh.setFrozenRows(1);
  if (textCols) sh.getRange(textCols).setNumberFormat('@');
}

var FILTERS = {};
FILTERS[T.AG] = ['unit', 'period'];
FILTERS[T.DW] = ['process', 'agent', 'unit', 'period'];
FILTERS[T.CB] = ['process', 'agent', 'unit', 'period'];   // 9 Dec 2026   // 9 Dec 2026: date-wise tab (Process = the agent's team)

function bmFilterRows_(name) {
  var rows = [];
  FILTERS[name].forEach(function (k) {
    if (k === 'process') rows.push(['Process', ALL_PROC]);
    if (k === 'agent') rows.push(['Agent', ALL_AG]);
    if (k === 'unit') rows.push(['Unit', ALL_UNITS]);
    if (k === 'period') rows.push(['Period', 'Yesterday'], ['Custom From', ''], ['Custom To', '']);
  });
  return rows;
}
function bmSetupFilters_(sh, name) {
  sh.clear(); sh.clearConditionalFormatRules();
  sh.getCharts().forEach(function (c) { sh.removeChart(c); });
  sh.getRange('A:Z').setFontFamily(BM.FONT).setFontSize(10);
  var rows = bmFilterRows_(name), li = SpreadsheetApp.getActive().getSheetByName(T.LISTS);
  sh.getRange(4, 1, rows.length, 2).setValues(rows);
  sh.getRange(4, 1, rows.length, 1).setFontWeight('bold');
  sh.getRange(4, 2, rows.length, 1).setBackground(C.yellow).setFontWeight('bold').setHorizontalAlignment('left');
  rows.forEach(function (r, i) {
    var cell = sh.getRange(4 + i, 2), lab = r[0], rule = null;
    if (/^Agent/.test(lab)) rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('B2:B400'), true).setAllowInvalid(true).build();
    else if (lab === 'Period') rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('A2:A' + (PERIODS.length + 1)), true).build();
    else if (lab === 'Unit') rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('C2:C200'), true).build();
    else if (lab === 'Process') rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('D2:D100'), true).build();
    else if (lab === 'Status') rule = SpreadsheetApp.newDataValidation().requireValueInList(['All'].concat(SG).concat(['Visited', 'Not visited']), true).build();
    else if (/^Custom/.test(lab)) { rule = SpreadsheetApp.newDataValidation().requireDate().setAllowInvalid(true).build(); cell.setNumberFormat('dd-MMM-yyyy'); }
    if (rule) cell.setDataValidation(rule);
  });
  sh.getRange(3, 1).setValue('FILTERS  (change the yellow cells - the whole sheet updates)').setFontWeight('bold').setFontColor(C.title);
  sh.setColumnWidth(1, 190); sh.setColumnWidth(2, 190); sh.setColumnWidth(3, 105);
  for (var c = 4; c <= 26; c++) sh.setColumnWidth(c, 105);
}
function bmFilterVals_(sh, name) {
  var rows = bmFilterRows_(name), v = sh.getRange(4, 2, rows.length, 1).getValues(), o = { agents: [] };
  rows.forEach(function (r, i) {
    var lab = r[0], x = v[i][0];
    if (/^Agent/.test(lab)) { if (String(x).trim()) o.agents.push(String(x).trim()); }
    else if (lab === 'Period') o.period = String(x || 'Yesterday');
    else if (lab === 'Unit') o.unit = String(x || ALL_UNITS).trim();
    else if (lab === 'Process') o.proc = String(x || ALL_PROC).trim();
    else if (lab === 'Custom From') o.cf = x;
    else if (lab === 'Custom To') o.ct = x;
    else if (lab === 'Status') o.status = String(x || 'All');
  });
  o.nRows = rows.length;
  return o;
}

// =================================================================== agents
// same agent written two ways ("Gomathi S" / "Gomathi s") = one agent; the team comes from any row of that agent
function bmAgentInfo_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.AGT), n = sh.getLastRow() - 1, map = {}, canon = {}, team = {};
  var rows = n > 0 ? sh.getRange(2, 1, n, 5).getValues() : [];
  rows.sort(function (a, b) { return (a[0] === SRC_VB ? 0 : 1) - (b[0] === SRC_VB ? 0 : 1); });
  rows.forEach(function (r) {
    var id = String(r[1]).trim(); if (!id) return;
    var nm = String(r[2]).trim() || id, low = nm.toLowerCase().replace(/[\s.]+/g, ' ').trim(), tm = String(r[3]).trim();
    if (!canon[low]) canon[low] = nm;
    if (tm && !/front desk/i.test(tm) && !team[low]) team[low] = tm;
    map[(r[0] === SRC_VB ? 'V|' + id.toLowerCase() : 'C|' + id)] = { low: low, team: tm, inc: String(r[4]).trim().toLowerCase() !== 'no' };
  });
  Object.keys(map).forEach(function (k) { var a = map[k]; a.name = canon[a.low]; a.team = team[a.low] || a.team; });
  return map;
}
function bmWho_(info, src, id) {
  var k = src === 'V' ? 'V|' + String(id).toLowerCase() : 'C|' + id;
  return info[k] || { name: id || '(blank)', team: '', inc: src !== 'V' };
}
function bmUpdateAgents_() {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName(T.AGT), n = sh.getLastRow() - 1;
  var cur = n > 0 ? sh.getRange(2, 1, n, 7).getValues() : [], idx = {}, learnt = JSON.parse(PropertiesService.getScriptProperties().getProperty('BM_NAMES') || '{}');
  // rows left by older versions of this script (not 'VetBuddy login' / 'Corefactor number') are dropped
  cur = cur.filter(function (r) { return r[0] === SRC_VB || r[0] === SRC_CF; });
  // every backend agent's VetBuddy logins are always there (Include = Yes), whatever the tab had before
  var have = {}; cur.forEach(function (r, i) { if (r[0] === SRC_VB) have[String(r[1]).toLowerCase()] = i + 1; });
  PREFILL.forEach(function (a) { String(a[2] || '').split(',').forEach(function (l) {
    l = l.trim(); if (!l) return;
    var at = have[l.toLowerCase()];
    if (!at) { cur.push([SRC_VB, l, a[0], a[1], 'Yes', 0, '']); have[l.toLowerCase()] = cur.length; return; }
    var r = cur[at - 1];   // a login added automatically as "front desk" (name = login, never edited) becomes the agent's
    if (String(r[2]).trim() === String(r[1]).trim() && /front desk/i.test(String(r[3]))) { r[2] = a[0]; r[3] = a[1]; r[4] = 'Yes'; }
  }); });
  if (n > 0) sh.getRange(2, 1, n, 7).clearContent();
  cur.forEach(function (r, i) { idx[(r[0] === SRC_VB ? 'V|' + String(r[1]).toLowerCase() : 'C|' + r[1])] = i; });
  var from = bmAdd_(bmYesterday_(), -29), cnt = {}, seen = {}, raw = {};
  bmReadAd_().forEach(function (r) {
    var by = String(r[A.BY]).trim(); if (!by) return;
    var k = 'V|' + by.toLowerCase(); if (r[A.D] >= from) cnt[k] = (cnt[k] || 0) + 1; if (!seen[k] || r[A.D] > seen[k]) seen[k] = r[A.D]; raw[k] = by;
  });
  Object.keys(seen).forEach(function (k) {
    if (idx[k] != null) return;
    var src = k.charAt(0), id = k.slice(2);
    if (src === 'C') cur.push([SRC_CF, id, learnt[id] || (/^\d{10}$/.test(id) ? '' : id), id === 'No agent free' || id === 'UNKNOWN' ? 'Not an agent' : '', 'Yes', 0, '']);
    else cur.push([SRC_VB, raw[k], raw[k], 'Front desk / other', 'No', 0, '']);
    idx[k] = cur.length - 1;
  });
  cur.forEach(function (r) {
    var k = (r[0] === SRC_VB ? 'V|' + String(r[1]).toLowerCase() : 'C|' + r[1]);
    if (r[0] === SRC_CF && !String(r[2]).trim() && learnt[r[1]]) r[2] = learnt[r[1]];
    r[5] = cnt[k] || 0; r[6] = seen[k] ? bmFmtD_(seen[k]) : r[6];
  });
  cur.sort(function (a, b) { return a[0] === b[0] ? (String(a[4]) === String(b[4]) ? b[5] - a[5] : (a[4] === 'Yes' ? -1 : 1)) : (a[0] < b[0] ? -1 : 1); });
  if (cur.length) { sh.getRange(2, 6, cur.length, 1).setNumberFormat('0'); sh.getRange(2, 7, cur.length, 1).setNumberFormat('@'); sh.getRange(2, 1, cur.length, 7).setValues(cur); }
  sh.getRange(2, 5, Math.max(cur.length, 1), 1).setDataValidation(SpreadsheetApp.newDataValidation().requireValueInList(['Yes', 'No'], true).build());
  bmUpdateLists_();
}
function bmUpdateLists_() {
  var li = SpreadsheetApp.getActive().getSheetByName(T.LISTS), info = bmAgentInfo_(), names = {}, teams = {};
  Object.keys(info).forEach(function (k) { var a = info[k]; if (!a.inc) return; names[a.name] = 1; if (a.team) teams[a.team] = 1; });
  var list = [ALL_AG, '(as per filter)'].concat(Object.keys(teams).sort().map(function (t) { return 'Team: ' + t; }), Object.keys(names).sort());
  li.getRange('B2:B400').clearContent();
  li.getRange(2, 2, list.length, 1).setValues(list.map(function (x) { return [x]; }));
  var us = {}; bmReadAd_().forEach(function (r) { var u = bmApUnit_(r); if (u && u !== '(no clinic)') us[u] = 1; });
  var ul = [ALL_UNITS].concat(Object.keys(us).sort());
  li.getRange(1, 3).setValue('Unit'); li.getRange('C2:C200').clearContent();
  li.getRange(2, 3, ul.length, 1).setValues(ul.map(function (x) { return [x]; }));
  var pl = [ALL_PROC].concat(Object.keys(teams).sort());   // Process = the agent's team (Agents tab)
  li.getRange(1, 4).setValue('Process'); li.getRange('D2:D100').clearContent();
  li.getRange(2, 4, pl.length, 1).setValues(pl.map(function (x) { return [x]; }));
}
function bmSel_(chosen, info) {
  var s = {}, any = false;
  for (var i = 0; i < chosen.length; i++) {
    var c = chosen[i];
    if (!c || c === '(as per filter)') continue;
    if (c === ALL_AG) return null;
    any = true;
    if (/^Team: /.test(c)) { var tm = c.slice(6); Object.keys(info).forEach(function (k) { if (info[k].team === tm) s[info[k].name] = 1; }); }
    else s[c] = 1;
  }
  return any ? s : null;
}

// =================================================================== data reading
function bmReadAd_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.AD), n = sh.getLastRow() - 1;
  if (n < 1) return [];
  return sh.getRange(2, 1, n, AD_H.length).getValues().map(function (r) { r[0] = bmYmd_(r[0]); return r; }).filter(function (r) { return r[0]; });
}
function bmZero_(n) { var a = []; for (var i = 0; i < n; i++) a.push(0); return a; }
function bmApGroup_(ad, f, t, sel, info, keyFn) {
  var g = {};
  ad.forEach(function (r) {
    if (r[A.D] < f || r[A.D] > t) return;
    var a = bmWho_(info, 'V', String(r[A.BY]));
    if (!a.inc || (sel && !sel[a.name])) return;
    var k = keyFn(r, a); if (k == null) return;
    if (!g[k]) g[k] = bmZero_(7);
    var m = g[k]; m[0]++; m[1 + Math.max(0, SG.indexOf(r[A.SG]))]++;
    if (r[A.VIS] === 'Yes') { m[5]++; m[6] += Number(r[A.AMT]) || 0; }
  });
  return g;
}

// =================================================================== periods
function bmPeriod_(o, maxDate) {
  var y = bmYesterday_(), today = bmToday_(), f, t;
  switch (o.period) {
    case 'Last 7 days': f = bmAdd_(y, -6); t = y; break;
    case 'This month': f = y.slice(0, 8) + '01'; t = y; break;
    case 'Last month': { var m1 = bmAdd_(today.slice(0, 8) + '01', -1); f = m1.slice(0, 8) + '01'; t = m1; break; }
    case 'Salary month': { var sm = bmSalary_(y); f = sm.f; t = sm.t; break; }
    case 'Last salary month': { var ls = bmSalary_(bmAdd_(bmSalary_(y).f, -1)); f = ls.f; t = ls.t; break; }
    case 'All data': f = BM.START; t = maxDate || y; break;
    case 'Custom range': f = bmParse_(o.cf) || y; t = bmParse_(o.ct) || f; if (t < f) { var x = f; f = t; t = x; } break;
    default: f = y; t = y;
  }
  if (t >= today) t = y;
  return { f: f, t: t, label: bmFmtD_(f) + '  to  ' + bmFmtD_(t) + '   (' + bmDays_(f, t) + ' days)' };
}

// =================================================================== rendering
function bmRebuildAll_() { REPORTS.forEach(function (n) { bmBuild_(n); }); try { bmBuildSM_(); } catch (e) {} }
// =================================================================== Social Media tab (9 Dec 2026)
// The tab the team made ("social media", any case). Agents side by side, monthly target per agent.
var SM_ROWS = [['Agent 1', 'Salma Haseena'], ['Agent 2', 'Rajeswari'], ['Agent 3', ''], ['Agent 4', ''],
  ['Target per salary month (completed appointments, per agent)', 100], ['Period', 'Salary month'], ['Custom From', ''], ['Custom To', '']];
function bmSmSheet_() {
  var s = SpreadsheetApp.getActive().getSheets().filter(function (x) { return x.getName().trim().toLowerCase() === 'social media'; });
  return s.length ? s[0] : null;
}
function bmSmSetup_(sh) {
  sh.clear(); sh.clearConditionalFormatRules();
  sh.getRange('A:Z').setFontFamily(BM.FONT).setFontSize(10);
  var li = SpreadsheetApp.getActive().getSheetByName(T.LISTS);
  sh.getRange(4, 1, SM_ROWS.length, 2).setValues(SM_ROWS);
  sh.getRange(4, 1, SM_ROWS.length, 1).setFontWeight('bold').setWrap(true);
  sh.getRange(4, 2, SM_ROWS.length, 1).setBackground(C.yellow).setFontWeight('bold').setHorizontalAlignment('left');
  for (var i = 0; i < 4; i++) sh.getRange(4 + i, 2).setDataValidation(SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('B2:B400'), true).setAllowInvalid(true).build());
  sh.getRange(8, 2).setNumberFormat('0').setDataValidation(SpreadsheetApp.newDataValidation().requireNumberGreaterThan(0).setAllowInvalid(false).build());
  sh.getRange(9, 2).setDataValidation(SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('A2:A' + (PERIODS.length + 1)), true).build());
  [10, 11].forEach(function (r) { sh.getRange(r, 2).setNumberFormat('dd-MMM-yyyy').setDataValidation(SpreadsheetApp.newDataValidation().requireDate().setAllowInvalid(true).build()); });
  sh.getRange(3, 1).setValue('FILTERS  (change the yellow cells - the sheet updates)').setFontWeight('bold').setFontColor(C.title);
  sh.setColumnWidth(1, 230); sh.setColumnWidth(2, 170);
}
function bmBuildSM_() {
  var sh = bmSmSheet_(); if (!sh) return;
  if (String(sh.getRange(4, 1).getValue()) !== SM_ROWS[0][0] || String(sh.getRange(8, 1).getValue()) !== SM_ROWS[4][0]) { bmUpdateLists_(); bmSmSetup_(sh); }
  var v = sh.getRange(4, 2, SM_ROWS.length, 1).getValues().map(function (r) { return r[0]; });
  var info = bmAgentInfo_(), target = Number(v[4]) || 100;
  var p = bmPeriod_({ period: String(v[5] || 'This month'), cf: v[6], ct: v[7] }, '');
  // chosen names -> the agent's name as on the Agents tab (case / spacing ignored, a part of the name is enough)
  var names = {}; Object.keys(info).forEach(function (k) { names[info[k].name] = 1; });
  var low = function (s) { return String(s).toLowerCase().replace(/[\s.]+/g, ' ').trim(); };
  var ags = v.slice(0, 4).map(function (x) { return String(x || '').trim(); }).filter(function (x) { return x; }).map(function (x) {
    var hit = Object.keys(names).filter(function (n) { return low(n) === low(x); })[0] ||
      Object.keys(names).filter(function (n) { return low(n).indexOf(low(x)) >= 0 || low(x).indexOf(low(n)) >= 0; })[0];
    return { typed: x, name: hit || x, found: !!hit };
  });
  var start = 4 + SM_ROWS.length + 1, lr = Math.max(sh.getLastRow(), start), lc = Math.max(sh.getLastColumn(), 26);
  sh.getRange(start, 1, lr - start + 1, lc).breakApart().clear();
  sh.getRange(1, 3, 1, lc - 2).clear(); sh.getRange(4, 3, start - 4, lc - 2).clear();
  var last = JSON.parse(PropertiesService.getScriptProperties().getProperty('BM_LAST') || '{}');
  sh.getRange(1, 1).setValue('Social Media Team - Agents Side by Side').setFontSize(14).setFontWeight('bold').setFontColor(C.title);
  sh.getRange(2, 1).setValue('Last refreshed: ' + (last.at || '-') + '   |   Data up to: ' + (last.upto ? bmFmtD_(last.upto) : '-') + ' (day -1)').setFontColor(C.note).setFontStyle('italic');
  var sal = bmSalary_(bmYesterday_());
  var notes = ['Period: ' + p.label + '   |   Target: ' + target + ' COMPLETED appointments per agent per salary month (21st to 20th)',
    'Created = appointments the agent created that day (any appointment day). Booked = appointments ON that day created by the agent.',
    'Visited = booked customer billed on the appointment day. Target progress = the agent\'s appointments with status Completed (Check Out / Completed), appointment day in the salary month ' + bmFmtD_(sal.f) + ' to ' + bmFmtD_(sal.t) + ' (up to yesterday).'];
  var miss = ags.filter(function (a) { return !a.found; }).map(function (a) { return a.typed; });
  if (miss.length) notes.push('Not found on the Agents tab: ' + miss.join(', ') + ' - check the spelling (Agents tab, column C).');
  sh.getRange(4, 4, notes.length, 1).setValues(notes.map(function (x) { return [x]; })).setFontColor(C.note);
  if (!ags.length) return;
  var idx = {}; ags.forEach(function (a, i) { idx[a.name] = i; });
  var n = ags.length, z = function () { return [0, 0, 0, 0, 0, 0, 0]; };   // created, booked, visited, revenue, completed, noshow, cancelled
  var per = ags.map(z), byDay = {}, mtd = ags.map(function () { return 0; });
  var y = bmYesterday_(), m0 = sal.f;   // target counts the salary month (21st - 20th)
  var visSal = ags.map(function () { return 0; }), visDay = {};   // visits in the salary month (for "To achieve target")
  var who = function (by) { var a = bmWho_(info, 'V', String(by)); return idx[a.name]; };
  var day = function (d) { return byDay[d] || (byDay[d] = ags.map(z)); };
  bmReadCd_().forEach(function (r) {
    var i = who(r[3]); if (i == null) return;
    if (r[0] < p.f || r[0] > p.t) return;
    per[i][0]++; day(r[0])[i][0]++;
  });
  bmReadAd_().forEach(function (r) {
    var i = who(r[A.BY]); if (i == null) return;
    if (r[A.SG] === SG[0] && r[A.D] >= m0 && r[A.D] <= y) mtd[i]++;   // target = completed appointments in the salary month
    if (r[A.VIS] === 'Yes' && r[A.D] >= m0 && r[A.D] <= y) { visSal[i]++; (visDay[r[A.D]] = visDay[r[A.D]] || ags.map(function () { return 0; }))[i]++; }
    if (r[A.D] < p.f || r[A.D] > p.t) return;
    [per[i], day(r[A.D])[i]].forEach(function (m) {
      m[1]++; if (r[A.VIS] === 'Yes') { m[2]++; m[3] += Number(r[A.AMT]) || 0; }
      var g = SG.indexOf(r[A.SG]); if (g >= 0 && g <= 2) m[4 + g]++;
    });
  });
  var row = start;
  // 1. this month vs target
  var dim = bmDays_(sal.f, sal.t), done = bmDays_(sal.f, y), left = dim - done;
  var tr = [['Completed appointments in salary month (to ' + bmFmtD_(y) + ')'].concat(mtd), ['Monthly target'].concat(ags.map(function () { return target; })),
    ['Achieved %'].concat(mtd.map(function (x) { return bmPct_(x, target); })),
    ['Remaining'].concat(mtd.map(function (x) { return Math.max(0, target - x); })),
    ['Expected by now (on pace)'].concat(ags.map(function () { return Math.round(target * done / dim); })),
    ['Days left in salary month (from today)'].concat(ags.map(function () { return left; })),
    ['Needed per day to reach target'].concat(mtd.map(function (x) { return left > 0 ? bmR1_(Math.max(0, target - x) / left) : 0; }))];
  row = bmTable_(sh, row, 'Salary month target (completed appointments) - ' + bmFmtD_(sal.f) + ' to ' + bmFmtD_(sal.t), ['Measure'].concat(ags.map(function (a) { return a.name; })), tr, false);
  // 2. side by side for the period
  var lab = ['Appointment Created Count', 'Appointment Booked Count', 'Visited', 'Visited % (of booked)', 'Visit Revenue (Rs)', 'Completed', 'No Show', 'Cancelled', 'No Show % (of booked)'];
  var cell = function (m, k) { return k === 3 ? bmPct_(m[2], m[1]) : k === 4 ? Math.round(m[3]) : k === 8 ? bmPct_(m[5], m[1]) : m[k > 4 ? k - 1 : k]; };
  var sr = lab.map(function (l, k) { return [l].concat(per.map(function (m) { return cell(m, k); })); });
  row = bmTable_(sh, row + 1, 'Side by side - ' + p.label, ['Measure'].concat(ags.map(function (a) { return a.name; })), sr, false);
  // 3. day by day: Created / Booked / Visited / To achieve target for each agent
  // To achieve target (11 Dec 2026) = visits still needed for the salary-month target / days left in the salary month,
  // counted at the start of that day: day 1 = 100 / 30; 2 visits on day 1 -> day 2 = 98 / 29. Salary-month days only.
  var head = ['Date', 'Day'], dr = [];
  ags.forEach(function (a) { head.push(a.name + ' - Created', a.name + ' - Booked', a.name + ' - Visited', a.name + ' - To achieve target'); });
  var salDays = []; for (var dd = sal.f; dd <= sal.t; dd = bmAdd_(dd, 1)) salDays.push(dd);
  var need = function (d, i) {   // visits needed per day from day d (visits before d in the salary month)
    if (d < sal.f || d > sal.t) return '';
    var before = 0; salDays.forEach(function (x) { if (x < d && visDay[x]) before += visDay[x][i]; });
    return bmR1_(Math.max(0, target - before) / bmDays_(d, sal.t));
  };
  Object.keys(byDay).filter(function (d) { return d >= p.f && d <= p.t; }).sort().forEach(function (d) {
    var r = [bmFmtD_(d), bmDow_(d)]; byDay[d].forEach(function (m, i) { r.push(m[0], m[1], m[2], need(d, i)); }); dr.push(r);
  });
  var tot = dr.length > 1;
  if (tot) { var t = ['TOTAL', '']; per.forEach(function (m) { t.push(m[0], m[1], m[2], ''); }); dr.push(t); }
  var nData = dr.length;
  if (dr.length) {   // below the total: what is left for the salary-month target (visits up to yesterday)
    var leftD = y >= sal.t ? 0 : bmDays_(bmAdd_(y, 1), sal.t);
    var blank = function () { return head.map(function () { return ''; }); };
    var r1 = blank(), r2 = blank(), r3 = blank();
    r1[0] = 'Visits left to reach target (' + target + ' visits, salary month ' + bmFmtD_(sal.f) + ' to ' + bmFmtD_(sal.t) + ')';
    r2[0] = 'Days left in salary month (from today)'; r3[0] = 'Average visits required per day';
    ags.forEach(function (a, i) {
      var c = 2 + 4 * i + 3, vl = Math.max(0, target - visSal[i]);
      r1[c] = vl; r2[c] = leftD; r3[c] = leftD > 0 ? bmR1_(vl / leftD) : (vl > 0 ? 'Missed' : 'Done');
    });
    dr.push(r1, r2, r3);
  }
  var t0 = row + 1;
  row = bmTable_(sh, t0, 'Day by day - Created / Booked / Visited / To achieve target', head, dr, tot);
  if (dr.length) {
    ags.forEach(function (a, i) {
      var c = 2 + 4 * i + 4;   // 1-based column of "To achieve target"
      sh.getRange(t0 + 2, c, dr.length, 1).setNumberFormat('0.0').setFontWeight('bold').setFontColor('#9a3412').setBackground('#fff7ed');
    });
    var fr = t0 + 2 + nData;
    sh.getRange(fr, 1, 3, head.length).setFontWeight('bold').setBackground('#fff7ed');
    sh.getRange(fr, 1, 2, head.length).setNumberFormat('0');
    sh.getRange(fr, 1, 3, 1).setWrap(true);
    if (tot) sh.getRange(t0 + 1 + nData, 1, 1, head.length).setBackground(C.total).setFontWeight('bold');
  }
  sh.getRange(start, 1, Math.max(row - start, 1), lc).setFontFamily(BM.FONT);
  for (var c = 2; c <= 2 + 4 * n; c++) sh.setColumnWidth(c + 1, 95);
}

function onEdit(e) {
  try {
    var sh = e.range.getSheet(), name = sh.getName();
    if (name === T.AGT) { bmUpdateLists_(); return; }
    if (name.trim().toLowerCase() === 'social media') {
      if (e.range.getColumn() <= 2 && e.range.getLastColumn() >= 2 && e.range.getRow() <= 3 + SM_ROWS.length && e.range.getLastRow() >= 4) bmBuildSM_();
      return;
    }
    if (REPORTS.indexOf(name) < 0) return;
    var n = bmFilterRows_(name).length;
    if (e.range.getColumn() <= 2 && e.range.getLastColumn() >= 2 && e.range.getRow() <= 3 + n && e.range.getLastRow() >= 4) bmBuild_(name);
  } catch (err) {}
}

var TITLES = {};
TITLES[T.AG] = 'Backend Agent Wise Report - VetBuddy Appointment Status & Visited';
TITLES[T.DW] = 'Backend Date Wise Report - Bookings, Same-day Bookings & Appointment Status';
TITLES[T.CB] = 'Appointments Created vs Booked - per agent, per day';
var N_APPT = 'Appointments = VetBuddy appointments ON that day created by the agent\'s VetBuddy login (Created By). Status as in VetBuddy.';
var N_VIS = 'Visited = the customer has a VetBuddy bill on the appointment day (Sales Report file). Revenue = Net Sales - Net Return of those bills.';
function bmBuild_(name) {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName(name);
  // filter block changed in a newer version (e.g. the Unit box) -> set it up again
  if (String(sh.getRange(4, 1).getValue()) !== bmFilterRows_(name)[0][0]) { bmUpdateLists_(); bmSetupFilters_(sh, name); }
  var o = bmFilterVals_(sh, name), info = bmAgentInfo_(), p = bmPeriod_(o, '');
  var last = JSON.parse(PropertiesService.getScriptProperties().getProperty('BM_LAST') || '{}');
  var start = 4 + o.nRows + 1, lr = Math.max(sh.getLastRow(), start), lc = Math.max(sh.getLastColumn(), 26);
  sh.getCharts().forEach(function (c) { sh.removeChart(c); });
  sh.getRange(start, 1, lr - start + 1, lc).breakApart().clear();
  sh.setRowHeights(start, lr - start + 1, 21);
  sh.getRange(1, 3, 1, lc - 2).clear();
  sh.getRange(4, 4, start - 4, lc - 3).clear();
  sh.getRange(1, 1).setValue(TITLES[name]).setFontSize(14).setFontWeight('bold').setFontColor(C.title);
  sh.getRange(2, 1).setValue('Last refreshed: ' + (last.at || '-') + '   |   Data up to: ' + (last.upto ? bmFmtD_(last.upto) : '-') + ' (day -1)' +
    (last.missing ? '   |   Not in SharePoint yet: ' + last.missing : '')).setFontColor(C.note).setFontStyle('italic');
  var sel = bmSel_(o.agents, info);
  var info1 = sel ? 'Showing agents: ' + o.agents.filter(function (x) { return x && x !== '(as per filter)'; }).join(', ') : 'Showing: all backend agents';
  var notes = [info1, 'Period: ' + p.label], row = start, ad;
  var uSel = o.unit && o.unit !== ALL_UNITS ? o.unit : '';
  if (name === T.AG) notes = [(uSel ? 'Unit: ' + uSel + '   |   ' : 'All units   |   ') + 'Period: ' + p.label, N_APPT, N_VIS,
    'Unit = where the customer was billed (visited); appointments not visited count for the clinic they were booked at.'];
  var pSel = o.proc && o.proc !== ALL_PROC ? o.proc : '';
  if (name === T.DW) notes = [(pSel ? 'Process: ' + pSel + '   |   ' : 'All processes   |   ') + (uSel ? 'Unit: ' + uSel + '   |   ' : 'All units   |   ') + 'Period: ' + p.label, N_BOOK, N_SAME, N_APPT, N_VIS];
  sh.getRange(4, 4, notes.length, 1).setValues(notes.map(function (x) { return [x]; })).setFontColor(C.note);

  if (name === T.DW) row = bmBuildDW_(sh, row, p, uSel, info, pSel, sel);
  if (name === T.CB) {
    sh.getRange(4, 4, 5, 1).setValues([[(pSel ? 'Process: ' + pSel + '   |   ' : 'All processes   |   ') + (uSel ? 'Unit: ' + uSel + '   |   ' : 'All units   |   ') + 'Period: ' + p.label],
      ['Appointment Created Count = appointments the agent CREATED that day in VetBuddy (any appointment day - today, tomorrow, next month).'],
      ['Appointment Booked Count = appointments ON that day created by the agent (whenever they were created).'],
      ['Visited = of the booked appointments, the customer has a VetBuddy bill on the appointment day.'], ['']]).setFontColor(C.note);
    row = bmBuildCB_(sh, row, p, uSel, info, pSel, sel);
  }

  if (name === T.AG) {
    ad = bmReadAd_();
    if (uSel) ad = ad.filter(function (r) { return bmApUnit_(r) === uSel; });
    var ga = bmApGroup_(ad, p.f, p.t, null, info, function (r, a) { return a.name + '\u0001' + a.team; });
    var keys = Object.keys(ga).sort(function (a, b) { return ga[b][0] - ga[a][0]; }), ta = bmZero_(7);
    keys.forEach(function (k) { bmSum_(ta, ga[k]); });
    var rr = keys.map(function (k) { var s = k.split('\u0001'); return [s[0], s[1]].concat(bmApRow_(ga[k])); });
    rr.push(['TOTAL', ''].concat(bmApRow_(ta)));
    row = bmTable_(sh, row, 'Agent-wise - ' + (uSel ? uSel + ' - ' : 'all units - ') + p.label, ['Agent', 'Team'].concat(AP_HEAD), rr, true);
  }
  sh.getRange(start, 1, Math.max(row - start, 1), lc).setFontFamily(BM.FONT);
  for (var cw = 3; cw <= 12; cw++) sh.setColumnWidth(cw, 105);
}
// =================================================================== Date Wise Report (9 Dec 2026)
var N_BOOK = 'Booked = appointments the agent CREATED in the period (VetBuddy Creation Time), whatever the appointment day (only appointment days up to yesterday are in the data).';
var N_SAME = 'Same-day = booked for the same day it was created (Creation Time day = appointment day).';
function bmDwHead_() { return ['Booked (created in period)', 'Same-day bookings'].concat(AP_HEAD); }   // AP_HEAD is defined further down
function bmBuildDW_(sh, row, p, uSel, info, pSel, sel) {
  var ad = bmReadAd_();
  if (uSel) ad = ad.filter(function (r) { return bmApUnit_(r) === uSel; });
  var byAg = {}, byDay = {}, tot = bmZero_(9);
  var get = function (o, k) { return o[k] || (o[k] = bmZero_(9)); };   // [booked, sameDay, appts, comp, noshow, canc, others, visited, revenue]
  ad.forEach(function (r) {
    var a = bmWho_(info, 'V', String(r[A.BY])); if (!a.inc || (pSel && a.team !== pSel) || (sel && !sel[a.name])) return;
    var k = a.name + '\u0001' + a.team, cd = bmYmd_(r[A.CR]), ap = r[A.D];
    if (cd && cd >= p.f && cd <= p.t) {
      get(byAg, k)[0]++; get(byDay, cd)[0]++; tot[0]++;
      if (cd === ap) { byAg[k][1]++; byDay[cd][1]++; tot[1]++; }
    }
    if (ap >= p.f && ap <= p.t) {
      var j = 3 + Math.max(0, SG.indexOf(r[A.SG]));
      [get(byAg, k), get(byDay, ap), tot].forEach(function (m) {
        m[2]++; m[j]++;
        if (r[A.VIS] === 'Yes') { m[7]++; m[8] += Number(r[A.AMT]) || 0; }
      });
    }
  });
  var line = function (m) { return [m[0], m[1], m[2], m[3], m[4], m[5], m[6], m[7], bmPct_(m[7], m[2]), Math.round(m[8])]; };
  var keys = Object.keys(byAg).sort(function (a, b) { return (byAg[b][0] + byAg[b][2]) - (byAg[a][0] + byAg[a][2]); });
  var rr = keys.map(function (k) { var s = k.split('\u0001'); return [s[0], s[1]].concat(line(byAg[k])); });
  rr.push(['TOTAL', ''].concat(line(tot)));
  row = bmTable_(sh, row, 'Agent-wise - ' + (pSel ? pSel + ' - ' : '') + (uSel ? uSel + ' - ' : 'all units - ') + p.label, ['Agent', 'Team'].concat(bmDwHead_()), rr, true);
  var days = Object.keys(byDay).filter(function (d) { return d >= p.f && d <= p.t; }).sort();
  var dr = days.map(function (d) { return [bmFmtD_(d), bmDow_(d)].concat(line(byDay[d])); });
  if (dr.length > 1) dr.push(['TOTAL', ''].concat(line(tot)));
  row = bmTable_(sh, row + 1, 'Day by day - ' + (uSel ? uSel + ' - ' : 'all units - ') + (sel ? 'selected agents' : pSel ? pSel + ' agents' : 'all backend agents'), ['Date', 'Day'].concat(bmDwHead_()), dr, dr.length > 1);
  return row;
}
function bmDow_(ymd) { var p = ymd.split('-'); return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][new Date(Date.UTC(+p[0], +p[1] - 1, +p[2])).getUTCDay()]; }
// =================================================================== Created vs Booked (9 Dec 2026)
var CD_H = ['Created Date', 'Appt Date', 'Appointment ID', 'Created By', 'Clinic', 'Status Group'];
// VetBuddy_AppointmentsCreated_<day>.xlsx (made by the morning appointments job) -> Created Data, days from..to replaced
function bmLoadCreated_(g, from, to) {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName(T.CD) || ss.insertSheet(T.CD);
  if (sh.getRange(1, 1).getValue() !== CD_H[0]) { bmHeader_(sh, CD_H, 'A:F'); sh.hideSheet(); }
  var files = bmIndex_(bmList_(g, BM.AP_FOLDER, BM.CR_RE)), rows = [];
  Object.keys(files).sort().forEach(function (d) {
    if (d < from || d > to) return;
    var aoa = bmAoa_(bmDownload_(files[d]).getBytes()), h = -1;
    for (var i = 0; i < Math.min(aoa.length, 30); i++) if (bmCol_(aoa[i], ['Appointment ID']) >= 0) { h = i; break; }
    if (h < 0) return;
    var hd = aoa[h], c = { id: bmCol_(hd, ['Appointment ID']), at: bmCol_(hd, ['Appointment Time']), st: bmCol_(hd, ['Status']),
      by: bmCol_(hd, ['Created By']), un: bmCol_(hd, ['Clinic']) };
    for (var r = h + 1; r < aoa.length; r++) {
      var x = aoa[r]; if (!String(x[c.id]).trim()) continue;
      var m = String(x[c.at] || '').match(/^([A-Za-z]{3}) (\d{2}) (\d{4})/), ap = '';
      if (m) { var mi = MON.indexOf(m[1]); if (mi >= 0) ap = m[3] + '-' + ('0' + (mi + 1)).slice(-2) + '-' + m[2]; }
      rows.push([d, ap, String(x[c.id]).trim(), String(x[c.by] || '').trim(), bmUnit_(x[c.un]), bmGroupSt_(String(x[c.st] || ''))]);
    }
  });
  bmReplace_(sh, 0, from, to, rows, CD_H.length);
}
function bmReadCd_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.CD); if (!sh) return [];
  var n = sh.getLastRow() - 1; if (n < 1) return [];
  return sh.getRange(2, 1, n, CD_H.length).getValues().map(function (r) { r[0] = bmYmd_(r[0]); r[1] = bmYmd_(r[1]); return r; }).filter(function (r) { return r[0]; });
}
function bmBuildCB_(sh, row, p, uSel, info, pSel, sel) {
  var byAg = {}, byDay = {}, tot = [0, 0, 0, 0];   // [created, booked, visited, revenue]
  var get = function (o, k) { return o[k] || (o[k] = [0, 0, 0, 0]); };
  var ok = function (by) { var a = bmWho_(info, 'V', String(by)); return (!a.inc || (pSel && a.team !== pSel) || (sel && !sel[a.name])) ? null : a; };
  bmReadCd_().forEach(function (r) {
    if (r[0] < p.f || r[0] > p.t || (uSel && r[4] !== uSel)) return;
    var a = ok(r[3]); if (!a) return;
    get(byAg, a.name + '\u0001' + a.team)[0]++; get(byDay, r[0])[0]++; tot[0]++;
  });
  bmReadAd_().forEach(function (r) {
    if (r[A.D] < p.f || r[A.D] > p.t || (uSel && bmApUnit_(r) !== uSel)) return;
    var a = ok(r[A.BY]); if (!a) return;
    [get(byAg, a.name + '\u0001' + a.team), get(byDay, r[A.D]), tot].forEach(function (m) {
      m[1]++; if (r[A.VIS] === 'Yes') { m[2]++; m[3] += Number(r[A.AMT]) || 0; }
    });
  });
  var head = ['Appointment Created Count', 'Appointment Booked Count', 'Visited', 'Visited % (of booked)', 'Visit Revenue (Rs)'];
  var line = function (m) { return [m[0], m[1], m[2], bmPct_(m[2], m[1]), Math.round(m[3])]; };
  var keys = Object.keys(byAg).sort(function (a, b) { return (byAg[b][0] + byAg[b][1]) - (byAg[a][0] + byAg[a][1]); });
  var rr = keys.map(function (k) { var s = k.split('\u0001'); return [s[0], s[1]].concat(line(byAg[k])); });
  rr.push(['TOTAL', ''].concat(line(tot)));
  row = bmTable_(sh, row, 'Agent-wise - ' + (pSel ? pSel + ' - ' : '') + (uSel ? uSel + ' - ' : 'all units - ') + p.label, ['Agent', 'Team'].concat(head), rr, true);
  var days = Object.keys(byDay).filter(function (d) { return d >= p.f && d <= p.t; }).sort();
  var dr = days.map(function (d) { return [bmFmtD_(d), bmDow_(d)].concat(line(byDay[d])); });
  if (dr.length > 1) dr.push(['TOTAL', ''].concat(line(tot)));
  row = bmTable_(sh, row + 1, 'Day by day - ' + (uSel ? uSel + ' - ' : 'all units - ') + (sel ? 'selected agents' : pSel ? pSel + ' agents' : 'all backend agents'), ['Date', 'Day'].concat(head), dr, dr.length > 1);
  return row;
}
function bmLoadCreatedAll() { bmLoadCreated_(bmGraph_(), BM.START, bmYesterday_()); bmRebuildAll_(); }
function bmSum_(a, b) { if (b) for (var i = 0; i < a.length; i++) a[i] += b[i]; }

var AP_HEAD = ['Appointments', 'Completed', 'No Show', 'Cancelled', 'Others (Waiting / Attending / Pending)', 'Visited (bill on appt day)', 'Visited %', 'Visit Revenue (Rs)'];
function bmApRow_(a) { return [a[0], a[1], a[2], a[3], a[4], a[5], bmPct_(a[5], a[0]), Math.round(a[6])]; }
function bmTable_(sh, row, title, head, rows, hasTotal) {
  var w = head.length;
  sh.getRange(row, 1, 1, w).merge().setValue(title).setFontWeight('bold').setBackground(C.sec).setFontColor(C.title);
  sh.getRange(row + 1, 1, 1, w).setValues([head]).setFontWeight('bold').setBackground(C.head).setFontColor(C.headTxt)
    .setWrap(true).setVerticalAlignment('middle').setHorizontalAlignment('center');
  sh.setRowHeight(row + 1, 48);
  if (rows.length) {
    var rg = sh.getRange(row + 2, 1, rows.length, w);
    rg.setNumberFormat('0');   // numbers stay numbers; % columns are text (no leftover formats from earlier tables)
    sh.getRange(row + 2, 1, rows.length, 2).setNumberFormat('@');
    head.forEach(function (h, j) { if (/%/.test(h)) sh.getRange(row + 2, j + 1, rows.length, 1).setNumberFormat('@'); });
    rg.setValues(rows).setHorizontalAlignment('center');
    sh.getRange(row + 2, 1, rows.length, 1).setHorizontalAlignment('left');
    rg.setBorder(true, true, true, true, true, true, '#d0d7e5', SpreadsheetApp.BorderStyle.SOLID);
    if (rows.length <= 80) for (var i = 1; i < rows.length; i += 2) sh.getRange(row + 2 + i, 1, 1, w).setBackground(C.band);
    head.forEach(function (h, j) { if (/Revenue|Bill Amount/.test(h)) sh.getRange(row + 2, j + 1, rows.length, 1).setNumberFormat(IND_FMT); });
    if (hasTotal) sh.getRange(row + 1 + rows.length, 1, 1, w).setFontWeight('bold').setBackground(C.total);
  }
  return row + 2 + rows.length + 1;
}
// =================================================================== helpers
function bmToday_() { return Utilities.formatDate(new Date(), BM.TZ, 'yyyy-MM-dd'); }
function bmYesterday_() { return bmAdd_(bmToday_(), -1); }
function bmAdd_(ymd, n) { var p = ymd.split('-'); return Utilities.formatDate(new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]) + n * 86400000), 'UTC', 'yyyy-MM-dd'); }
function bmDays_(f, t) { var a = f.split('-'), b = t.split('-'); return Math.round((Date.UTC(+b[0], +b[1] - 1, +b[2]) - Date.UTC(+a[0], +a[1] - 1, +a[2])) / 86400000) + 1; }
function bmYmd_(v) {
  if (v instanceof Date) return Utilities.formatDate(v, BM.TZ, 'yyyy-MM-dd');
  var m = String(v || '').trim().match(/^(\d{4})-(\d{2})-(\d{2})/); return m ? m[1] + '-' + m[2] + '-' + m[3] : '';
}
var MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function bmParse_(v) {
  if (!v) return '';
  if (v instanceof Date) return Utilities.formatDate(v, BM.TZ, 'yyyy-MM-dd');
  var s = String(v).trim(), m;
  if ((m = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/))) return m[1] + '-' + ('0' + m[2]).slice(-2) + '-' + ('0' + m[3]).slice(-2);
  if ((m = s.match(/^(\d{1,2})-([A-Za-z]{3})-(\d{4})/))) { var i = MON.indexOf(m[2].charAt(0).toUpperCase() + m[2].slice(1, 3).toLowerCase()); if (i >= 0) return m[3] + '-' + ('0' + (i + 1)).slice(-2) + '-' + ('0' + m[1]).slice(-2); }
  if ((m = s.match(/^(\d{1,2})[\/.](\d{1,2})[\/.](\d{4})/))) return m[3] + '-' + ('0' + m[2]).slice(-2) + '-' + ('0' + m[1]).slice(-2);
  return '';
}
function bmFmtD_(ymd) { if (!ymd) return ''; var p = ymd.split('-'); return p[2] + '-' + MON[+p[1] - 1] + '-' + p[0]; }
function bmFmtT_(v) { var s = String(v || ''); if (!/^\d{4}-\d{2}-\d{2} /.test(s)) return s; return bmFmtD_(s.slice(0, 10)) + ' ' + s.slice(11, 19); }
function bmPct_(a, b) { return b ? (Math.round(a / b * 1000) / 10) + '%' : '0%'; }
function bmR1_(x) { return Math.round(x * 10) / 10; }
