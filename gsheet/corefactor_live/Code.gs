/* ===================================================================
   CORE FACTOR LIVE CALLS  (7 Dec 2026)
   Today  = every Corefactor call of today, refreshed every 5 minutes (8 AM - 11 PM).
   Dump   = yesterday's calls, written once each morning.
   Data: Call Desk database function public.cf_sheet_day (sql/65), protected by the sheet token.

   OWNER SETUP (once):
     1. Run sql/65_cf_sheet_day.sql in pgAdmin - copy the token it shows.
     2. Extensions > Apps Script > delete the old code > paste this file > Save > reload the sheet.
     3. Menu Live calls > 1. Set token (paste) > Allow.
     4. Menu Live calls > 2. Turn ON every 5 minutes.
   =================================================================== */
var LC = {
  TZ: 'Asia/Kolkata',
  SB_URL: 'https://ykmgbuooksizjqsyfhut.supabase.co',
  SB_ANON: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InlrbWdidW9va3Npempxc3lmaHV0Iiwicm9sZSI6ImFub24i' +
           'LCJpYXQiOjE3OTM3Nzk0MzcsImV4cCI6MjEwOTM1NTQzN30.-mfbJPEfIUIjgTboxviFqqMCHX7ex2Lh95ql-bTcDuQ',   // public anon key
  HEAD: ['Call time', 'Direction', 'Customer phone', 'Customer (Call Desk list)', 'Agent number', 'Call Desk agent', 'Unit',
         'Call status', 'Answered', 'Duration (s)', 'Talk time (s)', 'Recording', 'Corefactor ID'],
  FIRST_HOUR: 8, LAST_HOUR: 23
};

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Live calls')
    .addItem('1. Set token', 'lcSetToken')
    .addItem('2. Turn ON every 5 minutes', 'lcOn')
    .addItem('Refresh now', 'lcRefreshNow')
    .addItem('Turn OFF', 'lcOff')
    .addToUi();
}

function lcSetToken() {
  var ui = SpreadsheetApp.getUi(), p = PropertiesService.getScriptProperties();
  var r = ui.prompt('Live calls token', 'Paste the token shown by sql/65_cf_sheet_day.sql' + (p.getProperty('LC_TOKEN') ? '\n(already set - leave empty to keep it)' : ''), ui.ButtonSet.OK_CANCEL);
  if (r.getSelectedButton() !== ui.Button.OK) return;
  var v = r.getResponseText().trim(); if (v) p.setProperty('LC_TOKEN', v);
  try { lcRefresh_(true); ui.alert('Token works - Today and Dump are filled.'); } catch (e) { ui.alert('Did NOT work:\n' + e.message); }
}
function lcOn() {
  lcOffQuiet_();
  ScriptApp.newTrigger('lcTick').timeBased().everyMinutes(5).create();
  lcRefresh_(true);
  SpreadsheetApp.getUi().alert('Live calls: ON - refreshes every 5 minutes (8 AM - 11 PM).');
}
function lcOff() { lcOffQuiet_(); SpreadsheetApp.getUi().alert('Live calls: OFF'); }
function lcOffQuiet_() { ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === 'lcTick') ScriptApp.deleteTrigger(t); }); }
function lcRefreshNow() { lcRefresh_(true); SpreadsheetApp.getActive().toast('Live calls refreshed', 'Live calls', 4); }

function lcTick() {
  var h = Number(Utilities.formatDate(new Date(), LC.TZ, 'H'));
  var p = PropertiesService.getScriptProperties(), today = Utilities.formatDate(new Date(), LC.TZ, 'yyyy-MM-dd');
  if (((h >= 2 && h < LC.FIRST_HOUR) || h > LC.LAST_HOUR) && p.getProperty('LC_DUMP_FOR') === today) return;   // 14 Dec 2026: also 12-2 AM (night shift sheet)
  lcRefresh_(false);
}

function lcRefresh_(force) {
  var ss = SpreadsheetApp.getActive(), p = PropertiesService.getScriptProperties();
  var today = Utilities.formatDate(new Date(), LC.TZ, 'yyyy-MM-dd');
  var y = Utilities.formatDate(new Date(Date.now() - 864e5), LC.TZ, 'yyyy-MM-dd');
  // Dump = yesterday, once a day (or when forced)
  if (force || p.getProperty('LC_DUMP_FOR') !== today) {
    var dy = lcFetch_(y);
    lcWrite_(ss.getSheetByName('Dump') || ss.insertSheet('Dump'), dy.rows, null);
    p.setProperty('LC_DUMP_FOR', today);
  }
  var td = lcFetch_(today), ans = td.rows.filter(function (r) { return r[8] === 'Yes'; }).length;
  lcWrite_(ss.getSheetByName('Today') || ss.insertSheet('Today', 0), td.rows,
    'Live Corefactor calls for ' + today + ' - ' + td.rows.length + ' calls, ' + ans + ' answered - updated ' + td.at +
    ' (refreshes every 5 minutes; yesterday is in Dump)');
}

function lcFetch_(day) {
  var tok = PropertiesService.getScriptProperties().getProperty('LC_TOKEN');
  if (!tok) throw new Error('Token not set. Menu Live calls > 1. Set token.');
  var r = UrlFetchApp.fetch(LC.SB_URL + '/rest/v1/rpc/cf_sheet_day', {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    headers: { apikey: LC.SB_ANON, Authorization: 'Bearer ' + LC.SB_ANON },
    payload: JSON.stringify({ p_token: tok, p_day: day })
  });
  if (r.getResponseCode() !== 200) throw new Error('Database ' + r.getResponseCode() + ': ' + r.getContentText().slice(0, 300));
  return JSON.parse(r.getContentText());
}

// title (Today only) in row 1, headers, rows; text columns kept as text (phones, numbers starting with +)
function lcWrite_(sh, rows, title) {
  var top = title ? 2 : 1, w = LC.HEAD.length;
  var last = sh.getLastRow();
  if (last >= top) sh.getRange(top, 1, last - top + 1, Math.max(w, sh.getLastColumn())).clearContent();
  if (title) sh.getRange(1, 1).setValue(title).setFontWeight('bold');
  sh.getRange(top, 1, 1, w).setValues([LC.HEAD]).setFontWeight('bold');
  sh.setFrozenRows(top);
  if (!rows.length) return;
  if (sh.getMaxRows() < top + rows.length) sh.insertRowsAfter(sh.getMaxRows(), top + rows.length - sh.getMaxRows());
  sh.getRange(top + 1, 1, rows.length, 8).setNumberFormat('@');
  sh.getRange(top + 1, 1, rows.length, w).setValues(rows);
}
