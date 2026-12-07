/* ===================================================================
   BACKEND MIS REPORT  (day -1, no database)                                       7 Dec 2026
   Agent-wise backend report from three SharePoint files (Sales Reports Sanchu library, SalesTeam site):
     Call Log Archive /            Corefactor_CallLogs_<day>.csv              every backend call of that day
     Appointment Status Archive /  VetBuddy_AppointmentStatus_<day>.xlsx      every VetBuddy appointment of that day + status
     CRM Upload (or CRM Archive) / VetBuddy_GoodsServices_MTD_<from>_to_<to>.xlsx   the Sales Report file (bills)
   Report tabs: Agent Wise Report, Appointment Report, Appointment List, Inbound Report, Outbound Report,
                Inbound Hourly, Outbound Hourly, Not Connected List, Charts.   Change the yellow cells - the tab rebuilds.
   Agents tab:  who is who - Corefactor agent numbers and VetBuddy logins ("Created By") -> agent name and team.
                Include = No keeps an ID out of every report (front-desk logins are No by default).

   Rules
   - Appointments are counted on the APPOINTMENT day, for the agent whose VetBuddy login created them (Created By).
     Status from VetBuddy: Completed (Check Out / Completed), No Show, Cancelled, Others (waiting / attending / pending).
   - Visited = that customer (phone) has a VetBuddy bill on the appointment day (Sales Report file).
     Revenue = Net Sales - Net Return of those bills, split by the Billed Clinic (same as the Sales Report units).
   - Calls: Corefactor agent number -> agent. Busy Line Missed = "Unreachable (Agent)" (no agent free);
     Actual Missed = "Unanswered (Agent)". Callback status = first answered call with that customer up to the end of the next day.
   - Day -1: every morning yesterday is added and the day before is recalculated (its callbacks / late files).
     If yesterday's files are not in SharePoint yet, it tries again every hour until 6 PM.

   OWNER SETUP (once):
     1. Extensions > Apps Script > paste this file > Save > reload the sheet.
     2. Menu Backend MIS > 1. Set SharePoint login (the same Azure app values as the Sales Report sheet) > Allow.
     3. Menu Backend MIS > 2. Full rebuild (every day since 5 Nov 2026).
     4. Menu Backend MIS > 3. Turn ON daily refresh (9:30 AM).
   =================================================================== */

var BM = {
  TZ: 'Asia/Kolkata',
  START: '2026-11-05',
  SITE: 'sanchuhospital.sharepoint.com:/sites/SalesTeam',
  LIBRARY: 'Sales Reports Sanchu',
  CF_FOLDER: 'Call Log Archive',
  AP_FOLDER: 'Appointment Status Archive',
  VB_FOLDERS: ['CRM Upload', 'CRM Archive'],
  CF_RE: /^Corefactor_CallLogs_(\d{4}-\d{2}-\d{2})\.csv$/i,
  AP_RE: /^VetBuddy_AppointmentStatus_(\d{4}-\d{2}-\d{2})\.xlsx$/i,
  VB_RE: /^VetBuddy_GoodsServices_MTD_(\d{4}-\d{2}-\d{2})_to_(\d{4}-\d{2}-\d{2})\.xlsx$/i,
  SHEETJS: 'https://cdn.jsdelivr.net/npm/xlsx@0.18.5/dist/xlsx.full.min.js',
  RUN_HOUR: 9, RUN_MIN: 30, LAST_RETRY_HOUR: 18,
  FONT: 'Arial'
};
// first agent list (Call Desk agents and their VetBuddy logins); Corefactor numbers are learnt from the call logs
var PREFILL = [];   // [name, team, 'login1,login2']

var T = {
  AG: 'Agent Wise Report', AP: 'Appointment Report', APL: 'Appointment List', IN: 'Inbound Report', OUT: 'Outbound Report',
  INH: 'Inbound Hourly', OUTH: 'Outbound Hourly', NC: 'Not Connected List', CH: 'Charts',
  AGT: 'Agents', LOG: 'Run Log', AGG: 'Agg', MD: 'Missed Data', AD: 'Appt Data', CALLS: 'Calls', LISTS: 'Lists'
};
var ORDER = [T.AG, T.AP, T.APL, T.IN, T.OUT, T.INH, T.OUTH, T.NC, T.CH, T.AGT, T.LOG, T.AGG, T.MD, T.AD, T.CALLS, T.LISTS];
var HIDDEN = [T.AGG, T.MD, T.AD, T.CALLS, T.LISTS];
var REPORTS = [T.AG, T.AP, T.APL, T.IN, T.OUT, T.INH, T.OUTH, T.NC, T.CH];

var AGG_H = ['Date', 'Hour', 'Agent ID', 'Inbound Calls', 'Inbound Answered', 'Inbound Missed', 'Busy Missed', 'Actual Missed',
  'B 5min', 'B 1hr', 'B Same Day', 'B Next Day', 'B Not Called', 'B Not Answered',
  'A 5min', 'A 1hr', 'A Same Day', 'A Next Day', 'A Not Called', 'A Not Answered',
  'Inbound Talk (s)', 'Outbound Calls', 'Outbound Connected', 'Outbound Talk (s)'];
var M = { IN: 0, ANS: 1, MISS: 2, BUSY: 3, ACT: 4, B5: 5, B1: 6, BS: 7, BN: 8, BNC: 9, BNA: 10, A5: 11, A1: 12, AS: 13, AN: 14, ANC: 15, ANA: 16,
  ITALK: 17, OUT: 18, CONN: 19, OTALK: 20, N: 21 };
var MD_H = ['Call Id', 'Date', 'Missed At', 'Hour', 'Agent ID', 'Customer Phone', 'Customer Name', 'Type', 'Slab', 'Callback Attempts',
  'First Callback Attempt At', 'Customer Called Again - Answered At', 'Our Callback - Answered At', 'Connected At'];
var AD_H = ['Appt Date', 'Appt Time', 'Appointment ID', 'Created By', 'Client', 'Patient', 'Phone', 'Status', 'Status Group',
  'Appointment Type', 'Clinic', 'Visited', 'Bill Amount', 'Billed Unit', 'Creation Time'];
var A = { D: 0, TM: 1, ID: 2, BY: 3, CL: 4, PT: 5, PH: 6, ST: 7, SG: 8, TY: 9, UN: 10, VIS: 11, AMT: 12, BU: 13, CR: 14 };
var CALLS_H = ['Id', 'Call At', 'Date', 'Hour', 'Dir', 'Answered', 'Status', 'Agent ID', 'Phone', 'Name', 'Talk (s)'];
var AGT_H = ['Source', 'ID', 'Agent Name (edit)', 'Team (edit)', 'Include (Yes / No)', 'Records (last 30 days)', 'Last Seen'];
var SRC_CF = 'Corefactor number', SRC_VB = 'VetBuddy login';

var PERIODS = ['Yesterday', 'Last 7 days', 'This month', 'Last month', 'All data', 'Custom range'];
var SHOW_NC = ['Not connected only', 'All missed calls'];
var SG = ['Completed', 'No Show', 'Cancelled', 'Others'];
var ALL_AG = 'All agents';
var SLAB = { '5M': 'Connected within 5 min', '1H': 'Connected within 1 hour', 'SD': 'Connected same day', 'ND': 'Connected next day',
  'NC': 'Not Called', 'NA': 'Not Answered (Callback Tried)' };
var REASON = { B: 'Busy - no agent free', A: 'Actual - agent did not answer' };
var C = { title: '#1f3864', head: '#1f4e78', headTxt: '#ffffff', sec: '#d9e1f2', yellow: '#fff2cc', total: '#e2efda', note: '#595959', band: '#f7f9fc' };
var IND_FMT = '[>=10000000]##\\,##\\,##\\,##0;[>=100000]##\\,##\\,##0;##,##0';

// =================================================================== menu
function onOpen() {
  SpreadsheetApp.getUi().createMenu('Backend MIS')
    .addItem('1. Set SharePoint login', 'bmSetLogin')
    .addItem('2. Full rebuild (every day since 5 Nov 2026)', 'bmFullRebuild')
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
  try { var g = bmGraph_(); var n = bmList_(g, BM.CF_FOLDER, BM.CF_RE).length; ui.alert('SharePoint login works. Corefactor call log files found: ' + n); }
  catch (e) { ui.alert('SharePoint login did NOT work:\n' + e.message); }
}

function bmFullRebuild() {
  bmEnsureTabs_();
  var ss = SpreadsheetApp.getActive();
  [T.AGG, T.MD, T.AD, T.CALLS].forEach(function (n) { var sh = ss.getSheetByName(n); if (sh.getLastRow() > 1) sh.getRange(2, 1, sh.getLastRow() - 1, sh.getLastColumn()).clearContent(); });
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
    var st = JSON.parse(p.getProperty('BM_STATS') || '{"from":"","days":0,"calls":0,"appts":0,"missing":[]}');
    if (!st.from) st.from = d;
    var g = bmGraph_();
    var files = { cf: bmIndex_(bmList_(g, BM.CF_FOLDER, BM.CF_RE)), ap: bmIndex_(bmList_(g, BM.AP_FOLDER, BM.AP_RE)), vb: bmVbFiles_(g) };
    var store = bmReadCalls_(), names = {}, bills = {};
    while (d <= y) {
      if (Date.now() - t0 > 270000) {
        bmWriteCalls_(store, d);
        p.setProperty('BM_CURSOR', d + '|' + mode); p.setProperty('BM_STATS', JSON.stringify(st));
        bmLearnNames_(names);
        ScriptApp.newTrigger('bmContinue').timeBased().after(60 * 1000).create();
        return;
      }
      // calls of d and d+1 (callbacks up to the end of the next day)
      [d, bmAdd_(d, 1)].forEach(function (x) {
        if (x > y || store.loaded[x]) return;
        var it = files.cf[x];
        if (!it) { store.loaded[x] = 'missing'; return; }
        store.byDay[x] = bmParseCf_(bmDownload_(it).getDataAsString(), names); store.loaded[x] = 'ok';
      });
      if (store.loaded[d] === 'missing') st.missing.push('calls ' + d);
      var res = bmComputeCalls_(d, (store.byDay[d] || []).concat(store.byDay[bmAdd_(d, 1)] || []));
      bmReplace_(ss.getSheetByName(T.AGG), 0, d, d, res.agg, AGG_H.length);
      bmReplace_(ss.getSheetByName(T.MD), 1, d, d, res.missed, MD_H.length);
      st.calls += (store.byDay[d] || []).length;
      // appointments of d + bills of d
      var ait = files.ap[d];
      if (ait) {
        var mk = d.slice(0, 7);
        if (!bills[mk]) bills[mk] = bmBills_(files.vb[mk]);
        var appts = bmParseAp_(bmDownload_(ait).getBytes(), d, bills[mk]);
        bmReplace_(ss.getSheetByName(T.AD), 0, d, d, appts, AD_H.length);
        st.appts += appts.length;
        if (!bills[mk].has[d]) st.missing.push('bills ' + d);
      } else st.missing.push('appointments ' + d);
      st.days++;
      delete store.byDay[bmAdd_(d, -1)]; delete store.loaded[bmAdd_(d, -1)];
      d = bmAdd_(d, 1);
    }
    bmWriteCalls_(store, bmAdd_(y, -1));
    bmLearnNames_(names);
    p.deleteProperty('BM_CURSOR'); p.deleteProperty('BM_STATS');
    bmUpdateAgents_();
    var now = Utilities.formatDate(new Date(), BM.TZ, 'dd-MMM-yyyy hh:mm a');
    var miss = st.missing.filter(function (x) { return x.indexOf(y) >= 0; });
    p.setProperty('BM_LAST', JSON.stringify({ at: now, upto: y, days: st.days, calls: st.calls, appts: st.appts, missing: miss.join(', ') }));
    bmRebuildAll_();
    ss.getSheetByName(T.LOG).appendRow([now, mode, bmFmtD_(st.from) + ' to ' + bmFmtD_(y), st.days, st.calls, st.appts,
      st.missing.length ? 'Not in SharePoint yet: ' + st.missing.slice(-12).join(', ') : 'OK']);
    // yesterday's files late -> try again in an hour (until 6 PM)
    if (mode === 'DAILY' && miss.length && Number(Utilities.formatDate(new Date(), BM.TZ, 'H')) < BM.LAST_RETRY_HOUR) {
      bmClearTrig_('bmRetry'); ScriptApp.newTrigger('bmRetry').timeBased().after(60 * 60 * 1000).create();
    }
  } catch (e) {
    ss.getSheetByName(T.LOG).appendRow([Utilities.formatDate(new Date(), BM.TZ, 'dd-MMM-yyyy hh:mm a'), 'ERROR', '', '', '', '', String(e.message || e).slice(0, 400)]);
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
function bmAoa_(bytes) {
  var X = bmXlsx_(), wb = X.read(Utilities.base64Encode(bytes), { type: 'base64', cellDates: false });
  return X.utils.sheet_to_json(wb.Sheets[wb.SheetNames[0]], { header: 1, raw: true, defval: '' });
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
// Corefactor CSV -> calls  {id, at, d, h, dir, ans, st, ag, ph, nm, talk}
function bmParseCf_(text, names) {
  var rows = Utilities.parseCsv(text.replace(/^﻿/, '')), out = [];
  if (!rows.length) return out;
  var hd = rows[0], c = {
    at: bmCol_(hd, ['Call Date', 'Start Time']), ty: bmCol_(hd, ['Call Type']), nm: bmCol_(hd, ['Customer Name']), ph: bmCol_(hd, ['Customer Number']),
    an: bmCol_(hd, ['Agent Name']), ano: bmCol_(hd, ['Agent Number']), tt: bmCol_(hd, ['Total Time']), st: bmCol_(hd, ['Call Status']),
    id: bmCol_(hd, ['Id']), talk: bmCol_(hd, ['Talk Time'])
  };
  if (c.at < 0 || c.ty < 0 || c.st < 0) throw new Error('Corefactor file: columns Call Date / Call Type / Call Status not found');
  for (var i = 1; i < rows.length; i++) {
    var r = rows[i], at = String(r[c.at] || '').trim().slice(0, 19); if (!/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(at)) continue;
    if (at.length === 16) at += ':00';
    var dir = /^in/i.test(r[c.ty]) ? 'in' : 'out', status = String(r[c.st] || '').trim(), ans = /^answered$/i.test(status);
    var num = c.ano >= 0 ? bmPhone_(r[c.ano]) : '', an = c.an >= 0 ? String(r[c.an] || '').trim() : '';
    if (num && an && !/^unknown$/i.test(an)) names[num] = an;
    var ag = num || (dir === 'in' && !ans ? 'No agent free' : 'UNKNOWN');
    var talk = 0;
    if (ans) { talk = c.talk >= 0 && String(r[c.talk]).trim() !== '' ? bmSecs_(r[c.talk]) : bmSecs_(r[c.tt]); if (!talk && c.tt >= 0) talk = bmSecs_(r[c.tt]); }
    out.push({ id: c.id >= 0 ? String(r[c.id]) : at + i, at: at, d: at.slice(0, 10), h: Number(at.slice(11, 13)), dir: dir, ans: ans,
      st: dir === 'in' && !ans ? (/unreachable/i.test(status) ? 'B' : 'A') : '', ag: ag, ph: c.ph >= 0 ? bmPhone_(r[c.ph]) : '',
      nm: c.nm >= 0 ? String(r[c.nm] || '').trim() : '', talk: talk });
  }
  return out;
}
// Sales Report file -> bills per phone per day: {has: {day:1}, by: {'phone|day': {amt, units: {unit: amt}}}}
function bmBills_(item) {
  var o = { has: {}, by: {} };
  if (!item) return o;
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
    out.push([day, tm ? tm[1] : '', String(x[c.id]).trim(), String(x[c.by] || '').trim(), String(x[c.cl] || '').trim(), String(x[c.pt] || '').trim(), ph,
      st, bmGroupSt_(st), String(x[c.ty] || '').trim(), bmUnit_(x[c.un]), b ? 'Yes' : 'No', b ? Math.round(b.amt) : 0, bu, cr]);
  }
  return out;
}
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

// =================================================================== calls -> per date x hour x agent, missed list
function bmComputeCalls_(d, calls) {
  calls.sort(function (a, b) { return a.at < b.at ? -1 : a.at > b.at ? 1 : 0; });
  var byPh = {}, g = {}, missed = [], end = bmAdd_(d, 2) + ' 00:00:00';
  calls.forEach(function (c) { if (c.ph) (byPh[c.ph] = byPh[c.ph] || []).push(c); });
  calls.forEach(function (c) {
    if (c.d !== d) return;
    var k = c.h + '|' + c.ag; if (!g[k]) g[k] = bmZero_();
    var m = g[k];
    if (c.dir === 'in') {
      m[M.IN]++;
      if (c.ans) { m[M.ANS]++; m[M.ITALK] += c.talk; }
      else {
        m[M.MISS]++; m[c.st === 'B' ? M.BUSY : M.ACT]++;
        var again = '', cb = '', tryAt = '', list = c.ph ? byPh[c.ph] : [];
        for (var i = 0; i < list.length; i++) {
          var x = list[i]; if (x.at <= c.at || x.at >= end) continue;
          if (x.ans && x.dir === 'in' && !again) again = x.at;
          if (x.ans && x.dir === 'out' && !cb) cb = x.at;
          if (x.dir === 'out' && !tryAt) tryAt = x.at;
        }
        var conn = again && cb ? (again < cb ? again : cb) : (again || cb), tries = 0;
        list.forEach(function (x) { if (x.dir === 'out' && x.at > c.at && x.at <= (conn || end)) tries++; });
        var slab = !conn ? (tryAt ? 'NA' : 'NC') : bmMin_(c.at, conn) <= 5 ? '5M' : bmMin_(c.at, conn) <= 60 ? '1H' : conn.slice(0, 10) === d ? 'SD' : 'ND';
        var base = c.st === 'B' ? M.B5 : M.A5;
        m[base + ['5M', '1H', 'SD', 'ND', 'NC', 'NA'].indexOf(slab)]++;
        missed.push([c.id, d, c.at, c.h, c.ag, c.ph, c.nm, c.st, slab, tries, tryAt, again, cb, conn]);
      }
    } else {
      m[M.OUT]++;
      if (c.ans) { m[M.CONN]++; m[M.OTALK] += c.talk; }
    }
  });
  var agg = Object.keys(g).map(function (k) { var p = k.split('|'); return [d, Number(p[0]), p.slice(1).join('|')].concat(g[k]); });
  agg.sort(function (a, b) { return a[1] - b[1]; });
  return { agg: agg, missed: missed };
}
function bmMin_(a, b) {
  var t = function (s) { return Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10), +s.slice(11, 13), +s.slice(14, 16), +s.slice(17, 19)); };
  return (t(b) - t(a)) / 60000;
}

// raw calls kept for the next run (yesterday's calls are needed for the day-before's callbacks)
function bmReadCalls_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.CALLS), n = sh.getLastRow() - 1, s = { byDay: {}, loaded: {} };
  if (n < 1) return s;
  sh.getRange(2, 1, n, CALLS_H.length).getValues().forEach(function (r) {
    var d = bmYmd_(r[2]); if (!d) return;
    (s.byDay[d] = s.byDay[d] || []).push({ id: String(r[0]), at: String(r[1]), d: d, h: Number(r[3]), dir: r[4], ans: r[5] === 1 || r[5] === true || r[5] === '1',
      st: String(r[6]), ag: String(r[7]), ph: String(r[8]), nm: String(r[9]), talk: Number(r[10]) || 0 });
    s.loaded[d] = 'ok';
  });
  return s;
}
function bmWriteCalls_(s, keepFrom) {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.CALLS), rows = [];
  Object.keys(s.byDay).sort().forEach(function (d) {
    if (d < keepFrom) return;
    s.byDay[d].forEach(function (c) { rows.push([c.id, c.at, c.d, c.h, c.dir, c.ans ? 1 : 0, c.st, c.ag, c.ph, c.nm, c.talk]); });
  });
  if (sh.getLastRow() > 1) sh.getRange(2, 1, sh.getLastRow() - 1, CALLS_H.length).clearContent();
  if (rows.length) {
    if (sh.getMaxRows() < rows.length + 1) sh.insertRowsAfter(sh.getMaxRows(), rows.length + 1 - sh.getMaxRows());
    sh.getRange(2, 1, rows.length, CALLS_H.length).setValues(rows);
  }
}

// replaces the rows of days f..t (column dcol) in a hidden data tab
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

// =================================================================== tabs
function bmEnsureTabs_() {
  var ss = SpreadsheetApp.getActive();
  if (ss.getSpreadsheetTimeZone() !== BM.TZ) ss.setSpreadsheetTimeZone(BM.TZ);
  var made = false;
  ORDER.forEach(function (n) { if (!ss.getSheetByName(n)) { ss.insertSheet(n, ss.getSheets().length); made = true; } });
  var s1 = ss.getSheetByName('Sheet1'); if (s1 && s1.getLastRow() === 0 && ss.getSheets().length > ORDER.length) ss.deleteSheet(s1);
  if (!made && ss.getSheetByName(T.AGG).getRange(1, 1).getValue() === AGG_H[0]) return;
  bmHeader_(ss.getSheetByName(T.AGG), AGG_H, 'A:C');
  bmHeader_(ss.getSheetByName(T.MD), MD_H, 'A:N');
  bmHeader_(ss.getSheetByName(T.AD), AD_H, 'A:K'); ss.getSheetByName(T.AD).getRange('N:O').setNumberFormat('@');
  bmHeader_(ss.getSheetByName(T.CALLS), CALLS_H, 'A:J');
  var ag = ss.getSheetByName(T.AGT);
  bmHeader_(ag, AGT_H, 'A:E'); ag.setColumnWidths(1, 7, 170); ag.getRange('C:D').setBackground(C.yellow); ag.getRange(1, 1, 1, 7).setBackground(C.head);
  if (ag.getLastRow() < 2 && PREFILL.length) {
    var pre = [];
    PREFILL.forEach(function (a) { String(a[2] || '').split(',').forEach(function (l) { l = l.trim(); if (l) pre.push([SRC_VB, l, a[0], a[1], 'Yes', 0, '']); }); });
    if (pre.length) ag.getRange(2, 1, pre.length, 7).setValues(pre);
  }
  bmHeader_(ss.getSheetByName(T.LOG), ['Run Time', 'Mode', 'Days', 'Days Done', 'Calls', 'Appointments', 'Result'], 'A:C');
  var li = ss.getSheetByName(T.LISTS); li.clear();
  li.getRange(1, 1, 1, 3).setValues([['Period', 'Agent', 'Show']]);
  li.getRange(2, 1, PERIODS.length, 1).setValues(PERIODS.map(function (x) { return [x]; }));
  li.getRange(2, 3, SHOW_NC.length, 1).setValues(SHOW_NC.map(function (x) { return [x]; }));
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
FILTERS[T.AG] = ['period'];
FILTERS[T.AP] = ['agents', 'period'];
FILTERS[T.APL] = ['agent1', 'status', 'period'];
FILTERS[T.IN] = ['agents', 'period', 'hourAgent'];
FILTERS[T.OUT] = ['agents', 'period', 'hourAgent'];
FILTERS[T.INH] = ['agents', 'period'];
FILTERS[T.OUTH] = ['agents', 'period'];
FILTERS[T.NC] = ['show', 'agent1', 'period'];
FILTERS[T.CH] = ['agent1', 'period'];

function bmFilterRows_(name) {
  var rows = [];
  FILTERS[name].forEach(function (k) {
    if (k === 'agents') rows.push(['Agent 1', ALL_AG], ['Agent 2 (optional)', ''], ['Agent 3 (optional)', '']);
    if (k === 'agent1') rows.push(['Agent', ALL_AG]);
    if (k === 'show') rows.push(['Show', SHOW_NC[0]]);
    if (k === 'status') rows.push(['Status', 'All']);
    if (k === 'period') rows.push(['Period', 'Yesterday'], ['Custom From', ''], ['Custom To', '']);
    if (k === 'hourAgent') rows.push(['Section C Agent', '(as per filter)']);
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
    if (/^Agent|^Section C Agent/.test(lab)) rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('B2:B400'), true).setAllowInvalid(true).build();
    else if (lab === 'Period') rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('A2:A' + (PERIODS.length + 1)), true).build();
    else if (lab === 'Show') rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('C2:C' + (SHOW_NC.length + 1)), true).build();
    else if (lab === 'Status') rule = SpreadsheetApp.newDataValidation().requireValueInList(['All'].concat(SG).concat(['Visited', 'Not visited']), true).build();
    else if (/^Custom/.test(lab)) { rule = SpreadsheetApp.newDataValidation().requireDate().setAllowInvalid(true).build(); cell.setNumberFormat('dd-MMM-yyyy'); }
    if (rule) cell.setDataValidation(rule);
  });
  sh.getRange(3, 1).setValue('FILTERS  (change the yellow cells - the whole sheet updates)').setFontWeight('bold').setFontColor(C.title);
  sh.setColumnWidth(1, 190); sh.setColumnWidth(2, 190); sh.setColumnWidth(3, 20);
  for (var c = 4; c <= 26; c++) sh.setColumnWidth(c, 105);
}
function bmFilterVals_(sh, name) {
  var rows = bmFilterRows_(name), v = sh.getRange(4, 2, rows.length, 1).getValues(), o = { agents: [] };
  rows.forEach(function (r, i) {
    var lab = r[0], x = v[i][0];
    if (/^Agent/.test(lab)) { if (String(x).trim()) o.agents.push(String(x).trim()); }
    else if (lab === 'Period') o.period = String(x || 'Yesterday');
    else if (lab === 'Custom From') o.cf = x;
    else if (lab === 'Custom To') o.ct = x;
    else if (lab === 'Show') o.show = String(x || SHOW_NC[0]);
    else if (lab === 'Status') o.status = String(x || 'All');
    else if (lab === 'Section C Agent') o.hourAgent = String(x || '').trim();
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
// numbers -> names learnt from call logs that still carry the agent name
function bmLearnNames_(names) {
  var ks = Object.keys(names); if (!ks.length) return;
  var p = PropertiesService.getScriptProperties(), all = JSON.parse(p.getProperty('BM_NAMES') || '{}');
  ks.forEach(function (k) { all[k] = names[k]; });
  p.setProperty('BM_NAMES', JSON.stringify(all));
}
function bmUpdateAgents_() {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName(T.AGT), n = sh.getLastRow() - 1;
  var cur = n > 0 ? sh.getRange(2, 1, n, 7).getValues() : [], idx = {}, learnt = JSON.parse(PropertiesService.getScriptProperties().getProperty('BM_NAMES') || '{}');
  cur.forEach(function (r, i) { idx[(r[0] === SRC_VB ? 'V|' + String(r[1]).toLowerCase() : 'C|' + r[1])] = i; });
  var agg = bmReadAgg_(), last = agg.maxDate || bmYesterday_(), from = bmAdd_(last, -29), cnt = {}, seen = {}, raw = {};
  agg.rows.forEach(function (r) { var k = 'C|' + r[2]; if (r[0] >= from) cnt[k] = (cnt[k] || 0) + r[3 + M.IN] + r[3 + M.OUT]; if (!seen[k] || r[0] > seen[k]) seen[k] = r[0]; });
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
  if (cur.length) sh.getRange(2, 1, cur.length, 7).setValues(cur);
  sh.getRange(2, 5, Math.max(cur.length, 1), 1).setDataValidation(SpreadsheetApp.newDataValidation().requireValueInList(['Yes', 'No'], true).build());
  bmUpdateLists_();
}
function bmUpdateLists_() {
  var li = SpreadsheetApp.getActive().getSheetByName(T.LISTS), info = bmAgentInfo_(), names = {}, teams = {};
  Object.keys(info).forEach(function (k) { var a = info[k]; if (!a.inc) return; names[a.name] = 1; if (a.team) teams[a.team] = 1; });
  var list = [ALL_AG, '(as per filter)'].concat(Object.keys(teams).sort().map(function (t) { return 'Team: ' + t; }), Object.keys(names).sort());
  li.getRange('B2:B400').clearContent();
  li.getRange(2, 2, list.length, 1).setValues(list.map(function (x) { return [x]; }));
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
function bmReadAgg_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.AGG), n = sh.getLastRow() - 1, out = { rows: [], maxDate: '' };
  if (n < 1) return out;
  out.rows = sh.getRange(2, 1, n, AGG_H.length).getValues().map(function (r) { r[0] = bmYmd_(r[0]); return r; }).filter(function (r) { return r[0]; });
  out.rows.forEach(function (r) { if (r[0] > out.maxDate) out.maxDate = r[0]; });
  return out;
}
function bmReadAd_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.AD), n = sh.getLastRow() - 1;
  if (n < 1) return [];
  return sh.getRange(2, 1, n, AD_H.length).getValues().map(function (r) { r[0] = bmYmd_(r[0]); return r; }).filter(function (r) { return r[0]; });
}
function bmZero_(n) { var a = []; for (var i = 0; i < (n || M.N); i++) a.push(0); return a; }
function bmGroup_(agg, f, t, sel, info, keyFn) {
  var g = {};
  agg.rows.forEach(function (r) {
    if (r[0] < f || r[0] > t) return;
    var a = bmWho_(info, 'C', String(r[2]));
    if (!a.inc || (sel && !sel[a.name])) return;
    var k = keyFn(r, a); if (k == null) return;
    if (!g[k]) g[k] = bmZero_();
    for (var i = 0; i < M.N; i++) g[k][i] += Number(r[3 + i]) || 0;
  });
  return g;
}
// appointments: [appts, completed, noshow, cancelled, others, visited, revenue]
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
    case 'All data': f = BM.START; t = maxDate || y; break;
    case 'Custom range': f = bmParse_(o.cf) || y; t = bmParse_(o.ct) || f; if (t < f) { var x = f; f = t; t = x; } break;
    default: f = y; t = y;
  }
  if (t >= today) t = y;
  return { f: f, t: t, label: bmFmtD_(f) + '  to  ' + bmFmtD_(t) + '   (' + bmDays_(f, t) + ' days)' };
}

// =================================================================== rendering
function bmRebuildAll_() { REPORTS.forEach(function (n) { bmBuild_(n); }); }
function onEdit(e) {
  try {
    var sh = e.range.getSheet(), name = sh.getName();
    if (name === T.AGT) { bmUpdateLists_(); return; }
    if (REPORTS.indexOf(name) < 0) return;
    var n = bmFilterRows_(name).length;
    if (e.range.getColumn() <= 2 && e.range.getLastColumn() >= 2 && e.range.getRow() <= 3 + n && e.range.getLastRow() >= 4) bmBuild_(name);
  } catch (err) {}
}

var TITLES = {};
TITLES[T.AG] = 'Backend Agent Wise Report - Calls, VetBuddy Appointments, Status & Visited';
TITLES[T.AP] = 'Backend Appointment Report - VetBuddy Appointment Status & Visited (Sales Report)';
TITLES[T.APL] = 'Backend Appointment List - every appointment created by a backend agent';
TITLES[T.IN] = 'Backend Inbound Call Report - Missed Calls, Busy Line & Callbacks (Agent-wise)';
TITLES[T.OUT] = 'Backend Outbound Call Report - Connect & Talk Time (Agent-wise)';
TITLES[T.INH] = 'Backend Inbound Hourly Report';
TITLES[T.OUTH] = 'Backend Outbound Hourly Report';
TITLES[T.NC] = 'Backend Missed Calls - Action List';
TITLES[T.CH] = 'Backend Day-wise Trend';
var N_APPT = 'Appointments = VetBuddy appointments ON that day created by the agent\'s VetBuddy login (Created By). Status as in VetBuddy.';
var N_VIS = 'Visited = the customer has a VetBuddy bill on the appointment day (Sales Report file). Revenue = Net Sales - Net Return, split by Billed Clinic.';
var N_BUSY = 'Busy Line Missed = Corefactor "Unreachable (Agent)" (no agent free). Actual Missed = "Unanswered (Agent)" (rang an agent, not picked up).';
var N_CB = 'Connected = first answered call with that customer after the miss (our callback, or the customer calling again), up to the end of the next day.';

function bmBuild_(name) {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName(name);
  var o = bmFilterVals_(sh, name), agg = bmReadAgg_(), info = bmAgentInfo_(), p = bmPeriod_(o, agg.maxDate);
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
  if (name === T.AG) notes = ['Every backend agent. Period: ' + p.label, N_APPT, N_VIS, 'Agents tab: give agent numbers / VetBuddy logins a name and team; Include = No hides an ID.'];
  if (name === T.AP) notes = notes.concat([N_APPT, N_VIS, 'Agent filter applies to sections A, C, D and E. Section B lists every agent.']);
  if (name === T.APL) notes = notes.concat([N_VIS]);
  if (name === T.IN || name === T.INH) notes = notes.concat([N_BUSY, N_CB, name === T.IN ? 'Agent filter applies to section A. Section B lists every agent. Section C has its own agent box.' : 'Hour 10 = 10:00 to 10:59.']);
  if (name === T.OUT || name === T.OUTH) notes = notes.concat(['Outbound Connected = answered by the customer. Talk time = Corefactor talk time of connected calls.',
    name === T.OUT ? 'Agent filter applies to section A. Section B lists every agent. Section C has its own agent box.' : 'Hour 10 = 10:00 to 10:59.']);
  if (name === T.NC) notes = notes.concat(['Status: Connected within 5 min / 1 hour / same day / next day, Not Called, or Not Answered (Callback Tried).']);
  sh.getRange(4, 4, notes.length, 1).setValues(notes.map(function (x) { return [x]; })).setFontColor(C.note);

  if (name === T.AG) {
    ad = bmReadAd_();
    var gc = bmGroup_(agg, p.f, p.t, null, info, function (r, a) { return a.name + '\u0001' + a.team; });
    var ga = bmApGroup_(ad, p.f, p.t, null, info, function (r, a) { return a.name + '\u0001' + a.team; });
    var ks = {}; Object.keys(gc).concat(Object.keys(ga)).forEach(function (k) { ks[k] = 1; });
    var keys = Object.keys(ks).sort(function (a, b) { return ((ga[b] || [0])[0] - (ga[a] || [0])[0]) || (((gc[b] || bmZero_())[M.OUT]) - ((gc[a] || bmZero_())[M.OUT])); });
    var tc = bmZero_(), ta = bmZero_(7);
    keys.forEach(function (k) { bmSum_(tc, gc[k]); bmSum_(ta, ga[k]); });
    var rr = keys.map(function (k) { var s = k.split('\u0001'); return [s[0], s[1]].concat(bmAgRow_(gc[k] || bmZero_(), ga[k] || bmZero_(7))); });
    rr.push(['TOTAL', ''].concat(bmAgRow_(tc, ta)));
    row = bmTable_(sh, row, 'A. AGENT-WISE - calls, appointments & visited', ['Agent', 'Team'].concat(AG_HEAD), rr, true);
    row = bmSplit_(sh, row, 'B. VISIT REVENUE SPLIT BY UNIT (Billed Clinic, Rs) - agent-wise', ad, p, null, info, function (r, a) { return a.name; }, 'Agent');
    var gdc = bmGroup_(agg, p.f, p.t, null, info, function (r) { return r[0]; }), gda = bmApGroup_(ad, p.f, p.t, null, info, function (r) { return r[A.D]; });
    var dk = {}; Object.keys(gdc).concat(Object.keys(gda)).forEach(function (k) { dk[k] = 1; });
    var rd = Object.keys(dk).sort().map(function (d) { return [bmFmtD_(d)].concat(bmAgRow_(gdc[d] || bmZero_(), gda[d] || bmZero_(7))); });
    rd.push(['TOTAL'].concat(bmAgRow_(tc, ta)));
    row = bmTable_(sh, row, 'C. DAY-WISE - all backend agents', ['Date'].concat(AG_HEAD), rd, true);
  }
  if (name === T.AP) {
    ad = bmReadAd_();
    var g1 = bmApGroup_(ad, p.f, p.t, sel, info, function () { return 'Selected'; });
    row = bmTable_(sh, row, 'A. SUMMARY - selected agent(s) & period', ['Selection'].concat(AP_HEAD), [['Selected'].concat(bmApRow_(g1.Selected || bmZero_(7)))], false);
    row = bmKeyed_(sh, row, 'B. AGENT-WISE - all backend agents', 'Agent', bmApGroup_(ad, p.f, p.t, null, info, function (r, a) { return a.name; }));
    row = bmKeyed_(sh, row, 'C. UNIT-WISE (clinic of the appointment) - selected agent(s)', 'Unit', bmApGroup_(ad, p.f, p.t, sel, info, function (r) { return r[A.UN]; }));
    row = bmKeyed_(sh, row, 'D. APPOINTMENT TYPE-WISE - selected agent(s)', 'Appointment Type', bmApGroup_(ad, p.f, p.t, sel, info, function (r) { return r[A.TY] || '(blank)'; }));
    row = bmSplit_(sh, row, 'E. VISIT REVENUE SPLIT BY UNIT (Billed Clinic, Rs) - selected agent(s), by appointment unit', ad, p, sel, info, function (r) { return r[A.UN]; }, 'Appointment Unit');
  }
  if (name === T.APL) row = bmApList_(sh, row, o, p, sel, info);
  if (name === T.IN || name === T.OUT) {
    var isIn = name === T.IN, H = isIn ? IN_HEAD : OUT_HEAD, fn = isIn ? bmInRow_ : bmOutRow_;
    var g = bmGroup_(agg, p.f, p.t, sel, info, function () { return 'Selected'; });
    row = bmTable_(sh, row, 'A. SUMMARY - selected agent(s) & period', ['Selection'].concat(H), [['Selected'].concat(fn(g.Selected || bmZero_()))], false);
    var gb = bmGroup_(agg, p.f, p.t, null, info, function (r, a) { return a.name; });
    var kb = Object.keys(gb).filter(function (k) { return isIn ? gb[k][M.IN] > 0 : gb[k][M.OUT] > 0; })
      .sort(function (a, b) { return isIn ? gb[b][M.IN] - gb[a][M.IN] : gb[b][M.OUT] - gb[a][M.OUT]; });
    var tot = bmZero_(); kb.forEach(function (k) { bmSum_(tot, gb[k]); });
    var rb = kb.map(function (k) { return [k].concat(fn(gb[k])); }); rb.push(['TOTAL'].concat(fn(tot)));
    row = bmTable_(sh, row, 'B. AGENT-WISE - all agents, selected period', ['Agent'].concat(H), rb, true);
    var useOwn = o.hourAgent && o.hourAgent !== '(as per filter)';
    row = bmHours_(sh, row, 'C. HOURS-WISE - ' + (useOwn ? o.hourAgent : (sel ? 'agent(s) as per filter' : 'all agents')) + ' (Section C Agent box at the top)',
      agg, p, useOwn ? bmSel_([o.hourAgent], info) : sel, info, H, fn);
  }
  if (name === T.INH || name === T.OUTH) {
    var isI = name === T.INH, H2 = isI ? IN_HEAD : OUT_HEAD, fn2 = isI ? bmInRow_ : bmOutRow_;
    var gs = bmGroup_(agg, p.f, p.t, sel, info, function () { return 'Selected'; });
    row = bmTable_(sh, row, 'A. SUMMARY - selected agent(s) & period', ['Selection'].concat(H2), [['Selected'].concat(fn2(gs.Selected || bmZero_()))], false);
    row = bmHours_(sh, row, 'B. HOUR-WISE - selected agent(s) & period', agg, p, sel, info, H2, fn2);
  }
  if (name === T.NC) row = bmNcList_(sh, row, o, p, sel, info);
  if (name === T.CH) row = bmCharts_(sh, row, agg, p, sel, info);
  sh.getRange(start, 1, Math.max(row - start, 1), lc).setFontFamily(BM.FONT);
}
function bmSum_(a, b) { if (b) for (var i = 0; i < a.length; i++) a[i] += b[i]; }

var IN_HEAD = ['Inbound Calls', 'Inbound Answered', 'Inbound Missed', 'Missed % of Inbound', 'Busy Line Missed (No Agent Free)', 'Actual Missed (Agent Did Not Answer)',
  'Busy - Connected within 5 min', 'Busy - Connected within 1 hour', 'Busy - Connected same day', 'Busy - Connected next day', 'Busy - Not Called', 'Busy - Not Answered (Callback Tried)',
  'Actual - Connected within 5 min', 'Actual - Connected within 1 hour', 'Actual - Connected same day', 'Actual - Connected next day', 'Actual - Not Called', 'Actual - Not Answered (Callback Tried)',
  'Total Not Connected (Not Called + Not Answered)', 'Inbound Talk Time (hrs)'];
function bmInRow_(m) {
  return [m[M.IN], m[M.ANS], m[M.MISS], bmPct_(m[M.MISS], m[M.IN]), m[M.BUSY], m[M.ACT], m[M.B5], m[M.B1], m[M.BS], m[M.BN], m[M.BNC], m[M.BNA],
    m[M.A5], m[M.A1], m[M.AS], m[M.AN], m[M.ANC], m[M.ANA], m[M.BNC] + m[M.BNA] + m[M.ANC] + m[M.ANA], bmR1_(m[M.ITALK] / 3600)];
}
var OUT_HEAD = ['Outbound Calls', 'Outbound Connected', 'Outbound Not Connected', 'Outbound Connect %', 'Outbound Talk Time (hrs)', 'Avg Talk per Connected Call (min)'];
function bmOutRow_(m) {
  return [m[M.OUT], m[M.CONN], m[M.OUT] - m[M.CONN], bmPct_(m[M.CONN], m[M.OUT]), bmR1_(m[M.OTALK] / 3600), m[M.CONN] ? bmR1_(m[M.OTALK] / 60 / m[M.CONN]) : 0];
}
var AP_HEAD = ['Appointments', 'Completed', 'No Show', 'Cancelled', 'Others (Waiting / Attending / Pending)', 'Completed %', 'No Show %',
  'Visited (bill on appt day)', 'Visited %', 'Visit Revenue (Rs)', 'Revenue per Visit (Rs)'];
function bmApRow_(a) {
  return [a[0], a[1], a[2], a[3], a[4], bmPct_(a[1], a[0]), bmPct_(a[2], a[0]), a[5], bmPct_(a[5], a[0]), Math.round(a[6]), a[5] ? Math.round(a[6] / a[5]) : 0];
}
var AG_HEAD = ['Outbound Calls', 'Outbound Connected', 'Outbound Connect %', 'Talk Time (hrs, in + out)', 'Inbound Calls', 'Inbound Answered', 'Inbound Missed',
  'Appointments', 'Completed', 'No Show', 'Cancelled', 'Others', 'Visited (bill on appt day)', 'Visited %', 'Visit Revenue (Rs)', 'Appointments per 100 Connected'];
function bmAgRow_(m, a) {
  var conn = m[M.ANS] + m[M.CONN];
  return [m[M.OUT], m[M.CONN], bmPct_(m[M.CONN], m[M.OUT]), bmR1_((m[M.ITALK] + m[M.OTALK]) / 3600), m[M.IN], m[M.ANS], m[M.MISS],
    a[0], a[1], a[2], a[3], a[4], a[5], bmPct_(a[5], a[0]), Math.round(a[6]), conn ? bmR1_(a[0] * 100 / conn) : 0];
}
function bmKeyed_(sh, row, title, label, g) {
  var ks = Object.keys(g).sort(function (a, b) { return g[b][0] - g[a][0]; }), tot = bmZero_(7);
  ks.forEach(function (k) { bmSum_(tot, g[k]); });
  var rows = ks.map(function (k) { return [k].concat(bmApRow_(g[k])); }); rows.push(['TOTAL'].concat(bmApRow_(tot)));
  return bmTable_(sh, row, title, [label].concat(AP_HEAD), rows, true);
}
// rows = keyFn(appointment) ; columns = Billed Unit ; values = visit revenue (like the Sales Report unit split)
function bmSplit_(sh, row, title, ad, p, sel, info, keyFn, label) {
  var g = {}, units = {};
  ad.forEach(function (r) {
    if (r[A.D] < p.f || r[A.D] > p.t || r[A.VIS] !== 'Yes') return;
    var a = bmWho_(info, 'V', String(r[A.BY])); if (!a.inc || (sel && !sel[a.name])) return;
    var k = keyFn(r, a), u = r[A.BU] || '(no clinic)';
    units[u] = (units[u] || 0) + (Number(r[A.AMT]) || 0);
    g[k] = g[k] || {}; g[k][u] = (g[k][u] || 0) + (Number(r[A.AMT]) || 0);
  });
  var us = Object.keys(units).sort(function (a, b) { return units[b] - units[a]; });
  if (!us.length) return bmTable_(sh, row, title, [label, 'Total'], [['(no visits in this period)', 0]], false);
  var rows = Object.keys(g).map(function (k) { var t = 0, r = [k]; us.forEach(function (u) { var v = Math.round(g[k][u] || 0); r.push(v); t += v; }); r.push(t); return r; })
    .sort(function (a, b) { return b[b.length - 1] - a[a.length - 1]; });
  var tr = ['TOTAL'], tt = 0; us.forEach(function (u) { var v = Math.round(units[u]); tr.push(v); tt += v; }); tr.push(tt); rows.push(tr);
  var next = bmTable_(sh, row, title, [label].concat(us).concat(['Total']), rows, true);
  sh.getRange(row + 2, 2, rows.length, us.length + 1).setNumberFormat(IND_FMT);
  return next;
}
function bmHours_(sh, row, title, agg, p, sel, info, H, fn) {
  var gh = bmGroup_(agg, p.f, p.t, sel, info, function (r) { return String(r[1]); }), tot = bmZero_(), rows = [];
  for (var h = 0; h < 24; h++) { var m = gh[String(h)] || bmZero_(); bmSum_(tot, m); rows.push([h].concat(fn(m))); }
  rows.push(['TOTAL'].concat(fn(tot)));
  return bmTable_(sh, row, title, ['Hour'].concat(H), rows, true);
}
function bmTable_(sh, row, title, head, rows, hasTotal) {
  var w = head.length;
  sh.getRange(row, 1, 1, w).merge().setValue(title).setFontWeight('bold').setBackground(C.sec).setFontColor(C.title);
  sh.getRange(row + 1, 1, 1, w).setValues([head]).setFontWeight('bold').setBackground(C.head).setFontColor(C.headTxt)
    .setWrap(true).setVerticalAlignment('middle').setHorizontalAlignment('center');
  sh.setRowHeight(row + 1, 48);
  if (rows.length) {
    var rg = sh.getRange(row + 2, 1, rows.length, w);
    rg.setValues(rows).setHorizontalAlignment('center');
    sh.getRange(row + 2, 1, rows.length, 1).setHorizontalAlignment('left');
    rg.setBorder(true, true, true, true, true, true, '#d0d7e5', SpreadsheetApp.BorderStyle.SOLID);
    if (rows.length <= 80) for (var i = 1; i < rows.length; i += 2) sh.getRange(row + 2 + i, 1, 1, w).setBackground(C.band);
    head.forEach(function (h, j) { if (/Revenue|Bill Amount/.test(h)) sh.getRange(row + 2, j + 1, rows.length, 1).setNumberFormat(IND_FMT); });
    if (hasTotal) sh.getRange(row + 1 + rows.length, 1, 1, w).setFontWeight('bold').setBackground(C.total);
  }
  return row + 2 + rows.length + 1;
}
function bmApList_(sh, row, o, p, sel, info) {
  var rows = [], rev = 0;
  bmReadAd_().forEach(function (r) {
    if (r[A.D] < p.f || r[A.D] > p.t) return;
    var a = bmWho_(info, 'V', String(r[A.BY])); if (!a.inc || (sel && !sel[a.name])) return;
    if (o.status !== 'All') {
      if (o.status === 'Visited' && r[A.VIS] !== 'Yes') return;
      if (o.status === 'Not visited' && r[A.VIS] === 'Yes') return;
      if (SG.indexOf(o.status) >= 0 && r[A.SG] !== o.status) return;
    }
    rows.push([bmFmtD_(r[A.D]), String(r[A.TM]), a.name, String(r[A.BY]), String(r[A.CL]), String(r[A.PT]), String(r[A.PH]), String(r[A.TY]), String(r[A.UN]),
      String(r[A.ST]), String(r[A.SG]), String(r[A.VIS]), Number(r[A.AMT]) || 0, String(r[A.BU]), bmFmtT_(r[A.CR])]);
    rev += Number(r[A.AMT]) || 0;
  });
  var vis = rows.filter(function (r) { return r[11] === 'Yes'; }).length;
  sh.getRange(row, 1).setValue(rows.length + ' appointments   |   Visited ' + vis + '   |   Revenue Rs ' + Math.round(rev).toLocaleString('en-IN')).setFontWeight('bold');
  sh.getRange(row, 7, rows.length + 3, 1).setNumberFormat('@');
  return bmTable_(sh, row + 1, 'Appointments', ['Appt Date', 'Appt Time', 'Agent', 'Created By (VetBuddy login)', 'Client', 'Patient', 'Phone', 'Appointment Type',
    'Clinic', 'Status (VetBuddy)', 'Status Group', 'Visited', 'Bill Amount (Rs)', 'Billed Unit', 'Created At'], rows.slice(0, 20000), false);
}
function bmNcList_(sh, row, o, p, sel, info) {
  var md = SpreadsheetApp.getActive().getSheetByName(T.MD), n = md.getLastRow() - 1, rows = [];
  if (n > 0) md.getRange(2, 1, n, MD_H.length).getValues().forEach(function (r) {
    var d = bmYmd_(r[1]); if (!d || d < p.f || d > p.t) return;
    var a = bmWho_(info, 'C', String(r[4])); if (!a.inc || (sel && !sel[a.name])) return;
    var slab = String(r[8]), connected = /^(5M|1H|SD|ND)$/.test(slab);
    if (o.show === SHOW_NC[0] && connected) return;
    rows.push([a.name, bmFmtT_(r[2]), String(r[5]), String(r[6]), REASON[r[7]] || r[7], connected ? 'Connected' : SLAB[slab] || slab, Number(r[9]) || 0,
      bmFmtT_(r[10]), bmFmtT_(r[11]), bmFmtT_(r[12]), bmFmtT_(r[13]), connected ? SLAB[slab] : '']);
  });
  rows.sort(function (a, b) { return a[1] < b[1] ? 1 : -1; });
  sh.getRange(row, 1).setValue(rows.length + ' calls').setFontWeight('bold');
  sh.getRange(row, 3, rows.length + 3, 1).setNumberFormat('@');
  return bmTable_(sh, row + 1, o.show === SHOW_NC[0] ? 'Missed calls NOT connected (Not Called / Not Answered)' : 'All missed calls',
    ['Agent', 'Missed At', 'Customer Phone', 'Customer Name', 'Missed Reason', 'Status', 'Callback Attempts', 'First Callback Attempt At',
      'Customer Called Again - Answered At', 'Our Callback - Answered At', 'Connected At', 'Connect Slab'], rows.slice(0, 20000), false);
}
function bmCharts_(sh, row, agg, p, sel, info) {
  var gd = bmGroup_(agg, p.f, p.t, sel, info, function (r) { return r[0]; }), ga = bmApGroup_(bmReadAd_(), p.f, p.t, sel, info, function (r) { return r[A.D]; });
  var head = ['Date', 'Outbound Calls', 'Outbound Connected', 'Inbound Calls', 'Inbound Missed', 'Appointments', 'Completed', 'No Show', 'Visited', 'Visit Revenue (Rs)'];
  var rows = [], d = p.f;
  while (d <= p.t) { var m = gd[d] || bmZero_(), a = ga[d] || bmZero_(7); rows.push([bmFmtD_(d), m[M.OUT], m[M.CONN], m[M.IN], m[M.MISS], a[0], a[1], a[2], a[5], Math.round(a[6])]); d = bmAdd_(d, 1); }
  var top = row, next = bmTable_(sh, row, 'Day-wise numbers', head, rows, false);
  if (rows.length) {
    var hr = top + 1, n = rows.length + 1;
    sh.insertChart(sh.newChart().asLineChart().addRange(sh.getRange(hr, 1, n, 1)).addRange(sh.getRange(hr, 2, n, 2))
      .setPosition(top, 12, 0, 0).setOption('title', 'Outbound calls & connected').setOption('width', 720).setOption('height', 300).setOption('legend', { position: 'bottom' }).build());
    sh.insertChart(sh.newChart().asColumnChart().addRange(sh.getRange(hr, 1, n, 1)).addRange(sh.getRange(hr, 6, n, 4))
      .setPosition(top + 16, 12, 0, 0).setOption('title', 'Appointments, completed, no show, visited').setOption('width', 720).setOption('height', 300).setOption('legend', { position: 'bottom' }).build());
  }
  return Math.max(next, top + 33);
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
