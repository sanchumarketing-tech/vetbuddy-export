/* ===================================================================
   BACKEND CALL LOG LIVE  (9 Dec 2026)
   A Google Sheet copy of "Backend Call Log Report 2.xlsx" that is kept up to date during the day.
     Call Log = every Corefactor call from 6 Dec 2026 (the first day of file 2), in the master's columns,
                with today's calls refreshed every 5 minutes. Yesterday is re-read once after midnight
                (late pushes), the same data the morning job writes into the Excel file.
                Days older than KEEP_DAYS are removed from the top once a day.
     Info     = when it was last updated.
   Data: Corefactor webhook pushes in the Call Desk database, function public.cf_master_day (sql/66),
         protected by the same token as the "Corefactor live calls" sheet (sql/65).

   OWNER SETUP (once, about 3 minutes):
     1. Run sql/66_cf_master_day.sql in pgAdmin - copy the token it shows.
     2. In this Google Sheet: Extensions > Apps Script > paste this file > Save > reload the sheet.
     3. Menu Call log > 1. Set token (paste) > Allow.
     4. Menu Call log > 2. Load all days from 6 Dec  (about 1 minute).
     5. Menu Call log > 3. Turn ON every 5 minutes.
   =================================================================== */
var CL = {
  TZ: 'Asia/Kolkata',
  SB_URL: 'https://ykmgbuooksizjqsyfhut.supabase.co',
  SB_ANON: 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InlrbWdidW9va3Npempxc3lmaHV0Iiwicm9sZSI6ImFub24i' +
           'LCJpYXQiOjE3OTM3Nzk0MzcsImV4cCI6MjEwOTM1NTQzN30.-mfbJPEfIUIjgTboxviFqqMCHX7ex2Lh95ql-bTcDuQ',   // public anon key
  HEAD: ['Call Date', 'Call Type', 'Customer Name', 'Customer Number', 'Agent Name', 'Agent Number', 'DID Number',
         'Total Time', 'Talk Time', 'Start Time', 'End Time', 'Call Status', 'Notes', 'DTMF', 'Recording', 'ID',
         'Credits Utilized', 'Date'],
  FIRST_DAY: '2026-12-06',      // first day of "Backend Call Log Report 2.xlsx"
  KEEP_DAYS: 92,                // about 3 months (Google Sheets holds up to 10 million cells)
  SHEET: 'Call Log'
};
var CL_DATE_COL = CL.HEAD.length;   // the last column, 'Date' (yyyy-mm-dd), used to find a day's rows

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Call log')
    .addItem('1. Set token', 'clSetToken')
    .addItem('2. Load all days from 6 Dec', 'clLoadAll')
    .addItem('3. Turn ON every 5 minutes', 'clOn')
    .addSeparator()
    .addItem('Refresh now', 'clRefreshNow')
    .addItem('Turn OFF', 'clOff')
    .addToUi();
}

function clSetToken() {
  var ui = SpreadsheetApp.getUi(), p = PropertiesService.getScriptProperties();
  var r = ui.prompt('Call log token', 'Paste the token shown by sql/66_cf_master_day.sql' +
    (p.getProperty('CL_TOKEN') ? '\n(already set - leave empty to keep it)' : ''), ui.ButtonSet.OK_CANCEL);
  if (r.getSelectedButton() !== ui.Button.OK) return;
  var v = r.getResponseText().trim(); if (v) p.setProperty('CL_TOKEN', v);
  try { var t = clFetch_(clDay_(0)); ui.alert('Token works - ' + t.rows.length + ' calls today so far.\nNext: menu Call log > 2. Load all days from 6 Dec.'); }
  catch (e) { ui.alert('Did NOT work:\n' + e.message); }
}

// whole rebuild: every day from FIRST_DAY (or the KEEP_DAYS cutoff) to today
function clLoadAll() {
  var sh = clSheet_(), days = [], d = clMaxDay_(CL.FIRST_DAY, clDay_(-CL.KEEP_DAYS + 1)), today = clDay_(0);
  while (d <= today) { days.push(d); d = clAddDays_(d, 1); }
  if (sh.getLastRow() > 1) sh.deleteRows(2, sh.getLastRow() - 1);
  var n = 0;
  days.forEach(function (day) { n += clAppend_(sh, clFetch_(day).rows, day); });
  PropertiesService.getScriptProperties().setProperty('CL_FINAL_FOR', today);
  clInfo_('Loaded ' + days[0] + ' to ' + today + ': ' + n + ' calls');
  SpreadsheetApp.getUi().alert('Loaded ' + n + ' calls (' + days[0] + ' to ' + today + ').\nNext: menu Call log > 3. Turn ON every 5 minutes.');
}

function clOn() {
  clOffQuiet_();
  ScriptApp.newTrigger('clTick').timeBased().everyMinutes(5).create();
  clRefresh_();
  SpreadsheetApp.getUi().alert('Call log: ON - today\'s calls refresh every 5 minutes.');
}
function clOff() { clOffQuiet_(); SpreadsheetApp.getUi().alert('Call log: OFF'); }
function clOffQuiet_() { ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === 'clTick') ScriptApp.deleteTrigger(t); }); }
function clRefreshNow() { clRefresh_(); SpreadsheetApp.getActive().toast('Call log refreshed', 'Call log', 4); }
function clTick() { clRefresh_(); }

// today every time; yesterday once more after midnight (late pushes); old days off the top once a day
function clRefresh_() {
  var lock = LockService.getScriptLock(); if (!lock.tryLock(20000)) return;
  try {
    var sh = clSheet_(), p = PropertiesService.getScriptProperties(), today = clDay_(0), y = clDay_(-1);
    var final_ = p.getProperty('CL_FINAL_FOR') !== today;
    var days = final_ ? [y, today] : [today];
    var data = days.map(function (d) { return clFetch_(d); });   // fetch first: nothing is removed if the database fails
    clCutFrom_(sh, days[0]);
    var n = 0;
    data.forEach(function (t, i) { n += clAppend_(sh, t.rows, days[i]); });
    if (final_) { clRoll_(sh, clDay_(-CL.KEEP_DAYS + 1)); p.setProperty('CL_FINAL_FOR', today); }
    clInfo_('Today ' + today + ': ' + data[data.length - 1].rows.length + ' calls (database ' + data[data.length - 1].at + ')');
  } finally { lock.releaseLock(); }
}

function clFetch_(day) {
  var tok = PropertiesService.getScriptProperties().getProperty('CL_TOKEN');
  if (!tok) throw new Error('Token not set. Menu Call log > 1. Set token.');
  var r = UrlFetchApp.fetch(CL.SB_URL + '/rest/v1/rpc/cf_master_day', {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    headers: { apikey: CL.SB_ANON, Authorization: 'Bearer ' + CL.SB_ANON },
    payload: JSON.stringify({ p_token: tok, p_day: day })
  });
  if (r.getResponseCode() !== 200) throw new Error('Database ' + r.getResponseCode() + ': ' + r.getContentText().slice(0, 300));
  return JSON.parse(r.getContentText());
}

function clSheet_() {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName(CL.SHEET);
  if (!sh) {
    sh = ss.insertSheet(CL.SHEET, 0);
    var s1 = ss.getSheetByName('Sheet1'); if (s1 && s1.getLastRow() === 0) ss.deleteSheet(s1);
  }
  if (sh.getRange(1, 1).getValue() !== CL.HEAD[0]) {
    sh.getRange(1, 1, 1, CL.HEAD.length).setValues([CL.HEAD]).setFontWeight('bold');
    sh.setFrozenRows(1);
  }
  return sh;
}

// rows of the given day are added at the bottom; every cell is text (phones and IDs stay as they are)
function clAppend_(sh, rows, day) {
  if (!rows.length) return 0;
  var w = CL.HEAD.length, top = sh.getLastRow() + 1;
  var out = rows.map(function (r) { return r.concat([day]); });
  if (sh.getMaxRows() < top + out.length - 1) sh.insertRowsAfter(sh.getMaxRows(), top + out.length - 1 - sh.getMaxRows());
  if (sh.getMaxColumns() < w) sh.insertColumnsAfter(sh.getMaxColumns(), w - sh.getMaxColumns());
  var rg = sh.getRange(top, 1, out.length, w);
  rg.setNumberFormat('@');
  rg.setValues(out);
  return out.length;
}

// remove the rows at the bottom whose Date is on or after 'day' (the days about to be written again)
function clCutFrom_(sh, day) {
  var last = sh.getLastRow(); if (last < 2) return;
  var look = Math.min(last - 1, 40000);
  var v = sh.getRange(last - look + 1, CL_DATE_COL, look, 1).getDisplayValues(), cut = last + 1;
  for (var i = v.length - 1; i >= 0; i--) { if (String(v[i][0]) >= day) cut = last - look + 1 + i; else break; }
  if (cut <= last) sh.deleteRows(cut, last - cut + 1);
}

// remove the rows at the top whose Date is before 'cutoff'
function clRoll_(sh, cutoff) {
  var last = sh.getLastRow(); if (last < 2) return;
  var v = sh.getRange(2, CL_DATE_COL, last - 1, 1).getDisplayValues(), n = 0;
  while (n < v.length && String(v[n][0]) < cutoff) n++;
  if (n) sh.deleteRows(2, n);
}

function clInfo_(msg) {
  var ss = SpreadsheetApp.getActive(), sh = ss.getSheetByName('Info') || ss.insertSheet('Info');
  var now = Utilities.formatDate(new Date(), CL.TZ, 'dd-MM-yyyy HH:mm');
  sh.getRange(1, 1, 4, 2).setValues([
    ['Backend Call Log Live', ''],
    ['Last update (IST)', now],
    ['Status', msg],
    ['How', 'Corefactor webhook -> Call Desk database -> this sheet every 5 minutes. Same calls as "Backend Call Log Report 2.xlsx" (written next morning).']
  ]);
  sh.getRange(1, 1).setFontWeight('bold');
}

function clDay_(offset) { return Utilities.formatDate(new Date(Date.now() + offset * 864e5), CL.TZ, 'yyyy-MM-dd'); }
function clAddDays_(day, n) {
  var d = new Date(day + 'T12:00:00+05:30'); d.setDate(d.getDate() + n);
  return Utilities.formatDate(d, CL.TZ, 'yyyy-MM-dd');
}
function clMaxDay_(a, b) { return a > b ? a : b; }
