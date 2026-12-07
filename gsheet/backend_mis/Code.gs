/* ===================================================================
   BACKEND MIS REPORT  (Corefactor backend calls, agent-wise, with VetBuddy visits)   7 Dec 2026
   Same layout as the unit "Call MIS Report", but every table is per BACKEND AGENT.

   Tabs you read            Inbound Report · Outbound Report · Agent Wise Report · Inbound Hourly · Outbound Hourly
                            Not Connected List · Visited List · Charts
   Change the yellow cells - the tab rebuilds itself in a few seconds.
   Behind the scenes        Agg (date x hour x agent), Missed Data, Visit Data (hidden), Agents (names / teams), Lists, Run Log

   Data comes every morning (~7:45 AM) from the Call Desk database (Supabase function public.backend_mis, sql/64).
   Each morning the last 9 days are reloaded, so call-backs made the next day and visits billed up to 7 days later
   are counted. Today's calls come tomorrow.

   OWNER SETUP (once):
     1. Run sql/64_backend_mis.sql in pgAdmin (it shows the MIS key).
     2. Extensions > Apps Script > paste this file > Save > reload the sheet.
     3. Menu Backend MIS > 1. Set MIS key (paste the key; skip if BM.KEY below is already filled) > Allow.
     4. Menu Backend MIS > 2. Full rebuild (loads every day since 5 Nov 2026 and builds all tabs).
     5. Menu Backend MIS > 3. Turn ON daily refresh.
     6. Agents tab: give the agent numbers (+91...) a name and a team; "No" in Include hides an agent.
   =================================================================== */

var BM = {
  TZ: 'Asia/Kolkata',
  SB_URL: 'https://ykmgbuooksizjqsyfhut.supabase.co',
  SB_ANON: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InlrbWdidW9va3Npempxc3lmaHV0Iiwicm9sZSI6ImFub24i' +
           'LCJpYXQiOjE3OTM3Nzk0MzcsImV4cCI6MjEwOTM1NTQzN30.-mfbJPEfIUIjgTboxviFqqMCHX7ex2Lh95ql-bTcDuQ',  // public anon key
  KEY: '',                  // the MIS key from sql/64 (or set it from the menu: Backend MIS > 1. Set MIS key)
  START: '2026-11-05',      // first full day of Corefactor data in the database
  RELOAD_DAYS: 9,           // each morning: yesterday and the 8 days before it
  CHUNK: 3,                 // days per database call
  RUN_HOUR: 7, RUN_MIN: 45,
  FONT: 'Arial'
};
var T = {
  IN: 'Inbound Report', OUT: 'Outbound Report', AG: 'Agent Wise Report', INH: 'Inbound Hourly', OUTH: 'Outbound Hourly',
  NC: 'Not Connected List', VL: 'Visited List', CH: 'Charts',
  AGT: 'Agents', AGG: 'Agg', MD: 'Missed Data', VD: 'Visit Data', LISTS: 'Lists', LOG: 'Run Log'
};
var ORDER = [T.IN, T.OUT, T.AG, T.INH, T.OUTH, T.NC, T.VL, T.CH, T.AGT, T.LOG, T.AGG, T.MD, T.VD, T.LISTS];
var HIDDEN = [T.AGG, T.MD, T.VD, T.LISTS];
var REPORTS = [T.IN, T.OUT, T.AG, T.INH, T.OUTH, T.NC, T.VL, T.CH];

var AGG_H = ['Date', 'Hour', 'Agent ID', 'Inbound Calls', 'Inbound Answered', 'Inbound Missed', 'Busy Missed', 'Actual Missed',
  'B 5min', 'B 1hr', 'B Same Day', 'B Next Day', 'B Not Called', 'B Not Answered',
  'A 5min', 'A 1hr', 'A Same Day', 'A Next Day', 'A Not Called', 'A Not Answered',
  'Inbound Talk (s)', 'Inbound Visited', 'Inbound Visit Revenue', 'Outbound Calls', 'Outbound Connected', 'Outbound Talk (s)',
  'Outbound Visited', 'Outbound Visit Revenue'];
// metric index (0-based, after Date/Hour/Agent)
var M = { IN: 0, ANS: 1, MISS: 2, BUSY: 3, ACT: 4, B5: 5, B1: 6, BS: 7, BN: 8, BNC: 9, BNA: 10, A5: 11, A1: 12, AS: 13, AN: 14, ANC: 15, ANA: 16,
  ITALK: 17, IVIS: 18, IREV: 19, OUT: 20, CONN: 21, OTALK: 22, OVIS: 23, OREV: 24, N: 25 };
var MD_H = ['Call Id', 'Date', 'Missed At', 'Hour', 'Agent ID', 'Customer Phone', 'Customer Name', 'Type', 'Slab', 'Callback Attempts',
  'First Callback Attempt At', 'Customer Called Again - Answered At', 'Our Callback - Answered At', 'Connected At'];
var VD_H = ['Call Date', 'Call Time', 'Agent ID', 'Direction', 'Customer Phone', 'Customer Name', 'Visit Date', 'Visit Unit', 'Bill Amount'];
var AGT_H = ['Agent ID (as in Corefactor)', 'Agent Name (edit)', 'Team (edit)', 'Include (Yes / No)', 'Calls (last 30 days loaded)', 'Last Seen'];

var PERIODS = ['Yesterday', 'Last 7 days', 'This month', 'Last month', 'All data', 'Custom range'];
var SHOW_NC = ['Not connected only', 'All missed calls'];
var DIRS = ['All', 'Outbound calls', 'Inbound calls'];
var ALL_AG = 'All agents';
var SLAB = { '5M': 'Connected within 5 min', '1H': 'Connected within 1 hour', 'SD': 'Connected same day', 'ND': 'Connected next day',
  'NC': 'Not Called', 'NA': 'Not Answered (Callback Tried)' };
var REASON = { B: 'Busy - no agent free', A: 'Actual - agent did not answer' };

var C = { title: '#1f3864', head: '#1f4e78', headTxt: '#ffffff', sec: '#d9e1f2', yellow: '#fff2cc', total: '#e2efda', note: '#595959', band: '#f7f9fc' };

// =================================================================== menu
function onOpen() {
  SpreadsheetApp.getUi().createMenu('Backend MIS')
    .addItem('1. Set MIS key', 'bmSetKey')
    .addItem('2. Full rebuild (all days since 5 Nov 2026)', 'bmFullRebuild')
    .addItem('3. Turn ON daily refresh (~7:45 AM)', 'bmDailyOn')
    .addSeparator()
    .addItem('Refresh now (last 9 days)', 'bmRefreshNow')
    .addItem('Rebuild report tabs only', 'bmRebuildReports')
    .addItem('Turn OFF daily refresh', 'bmDailyOff')
    .addItem('Status', 'bmStatus')
    .addToUi();
  try { bmEnsureTabs_(); } catch (e) {}
}

function bmSetKey() {
  var ui = SpreadsheetApp.getUi(), p = PropertiesService.getScriptProperties();
  var r = ui.prompt('Backend MIS key', 'Paste the key shown by sql/64_backend_mis.sql ("COPY THIS MIS KEY")' +
    (p.getProperty('BM_KEY') ? '\n(already set - leave empty to keep it)' : ''), ui.ButtonSet.OK_CANCEL);
  if (r.getSelectedButton() !== ui.Button.OK) return;
  var v = r.getResponseText().trim();
  if (v) p.setProperty('BM_KEY', v);
  bmEnsureTabs_();
  try { var y = bmYesterday_(); var res = bmRpc_(y, y); ui.alert('Key works. Yesterday: ' + res.agg.length + ' agent-hours, ' + res.missed.length + ' missed calls.'); }
  catch (e) { ui.alert('Key did NOT work:\n' + e.message); }
}

function bmFullRebuild() {
  bmEnsureTabs_();
  var ss = SpreadsheetApp.getActive();
  [T.AGG, T.MD, T.VD].forEach(function (n) { var sh = ss.getSheetByName(n); if (sh.getLastRow() > 1) sh.getRange(2, 1, sh.getLastRow() - 1, sh.getLastColumn()).clearContent(); });
  PropertiesService.getScriptProperties().setProperty('BM_CURSOR', BM.START + '|FULL REBUILD');
  PropertiesService.getScriptProperties().deleteProperty('BM_STATS');
  bmContinue();
}

function bmRefreshNow() { bmDaily(); try { SpreadsheetApp.getActive().toast('Backend MIS refreshed', 'Backend MIS', 5); } catch (e) {} }

function bmDaily() {
  var y = bmYesterday_();
  var f = bmAdd_(y, -(BM.RELOAD_DAYS - 1)); if (f < BM.START) f = BM.START;
  PropertiesService.getScriptProperties().setProperty('BM_CURSOR', f + '|DAILY');
  PropertiesService.getScriptProperties().deleteProperty('BM_STATS');
  bmContinue();
}

// loads from the saved cursor up to yesterday; if time runs short it books itself again in 1 minute
function bmContinue() {
  var lock = LockService.getScriptLock(); if (!lock.tryLock(30000)) return;
  try {
    bmClearTrig_('bmContinue');
    var p = PropertiesService.getScriptProperties(), cur = (p.getProperty('BM_CURSOR') || '').split('|');
    if (!cur[0]) return;
    bmEnsureTabs_();
    var t0 = Date.now(), y = bmYesterday_(), f = cur[0], mode = cur[1] || 'DAILY';
    var stats = JSON.parse(p.getProperty('BM_STATS') || '{"days":0,"calls":0,"missed":0,"visits":0}');
    while (f <= y) {
      if (Date.now() - t0 > 270000) {   // 4.5 min
        p.setProperty('BM_CURSOR', f + '|' + mode); p.setProperty('BM_STATS', JSON.stringify(stats));
        ScriptApp.newTrigger('bmContinue').timeBased().after(60 * 1000).create();
        return;
      }
      var t = bmAdd_(f, BM.CHUNK - 1); if (t > y) t = y;
      var res;
      try { res = bmRpc_(f, t); }
      catch (e) {   // a slow day: one day at a time
        if (f === t) throw e;
        t = f; res = bmRpc_(f, t);
      }
      bmStore_(f, t, res);
      stats.days += bmDays_(f, t);
      res.agg.forEach(function (r) { stats.calls += r[3 + M.IN] + r[3 + M.OUT]; });
      stats.missed += res.missed.length; stats.visits += res.visits.length;
      f = bmAdd_(t, 1);
    }
    p.deleteProperty('BM_CURSOR'); p.deleteProperty('BM_STATS');
    bmUpdateAgents_();
    var now = Utilities.formatDate(new Date(), BM.TZ, 'dd-MMM-yyyy hh:mm a');
    p.setProperty('BM_LAST', JSON.stringify({ at: now, upto: y, days: stats.days, calls: stats.calls }));
    bmRebuildAll_();
    SpreadsheetApp.getActive().getSheetByName(T.LOG).appendRow([now, mode, bmFmtD_(cur[0]) + ' to ' + bmFmtD_(y), stats.days, stats.calls, stats.missed, stats.visits, 'OK']);
  } catch (e) {
    var ss = SpreadsheetApp.getActive();
    ss.getSheetByName(T.LOG).appendRow([Utilities.formatDate(new Date(), BM.TZ, 'dd-MMM-yyyy hh:mm a'), 'ERROR', '', '', '', '', '', String(e.message || e).slice(0, 300)]);
    throw e;
  } finally { lock.releaseLock(); }
}

function bmRebuildReports() { bmEnsureTabs_(); bmUpdateAgents_(); bmRebuildAll_(); }

function bmDailyOn() {
  bmClearTrig_('bmDaily');
  ScriptApp.newTrigger('bmDaily').timeBased().atHour(BM.RUN_HOUR).nearMinute(BM.RUN_MIN).everyDays(1).inTimezone(BM.TZ).create();
  SpreadsheetApp.getUi().alert('Daily refresh is ON (about 7:45 AM every day).');
}
function bmDailyOff() { bmClearTrig_('bmDaily'); SpreadsheetApp.getUi().alert('Daily refresh is OFF.'); }
function bmStatus() {
  var p = PropertiesService.getScriptProperties(), l = JSON.parse(p.getProperty('BM_LAST') || '{}');
  var on = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'bmDaily'; });
  SpreadsheetApp.getUi().alert('Key set: ' + (p.getProperty('BM_KEY') ? 'yes' : 'NO') + '\nDaily refresh: ' + (on ? 'ON' : 'OFF') +
    '\nLast refresh: ' + (l.at || '-') + '\nData loaded up to: ' + (l.upto ? bmFmtD_(l.upto) : '-'));
}
function bmClearTrig_(fn) { ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === fn) ScriptApp.deleteTrigger(t); }); }

// =================================================================== database
function bmRpc_(f, t) {
  var key = PropertiesService.getScriptProperties().getProperty('BM_KEY') || BM.KEY;
  if (!key) throw new Error('MIS key not set. Menu Backend MIS > 1. Set MIS key.');
  var r = UrlFetchApp.fetch(BM.SB_URL + '/rest/v1/rpc/backend_mis', {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    headers: { apikey: BM.SB_ANON, Authorization: 'Bearer ' + BM.SB_ANON },
    payload: JSON.stringify({ p_key: key, p_from: f, p_to: t })
  });
  if (r.getResponseCode() !== 200) throw new Error('Database ' + r.getResponseCode() + ' (' + f + ' to ' + t + '): ' + r.getContentText().slice(0, 300));
  return JSON.parse(r.getContentText());
}

// replaces the rows of days f..t in Agg / Missed Data / Visit Data
function bmStore_(f, t, res) {
  var ss = SpreadsheetApp.getActive();
  bmReplace_(ss.getSheetByName(T.AGG), 0, f, t, res.agg, AGG_H.length);
  bmReplace_(ss.getSheetByName(T.MD), 1, f, t, res.missed.map(function (r) { return r.map(function (v) { return v == null ? '' : v; }); }), MD_H.length);
  bmReplace_(ss.getSheetByName(T.VD), 0, f, t, res.visits, VD_H.length);
}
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
  bmHeader_(ss.getSheetByName(T.MD), MD_H, 'A:I'); ss.getSheetByName(T.MD).getRange('K:N').setNumberFormat('@');
  bmHeader_(ss.getSheetByName(T.VD), VD_H, 'A:H');
  bmHeader_(ss.getSheetByName(T.AGT), AGT_H, 'A:D');
  var ag = ss.getSheetByName(T.AGT);
  ag.setColumnWidths(1, 6, 170); ag.getRange('B:C').setBackground(C.yellow); ag.getRange(1, 1, 1, 6).setBackground(C.head);
  bmHeader_(ss.getSheetByName(T.LOG), ['Run Time', 'Mode', 'Days Loaded', 'Days', 'Calls', 'Missed Calls', 'Visits', 'Result'], 'A:C');
  var li = ss.getSheetByName(T.LISTS); li.clear();
  li.getRange(1, 1, 1, 4).setValues([['Period', 'Agent', 'Show', 'Calls']]);
  li.getRange(2, 1, PERIODS.length, 1).setValues(PERIODS.map(function (x) { return [x]; }));
  li.getRange(2, 3, SHOW_NC.length, 1).setValues(SHOW_NC.map(function (x) { return [x]; }));
  li.getRange(2, 4, DIRS.length, 1).setValues(DIRS.map(function (x) { return [x]; }));
  REPORTS.forEach(function (n) { bmSetupFilters_(ss.getSheetByName(n), n); });
  ORDER.forEach(function (n, i) { var sh = ss.getSheetByName(n); ss.setActiveSheet(sh); ss.moveActiveSheet(i + 1); });
  HIDDEN.forEach(function (n) { ss.getSheetByName(n).hideSheet(); });
  ss.setActiveSheet(ss.getSheetByName(T.IN));
}
function bmHeader_(sh, h, textCols) {
  sh.getRange(1, 1, 1, h.length).setValues([h]).setFontWeight('bold').setBackground(C.head).setFontColor(C.headTxt).setWrap(true);
  sh.setFrozenRows(1);
  if (textCols) sh.getRange(textCols).setNumberFormat('@');
}

// filter block rows 3-10, columns A (label) B (yellow) D (info)
var FILTERS = {};
FILTERS[T.IN] = ['agents', 'period', 'hourAgent'];
FILTERS[T.OUT] = ['agents', 'period', 'hourAgent'];
FILTERS[T.INH] = ['agents', 'period'];
FILTERS[T.OUTH] = ['agents', 'period'];
FILTERS[T.AG] = ['period'];
FILTERS[T.CH] = ['agent1', 'period'];
FILTERS[T.NC] = ['show', 'agent1', 'period'];
FILTERS[T.VL] = ['dir', 'agent1', 'period'];

function bmFilterRows_(name) {
  var f = FILTERS[name], rows = [];
  f.forEach(function (k) {
    if (k === 'agents') rows.push(['Agent 1', ALL_AG], ['Agent 2 (optional)', ''], ['Agent 3 (optional)', '']);
    if (k === 'agent1') rows.push(['Agent', ALL_AG]);
    if (k === 'show') rows.push(['Show', SHOW_NC[0]]);
    if (k === 'dir') rows.push(['Calls', DIRS[0]]);
    if (k === 'period') rows.push(['Period', 'Yesterday'], ['Custom From', ''], ['Custom To', '']);
    if (k === 'hourAgent') rows.push(['Section C Agent', '(as per filter)']);
  });
  return rows;
}
function bmSetupFilters_(sh, name) {
  sh.clear(); sh.clearConditionalFormatRules();
  sh.getCharts().forEach(function (c) { sh.removeChart(c); });
  sh.getRange('A:Z').setFontFamily(BM.FONT).setFontSize(10);
  var rows = bmFilterRows_(name);
  sh.getRange(4, 1, rows.length, 2).setValues(rows);
  sh.getRange(4, 1, rows.length, 1).setFontWeight('bold');
  sh.getRange(4, 2, rows.length, 1).setBackground(C.yellow).setFontWeight('bold').setHorizontalAlignment('left');
  var li = SpreadsheetApp.getActive().getSheetByName(T.LISTS);
  rows.forEach(function (r, i) {
    var cell = sh.getRange(4 + i, 2), lab = r[0], rule = null;
    if (/^Agent|^Section C Agent/.test(lab)) rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('B2:B400'), true).setAllowInvalid(true).build();
    else if (lab === 'Period') rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('A2:A' + (PERIODS.length + 1)), true).build();
    else if (lab === 'Show') rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('C2:C' + (SHOW_NC.length + 1)), true).build();
    else if (lab === 'Calls') rule = SpreadsheetApp.newDataValidation().requireValueInRange(li.getRange('D2:D' + (DIRS.length + 1)), true).build();
    else if (/^Custom/.test(lab)) { rule = SpreadsheetApp.newDataValidation().requireDate().setAllowInvalid(true).build(); cell.setNumberFormat('dd-MMM-yyyy'); }
    if (rule) cell.setDataValidation(rule);
  });
  sh.getRange(3, 1).setValue('FILTERS  (change the yellow cells - the whole sheet updates)').setFontWeight('bold').setFontColor(C.title);
  sh.setColumnWidth(1, 190); sh.setColumnWidth(2, 190); sh.setColumnWidth(3, 20);
  for (var c = 4; c <= 24; c++) sh.setColumnWidth(c, 105);
  sh.setFrozenRows(0);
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
    else if (lab === 'Calls') o.dir = String(x || DIRS[0]);
    else if (lab === 'Section C Agent') o.hourAgent = String(x || '').trim();
  });
  o.nRows = rows.length;
  return o;
}

// =================================================================== agents
function bmAgentInfo_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.AGT), n = sh.getLastRow() - 1, map = {};
  if (n > 0) sh.getRange(2, 1, n, 4).getValues().forEach(function (r) {
    var id = String(r[0]).trim(); if (!id) return;
    map[id] = { name: String(r[1]).trim() || id, team: String(r[2]).trim(), inc: String(r[3]).trim().toLowerCase() !== 'no' };
  });
  return map;
}
function bmUpdateAgents_() {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName(T.AGT), agg = bmReadAgg_();
  var n = sh.getLastRow() - 1, cur = n > 0 ? sh.getRange(2, 1, n, 6).getValues() : [], idx = {};
  cur.forEach(function (r, i) { idx[String(r[0]).trim()] = i; });
  var last = agg.maxDate || bmYesterday_(), from = bmAdd_(last, -29), cnt = {}, seen = {};
  agg.rows.forEach(function (r) {
    var id = String(r[2]); if (r[0] >= from) cnt[id] = (cnt[id] || 0) + r[3 + M.IN] + r[3 + M.OUT];
    if (!seen[id] || r[0] > seen[id]) seen[id] = r[0];
  });
  Object.keys(seen).forEach(function (id) {
    if (idx[id] == null) {
      var named = !/^\+?\d[\d\s-]{8,}$/.test(id);
      cur.push([id, named ? id : '', id === 'No agent free' || id === 'UNKNOWN' ? 'Not assigned' : '', 'Yes', 0, '']);
      idx[id] = cur.length - 1;
    }
  });
  cur.forEach(function (r) { var id = String(r[0]).trim(); r[4] = cnt[id] || 0; r[5] = seen[id] ? bmFmtD_(seen[id]) : r[5]; });
  cur.sort(function (a, b) { return b[4] - a[4]; });
  if (cur.length) sh.getRange(2, 1, cur.length, 6).setValues(cur);
  sh.getRange(2, 4, Math.max(cur.length, 1), 1).setDataValidation(SpreadsheetApp.newDataValidation().requireValueInList(['Yes', 'No'], true).build());
  bmUpdateLists_();
}
function bmUpdateLists_() {
  var ss = SpreadsheetApp.getActive(), li = ss.getSheetByName(T.LISTS), info = bmAgentInfo_(), names = {}, teams = {};
  Object.keys(info).forEach(function (id) { var a = info[id]; if (!a.inc) return; names[a.name] = 1; if (a.team) teams[a.team] = 1; });
  var list = [ALL_AG, '(as per filter)'].concat(Object.keys(teams).sort().map(function (t) { return 'Team: ' + t; }), Object.keys(names).sort());
  li.getRange('B2:B400').clearContent();
  li.getRange(2, 2, list.length, 1).setValues(list.map(function (x) { return [x]; }));
}
// names chosen in the filter -> set of agent names (null = all)
function bmSel_(chosen, info) {
  var s = {}, any = false;
  for (var i = 0; i < chosen.length; i++) {
    var c = chosen[i];
    if (!c || c === '(as per filter)') continue;
    if (c === ALL_AG) return null;
    any = true;
    if (/^Team: /.test(c)) { var tm = c.slice(6); Object.keys(info).forEach(function (id) { if (info[id].team === tm) s[info[id].name] = 1; }); }
    else s[c] = 1;
  }
  return any ? s : null;
}

// =================================================================== data reading
function bmReadAgg_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(T.AGG), n = sh.getLastRow() - 1, out = { rows: [], maxDate: '', minDate: '' };
  if (n < 1) return out;
  out.rows = sh.getRange(2, 1, n, AGG_H.length).getValues().map(function (r) { r[0] = bmYmd_(r[0]); return r; }).filter(function (r) { return r[0]; });
  out.rows.forEach(function (r) { if (r[0] > out.maxDate) out.maxDate = r[0]; if (!out.minDate || r[0] < out.minDate) out.minDate = r[0]; });
  return out;
}
function bmZero_() { var a = []; for (var i = 0; i < M.N; i++) a.push(0); return a; }
function bmAdd3_(a, r) { for (var i = 0; i < M.N; i++) a[i] += Number(r[3 + i]) || 0; }
// sums agg rows in [f,t] for agents in sel (null = all), grouped by keyFn(row, name) (null key = skip)
function bmGroup_(agg, f, t, sel, info, keyFn) {
  var g = {};
  agg.rows.forEach(function (r) {
    if (r[0] < f || r[0] > t) return;
    var id = String(r[2]), a = info[id] || { name: id, team: '', inc: true };
    if (!a.inc) return;
    if (sel && !sel[a.name]) return;
    var k = keyFn(r, a); if (k == null) return;
    if (!g[k]) g[k] = bmZero_();
    bmAdd3_(g[k], r);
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
  return { f: f, t: t, days: bmDays_(f, t), label: bmFmtD_(f) + '  to  ' + bmFmtD_(t) + '   (' + bmDays_(f, t) + ' days)' };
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

function bmBuild_(name) {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName(name);
  var o = bmFilterVals_(sh, name), agg = bmReadAgg_(), info = bmAgentInfo_(), p = bmPeriod_(o, agg.maxDate);
  var last = JSON.parse(PropertiesService.getScriptProperties().getProperty('BM_LAST') || '{}');
  var start = 4 + o.nRows + 1;   // first row after the filter block
  var lr = Math.max(sh.getLastRow(), start), lc = Math.max(sh.getLastColumn(), 24);
  sh.getCharts().forEach(function (c) { sh.removeChart(c); });
  sh.getRange(start, 1, lr - start + 1, lc).breakApart().clear();
  sh.setRowHeights(start, lr - start + 1, 21);
  sh.getRange(1, 3, 1, lc - 2).clear();
  sh.getRange(4, 4, start - 4, lc - 3).clear();
  var titles = {};
  titles[T.IN] = 'Backend Inbound Call Report - Missed Calls, Busy Line, Callbacks & Visits (Agent-wise)';
  titles[T.OUT] = 'Backend Outbound Call Report - Connect, Talk Time & Visits (Agent-wise)';
  titles[T.AG] = 'Backend Agent Wise Report - Calls, Talk Time & Visited';
  titles[T.INH] = 'Backend Inbound Hourly Report - Missed Calls, Busy Line & Connect';
  titles[T.OUTH] = 'Backend Outbound Hourly Report';
  titles[T.NC] = 'Backend Missed Calls - Action List';
  titles[T.VL] = 'Backend Visited List - customers who visited within 7 days of a backend call';
  titles[T.CH] = 'Backend Day-wise Trend';
  sh.getRange(1, 1).setValue(titles[name]).setFontSize(14).setFontWeight('bold').setFontColor(C.title);
  sh.getRange(2, 1).setValue('Last refreshed: ' + (last.at || '-') + '   |   Data loaded up to: ' + (last.upto ? bmFmtD_(last.upto) : '-') +
    '   |   Days reloaded this run: ' + (last.days || 0) + '   |   Calls in those days: ' + (last.calls || 0)).setFontColor(C.note).setFontStyle('italic');

  var sel = bmSel_(o.agents, info);
  var info1 = sel ? 'Showing agents: ' + o.agents.filter(function (x) { return x && x !== '(as per filter)'; }).join(', ') : 'Showing: all backend agents';
  var notes = [info1, 'Period: ' + p.label, 'Period: Yesterday (default), Last 7 days, This month, Last month, All data, or Custom range (fill Custom From / To).'];
  var row = start;
  if (name === T.IN || name === T.INH) {
    notes.push('Busy Line Missed = Corefactor "Unreachable (Agent)": the call came when no backend agent was free (all busy / not reachable). Actual Missed = "Unanswered (Agent)": it rang an agent and was not picked up.',
      'Connected = first ANSWERED call with that customer after the miss (our call back, or the customer calling again and getting answered), up to the end of the next day.',
      'Visited = VetBuddy bill within 7 days after a connected call; credited to the last backend call before the bill.');
    if (name === T.IN) notes.push('Agent filter applies to section A. Section B lists every agent. Section C (hours-wise) has its own agent box (default: as per this filter).');
    else notes.push('Agent filter applies to the whole sheet. Hour 10 = 10:00 to 10:59.');
  }
  if (name === T.OUT || name === T.OUTH) {
    notes.push('Outbound Connected = outbound call answered by the customer. Talk time = Corefactor talk time of connected calls.',
      'Visited = VetBuddy bill within 7 days after a connected call; credited to the last backend call before the bill (one credit per visit day).');
    if (name === T.OUT) notes.push('Agent filter applies to section A. Section B lists every agent. Section C (hours-wise) has its own agent box (default: as per this filter).');
    else notes.push('Agent filter applies to the whole sheet. Hour 10 = 10:00 to 10:59.');
  }
  if (name === T.AG) notes = ['Every backend agent for the period. "No agent free" = inbound calls that came when no agent was free (not an agent).', 'Period: ' + p.label,
    'Visited = VetBuddy bill within 7 days after a connected call; credited to the last backend call before the bill. Visit % = Visited / (Inbound Answered + Outbound Connected).',
    'Give agent numbers a name and team in the Agents tab.'];
  if (name === T.NC) notes = [info1, 'Period: ' + p.label, 'Status: Connected within 5 min / 1 hour / same day / next day, Not Called, or Not Answered (Callback Tried). "No agent free" = Busy line missed calls (no agent rang).'];
  if (name === T.VL) notes = [info1, 'Period (call date): ' + p.label, 'Each row = one connected backend call followed by a VetBuddy bill within 7 days (last backend call before the bill gets the credit).'];
  if (name === T.CH) notes = [info1, 'Period: ' + p.label];
  sh.getRange(4, 4, notes.length, 1).setValues(notes.map(function (x) { return [x]; })).setFontColor(C.note).setWrap(false);

  if (name === T.IN || name === T.OUT) {
    var isIn = name === T.IN, H = isIn ? IN_HEAD : OUT_HEAD, fn = isIn ? bmInRow_ : bmOutRow_;
    var g = bmGroup_(agg, p.f, p.t, sel, info, function () { return 'Selected'; });
    row = bmTable_(sh, row, 'A. SUMMARY - selected agent(s) & period', ['Selection'].concat(H), [['Selected'].concat(fn(g.Selected || bmZero_()))], false);
    var ga = bmGroup_(agg, p.f, p.t, null, info, function (r, a) { return a.name; });
    var keys = Object.keys(ga).filter(function (k) { return isIn ? ga[k][M.IN] > 0 : ga[k][M.OUT] > 0; })
      .sort(function (a, b) { return isIn ? ga[b][M.IN] - ga[a][M.IN] : ga[b][M.OUT] - ga[a][M.OUT]; });
    var tot = bmZero_(); keys.forEach(function (k) { for (var i = 0; i < M.N; i++) tot[i] += ga[k][i]; });
    var rowsB = keys.map(function (k) { return [k].concat(fn(ga[k])); });
    rowsB.push(['TOTAL'].concat(fn(tot)));
    row = bmTable_(sh, row, 'B. AGENT-WISE - all agents, selected period', ['Agent'].concat(H), rowsB, true);
    var hsel = o.hourAgent && o.hourAgent !== '(as per filter)' ? bmSel_([o.hourAgent], info) : sel;
    row = bmHours_(sh, row, 'C. HOURS-WISE - ' + (o.hourAgent && o.hourAgent !== '(as per filter)' ? o.hourAgent : (sel ? 'agent(s) as per filter' : 'all agents')) + ' (Section C Agent box at the top)',
      agg, p, hsel, info, H, fn);
  }
  if (name === T.INH || name === T.OUTH) {
    var isI = name === T.INH, H2 = isI ? IN_HEAD : OUT_HEAD, fn2 = isI ? bmInRow_ : bmOutRow_;
    var g2 = bmGroup_(agg, p.f, p.t, sel, info, function () { return 'Selected'; });
    row = bmTable_(sh, row, 'A. SUMMARY - selected agent(s) & period', ['Selection'].concat(H2), [['Selected'].concat(fn2(g2.Selected || bmZero_()))], false);
    row = bmHours_(sh, row, 'B. HOUR-WISE - selected agent(s) & period', agg, p, sel, info, H2, fn2);
  }
  if (name === T.AG) {
    var gg = bmGroup_(agg, p.f, p.t, null, info, function (r, a) { return a.name + '\u0001' + a.team; });
    var ks = Object.keys(gg).sort(function (a, b) { var x = gg[a], y = gg[b]; return (y[M.OUT] + y[M.IN]) - (x[M.OUT] + x[M.IN]); });
    var tt = bmZero_(); ks.forEach(function (k) { for (var i = 0; i < M.N; i++) tt[i] += gg[k][i]; });
    var rr = ks.map(function (k) { var s = k.split('\u0001'); return [s[0], s[1]].concat(bmAgRow_(gg[k])); });
    rr.push(['TOTAL', ''].concat(bmAgRow_(tt)));
    row = bmTable_(sh, row, 'A. AGENT-WISE - selected period', ['Agent', 'Team'].concat(AG_HEAD), rr, true);
    var gd = bmGroup_(agg, p.f, p.t, null, info, function (r) { return r[0]; });
    var dk = Object.keys(gd).sort();
    var rd = dk.map(function (d) { return [bmFmtD_(d)].concat(bmAgRow_(gd[d])); });
    rd.push(['TOTAL'].concat(bmAgRow_(tt)));
    row = bmTable_(sh, row, 'B. DAY-WISE - all agents', ['Date'].concat(AG_HEAD), rd, true);
  }
  if (name === T.CH) row = bmCharts_(sh, row, agg, p, sel, info);
  if (name === T.NC) row = bmNcList_(sh, row, o, p, sel, info);
  if (name === T.VL) row = bmVisitList_(sh, row, o, p, sel, info);
  sh.getRange(start, 1, Math.max(row - start, 1), lc).setFontFamily(BM.FONT);
}

var IN_HEAD = ['Inbound Calls', 'Inbound Answered', 'Inbound Missed', 'Missed % of Inbound', 'Busy Line Missed (No Agent Free)', 'Actual Missed (Agent Did Not Answer)',
  'Busy - Connected within 5 min', 'Busy - Connected within 1 hour', 'Busy - Connected same day', 'Busy - Connected next day', 'Busy - Not Called', 'Busy - Not Answered (Callback Tried)',
  'Actual - Connected within 5 min', 'Actual - Connected within 1 hour', 'Actual - Connected same day', 'Actual - Connected next day', 'Actual - Not Called', 'Actual - Not Answered (Callback Tried)',
  'Total Not Connected (Not Called + Not Answered)', 'Inbound Talk Time (hrs)', 'Visited (within 7 days)', 'Visit Revenue (Rs)'];
function bmInRow_(m) {
  return [m[M.IN], m[M.ANS], m[M.MISS], bmPct_(m[M.MISS], m[M.IN]), m[M.BUSY], m[M.ACT], m[M.B5], m[M.B1], m[M.BS], m[M.BN], m[M.BNC], m[M.BNA],
    m[M.A5], m[M.A1], m[M.AS], m[M.AN], m[M.ANC], m[M.ANA], m[M.BNC] + m[M.BNA] + m[M.ANC] + m[M.ANA], bmR1_(m[M.ITALK] / 3600), m[M.IVIS], m[M.IREV]];
}
var OUT_HEAD = ['Outbound Calls', 'Outbound Connected', 'Outbound Not Connected', 'Outbound Connect %', 'Outbound Talk Time (hrs)', 'Avg Talk per Connected Call (min)',
  'Visited (within 7 days)', 'Visit % of Connected', 'Visit Revenue (Rs)', 'Revenue per Visit (Rs)'];
function bmOutRow_(m) {
  return [m[M.OUT], m[M.CONN], m[M.OUT] - m[M.CONN], bmPct_(m[M.CONN], m[M.OUT]), bmR1_(m[M.OTALK] / 3600), m[M.CONN] ? bmR1_(m[M.OTALK] / 60 / m[M.CONN]) : 0,
    m[M.OVIS], bmPct_(m[M.OVIS], m[M.CONN]), m[M.OREV], m[M.OVIS] ? Math.round(m[M.OREV] / m[M.OVIS]) : 0];
}
var AG_HEAD = ['Inbound Calls', 'Inbound Answered', 'Inbound Missed', 'Inbound Answer %', 'Outbound Calls', 'Outbound Connected', 'Outbound Connect %',
  'Total Connected (In + Out)', 'Total Talk Time (hrs)', 'Avg Talk per Connected Call (min)', 'Visited (within 7 days)', 'Visit % of Connected', 'Visit Revenue (Rs)', 'Revenue per Visit (Rs)'];
function bmAgRow_(m) {
  var conn = m[M.ANS] + m[M.CONN], talk = m[M.ITALK] + m[M.OTALK], vis = m[M.IVIS] + m[M.OVIS], rev = m[M.IREV] + m[M.OREV];
  return [m[M.IN], m[M.ANS], m[M.MISS], bmPct_(m[M.ANS], m[M.IN]), m[M.OUT], m[M.CONN], bmPct_(m[M.CONN], m[M.OUT]),
    conn, bmR1_(talk / 3600), conn ? bmR1_(talk / 60 / conn) : 0, vis, bmPct_(vis, conn), rev, vis ? Math.round(rev / vis) : 0];
}

function bmHours_(sh, row, title, agg, p, sel, info, H, fn) {
  var gh = bmGroup_(agg, p.f, p.t, sel, info, function (r) { return String(r[1]); });
  var tot = bmZero_(), rows = [];
  for (var h = 0; h < 24; h++) { var m = gh[String(h)] || bmZero_(); for (var i = 0; i < M.N; i++) tot[i] += m[i]; rows.push([h].concat(fn(m))); }
  rows.push(['TOTAL'].concat(fn(tot)));
  return bmTable_(sh, row, title, ['Hour'].concat(H), rows, true);
}

// writes: section title, header, rows; returns the next free row (+1 blank)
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
    head.forEach(function (h, j) {
      if (/Revenue/.test(h)) sh.getRange(row + 2, j + 1, rows.length, 1).setNumberFormat('[>=10000000]##\\,##\\,##\\,##0;[>=100000]##\\,##\\,##0;##,##0');
    });
    if (hasTotal) sh.getRange(row + 1 + rows.length, 1, 1, w).setFontWeight('bold').setBackground(C.total);
  }
  return row + 2 + rows.length + 1;
}

function bmNcList_(sh, row, o, p, sel, info) {
  var md = SpreadsheetApp.getActive().getSheetByName(T.MD), n = md.getLastRow() - 1, rows = [];
  if (n > 0) md.getRange(2, 1, n, MD_H.length).getValues().forEach(function (r) {
    var d = bmYmd_(r[1]); if (!d || d < p.f || d > p.t) return;
    var id = String(r[4]), a = info[id] || { name: id, inc: true }; if (!a.inc) return;
    if (sel && !sel[a.name]) return;
    var slab = String(r[8]), connected = /^(5M|1H|SD|ND)$/.test(slab);
    if (o.show === SHOW_NC[0] && connected) return;
    rows.push([a.name, bmFmtT_(r[2]), String(r[5]), String(r[6]), REASON[r[7]] || r[7], connected ? 'Connected' : SLAB[slab] || slab, Number(r[9]) || 0,
      bmFmtT_(r[10]), bmFmtT_(r[11]), bmFmtT_(r[12]), bmFmtT_(r[13]), connected ? SLAB[slab] : '']);
  });
  rows.sort(function (a, b) { return a[1] < b[1] ? 1 : -1; });
  var head = ['Agent', 'Missed At', 'Customer Phone', 'Customer Name', 'Missed Reason', 'Status', 'Callback Attempts', 'First Callback Attempt At',
    'Customer Called Again - Answered At', 'Our Callback - Answered At', 'Connected At', 'Connect Slab'];
  sh.getRange(row, 1).setValue(rows.length + ' calls').setFontWeight('bold');
  sh.getRange(row, 3, rows.length + 3, 1).setNumberFormat('@');
  return bmTable_(sh, row + 1, o.show === SHOW_NC[0] ? 'Missed calls NOT connected (Not Called / Not Answered)' : 'All missed calls', head, rows.slice(0, 20000), false);
}

function bmVisitList_(sh, row, o, p, sel, info) {
  var vd = SpreadsheetApp.getActive().getSheetByName(T.VD), n = vd.getLastRow() - 1, rows = [], rev = 0;
  if (n > 0) vd.getRange(2, 1, n, VD_H.length).getValues().forEach(function (r) {
    var d = bmYmd_(r[0]); if (!d || d < p.f || d > p.t) return;
    var id = String(r[2]), a = info[id] || { name: id, inc: true }; if (!a.inc) return;
    if (sel && !sel[a.name]) return;
    if (o.dir === DIRS[1] && r[3] !== 'out') return;
    if (o.dir === DIRS[2] && r[3] !== 'in') return;
    var vdt = bmYmd_(r[6]);
    rows.push([bmFmtD_(d), bmFmtT_(r[1]).slice(12), a.name, r[3] === 'out' ? 'Outbound' : 'Inbound', String(r[4]), String(r[5]), bmFmtD_(vdt), bmDays_(d, vdt) - 1, String(r[7]), Number(r[8]) || 0]);
    rev += Number(r[8]) || 0;
  });
  rows.sort(function (a, b) { return a[0] === b[0] ? (a[1] < b[1] ? 1 : -1) : (bmParse_(a[0]) < bmParse_(b[0]) ? 1 : -1); });
  sh.getRange(row, 1).setValue(rows.length + ' visits   |   Revenue Rs ' + Math.round(rev).toLocaleString('en-IN')).setFontWeight('bold');
  sh.getRange(row, 5, rows.length + 3, 1).setNumberFormat('@');
  return bmTable_(sh, row + 1, 'Visited customers', ['Call Date', 'Call Time', 'Agent', 'Call Type', 'Customer Phone', 'Customer Name', 'Visit Date', 'Days to Visit', 'Visit Unit', 'Bill Amount (Rs)'],
    rows.slice(0, 20000), false);
}

function bmCharts_(sh, row, agg, p, sel, info) {
  var gd = bmGroup_(agg, p.f, p.t, sel, info, function (r) { return r[0]; });
  var head = ['Date', 'Inbound Calls', 'Inbound Answered', 'Busy Line Missed', 'Actual Missed', 'Outbound Calls', 'Outbound Connected', 'Visited', 'Visit Revenue (Rs)'];
  var rows = [], d = p.f;
  while (d <= p.t) { var m = gd[d] || bmZero_(); rows.push([bmFmtD_(d), m[M.IN], m[M.ANS], m[M.BUSY], m[M.ACT], m[M.OUT], m[M.CONN], m[M.IVIS] + m[M.OVIS], m[M.IREV] + m[M.OREV]]); d = bmAdd_(d, 1); }
  var top = row, next = bmTable_(sh, row, 'Day-wise numbers', head, rows, false);
  if (rows.length) {
    var hr = top + 1, n = rows.length + 1;
    sh.insertChart(sh.newChart().asLineChart().addRange(sh.getRange(hr, 1, n, 1)).addRange(sh.getRange(hr, 6, n, 3))
      .setPosition(top, 11, 0, 0).setOption('title', 'Outbound calls, connected & visited').setOption('width', 720).setOption('height', 320)
      .setOption('legend', { position: 'bottom' }).build());
    sh.insertChart(sh.newChart().asColumnChart().addRange(sh.getRange(hr, 1, n, 1)).addRange(sh.getRange(hr, 3, n, 3)).setStacked()
      .setPosition(top + 18, 11, 0, 0).setOption('title', 'Inbound: answered, busy missed, actual missed').setOption('width', 720).setOption('height', 320)
      .setOption('legend', { position: 'bottom' }).build());
  }
  return Math.max(next, top + 36);
}

// =================================================================== helpers
function bmToday_() { return Utilities.formatDate(new Date(), BM.TZ, 'yyyy-MM-dd'); }
function bmYesterday_() { return bmAdd_(bmToday_(), -1); }
function bmAdd_(ymd, n) { var p = ymd.split('-'); var d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]) + n * 86400000); return Utilities.formatDate(d, 'UTC', 'yyyy-MM-dd'); }
function bmDays_(f, t) { var a = f.split('-'), b = t.split('-'); return Math.round((Date.UTC(+b[0], +b[1] - 1, +b[2]) - Date.UTC(+a[0], +a[1] - 1, +a[2])) / 86400000) + 1; }
function bmYmd_(v) {
  if (v instanceof Date) return Utilities.formatDate(v, BM.TZ, 'yyyy-MM-dd');
  var s = String(v || '').trim(); var m = s.match(/^(\d{4})-(\d{2})-(\d{2})/); return m ? m[1] + '-' + m[2] + '-' + m[3] : '';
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
