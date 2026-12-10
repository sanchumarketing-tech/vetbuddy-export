/* ===================================================================
   VETBUDDY MASTER DATA 2 - 2026 (Google Sheet copy)
   + target 'calllog' (Backend Call Log, last 3 months) and target 'appt' (Appointment Status, 10 Dec 2026)
   7 Dec 2026. Filled by the GitHub routine (vetbuddy_sales_export.py, push_gsheet) right after
   it updates "Vetbuddy Master Data 2.xlsx" in SharePoint: morning run and 11:47 PM run.
   Only 2026 rows (the whole master is more than a Google Sheet can hold).
   Do not edit the "Data" tab: every update rewrites it.

   Setup (once): menu Master copy > Set token  (same value as the GitHub secret GSHEET_MASTER_TOKEN),
   then Deploy > New deployment > Web app (Execute as: me, Who has access: Anyone) and put the
   /exec URL in the GitHub secret GSHEET_MASTER_URL.
   =================================================================== */

var MC = { DATA: 'Data', INFO: 'Info', TZ: 'Asia/Kolkata' };

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Master copy')
    .addItem('Set token', 'mcSetToken')
    .addToUi();
}

function mcSetToken() {
  var ui = SpreadsheetApp.getUi();
  var r = ui.prompt('Master copy token', 'Paste the token (GitHub secret GSHEET_MASTER_TOKEN)', ui.ButtonSet.OK_CANCEL);
  if (r.getSelectedButton() !== ui.Button.OK || !r.getResponseText().trim()) return;
  var p = PropertiesService.getScriptProperties();
  p.setProperty('TOKEN', r.getResponseText().trim());
  p.setProperty('SHEET_ID', SpreadsheetApp.getActive().getId());
  ui.alert('Saved.');
}

function mcOut_(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}

function doGet() { return mcOut_({ ok: true, ping: 'master copy' }); }

function doPost(e) {
  var lock = LockService.getScriptLock();
  try {
    var b = JSON.parse(e.postData.contents);
    var p = PropertiesService.getScriptProperties();
    if (!b.token || b.token !== p.getProperty('TOKEN')) return mcOut_({ ok: false, error: 'bad token' });
    lock.waitLock(60000);
    // 8 Dec 2026: target 'calllog' = the Backend Call Log copy (last 3 months), another Google Sheet
    // 10 Dec 2026: target 'appt' = Appointment Status copy (tabs Sheet1 and Next day), made on first use
    if (b.target === 'appt') {
      if (b.action === 'appt_ping') return mcOut_({ ok: true, appt: true, sheet: p.getProperty('APPT_SHEET_ID') || '' });
      var aid = p.getProperty('APPT_SHEET_ID'), ass;
      if (aid) ass = SpreadsheetApp.openById(aid);
      else {
        ass = SpreadsheetApp.create('Appointment Status (Live)');
        p.setProperty('APPT_SHEET_ID', ass.getId());
      }
      var tab = b.tab || 'Sheet1';
      var ash = ass.getSheetByName(tab) || ass.insertSheet(tab);
      var out = mcCalllog_(ass, ash, b);
      if (b.action === 'begin') {
        var j = JSON.parse(out.getContent()); j.url = ass.getUrl(); return mcOut_(j);
      }
      return out;
    }
    var calllog = b.target === 'calllog';
    var ss = SpreadsheetApp.openById(p.getProperty(calllog ? 'CALLLOG_SHEET_ID' : 'SHEET_ID'));
    var sh = ss.getSheetByName(MC.DATA) || ss.insertSheet(MC.DATA, 0);
    if (calllog) return mcCalllog_(ss, sh, b);

    if (b.action === 'begin') {
      var need = b.rows + 1;
      if (sh.getMaxRows() < need) sh.insertRowsAfter(sh.getMaxRows(), need - sh.getMaxRows());
      if (sh.getMaxColumns() < b.cols) sh.insertColumnsAfter(sh.getMaxColumns(), b.cols - sh.getMaxColumns());
      sh.getRange(1, 1, 1, b.cols).setValues([b.header]).setFontWeight('bold');
      sh.setFrozenRows(1);
      mcInfo_(ss, 'Updating...', b.rows);
      return mcOut_({ ok: true });
    }

    if (b.action === 'rows') {
      var data = b.data.map(function (r) {
        return r.map(function (v) {
          if (typeof v === 'string' && v.indexOf('@D') === 0) {
            var m = v.substring(2).match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})$/);
            return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]);
          }
          return v === null ? '' : v;
        });
      });
      sh.getRange(b.start + 2, 1, data.length, data[0].length).setValues(data);
      return mcOut_({ ok: true, n: data.length });
    }

    if (b.action === 'end') {
      var last = b.rows + 1;
      if (sh.getMaxRows() > last) sh.deleteRows(last + 1, sh.getMaxRows() - last);
      if (sh.getMaxColumns() > b.cols) sh.deleteColumns(b.cols + 1, sh.getMaxColumns() - b.cols);
      if (b.rows > 0) {
        sh.getRange(2, 2, b.rows, 1).setNumberFormat('dd-mm-yyyy hh:mm');
        sh.getRange(2, b.cols - 1, b.rows, 1).setNumberFormat('dd-mm-yyyy');
      }
      mcInfo_(ss, 'Updated', b.rows);
      return mcOut_({ ok: true });
    }
    return mcOut_({ ok: false, error: 'unknown action' });
  } catch (err) {
    return mcOut_({ ok: false, error: String(err) });
  } finally {
    try { lock.releaseLock(); } catch (x) {}
  }
}

/* ---------------- Backend Call Log copy (8 Dec 2026) ----------------
   Values arrive as Excel stores them (dates as serial numbers, text that looks like a number starts with ').
   begin / rows / end  : full rebuild (rows written in place, extra rows removed)
   replace_day         : the day's rows at the bottom are removed, then the new rows are added below
   roll                : rows older than the cutoff (date column) are removed from the top
   formats             : number formats per column (Excel's own) */
function mcVal_(r) { return r.map(function (v) { return v === null ? '' : v; }); }

function mcCalllog_(ss, sh, b) {
  if (b.action === 'begin') {
    var need = b.rows + 1;
    if (sh.getMaxRows() < need) sh.insertRowsAfter(sh.getMaxRows(), need - sh.getMaxRows());
    if (sh.getMaxColumns() < b.cols) sh.insertColumnsAfter(sh.getMaxColumns(), b.cols - sh.getMaxColumns());
    sh.getRange(1, 1, 1, b.cols).setValues([b.header]).setFontWeight('bold');
    sh.setFrozenRows(1);
    mcInfo2_(ss, 'Updating...', b.rows, b.note);
    return mcOut_({ ok: true });
  }
  if (b.action === 'rows') {
    var data = b.data.map(mcVal_);
    sh.getRange(b.start + 2, 1, data.length, data[0].length).setValues(data);
    return mcOut_({ ok: true, n: data.length });
  }
  if (b.action === 'end') {
    var last = b.rows + 1;
    if (sh.getMaxRows() > last) sh.deleteRows(last + 1, sh.getMaxRows() - last);
    if (sh.getMaxColumns() > b.cols) sh.deleteColumns(b.cols + 1, sh.getMaxColumns() - b.cols);
    mcInfo2_(ss, 'Updated', b.rows, b.note);
    return mcOut_({ ok: true });
  }
  if (b.action === 'formats') {
    var n = sh.getLastRow() - 1;
    if (n > 0) b.formats.forEach(function (f, i) {
      if (f && f !== 'General') sh.getRange(2, i + 1, n, 1).setNumberFormat(f);
    });
    return mcOut_({ ok: true });
  }
  if (b.action === 'replace_day') {
    var lr = sh.getLastRow(), cut = lr + 1;
    if (lr > 1) {
      var look = Math.min(lr - 1, 20000);
      var d = sh.getRange(lr - look + 1, b.dateCol, look, 1).getValues();
      for (var i = d.length - 1; i >= 0; i--) {
        if (mcSerial_(d[i][0]) === b.day) cut = lr - look + 1 + i; else break;
      }
      if (cut <= lr) sh.deleteRows(cut, lr - cut + 1);
    }
    var rows = b.data.map(mcVal_);
    if (rows.length) {
      var at = sh.getLastRow() + 1;
      if (sh.getMaxRows() < at + rows.length - 1) sh.insertRowsAfter(sh.getMaxRows(), at + rows.length - 1 - sh.getMaxRows());
      sh.getRange(at, 1, rows.length, rows[0].length).setValues(rows);
    }
    mcInfo2_(ss, 'Updated', sh.getLastRow() - 1, b.note);
    return mcOut_({ ok: true, removed: lr + 1 - cut, added: rows.length });
  }
  if (b.action === 'roll') {
    var lr2 = sh.getLastRow();
    if (lr2 < 2) return mcOut_({ ok: true, removed: 0 });
    var col = sh.getRange(2, b.dateCol, lr2 - 1, 1).getValues(), k = 0;
    while (k < col.length && mcSerial_(col[k][0]) !== null && mcSerial_(col[k][0]) < b.cutoff) k++;
    if (k > 0) sh.deleteRows(2, k);
    mcInfo2_(ss, 'Updated', sh.getLastRow() - 1, b.note);
    return mcOut_({ ok: true, removed: k });
  }
  return mcOut_({ ok: false, error: 'unknown action' });
}

// day number (Excel / Sheets serial, whole days) of a cell value
function mcSerial_(v) {
  if (typeof v === 'number') return Math.floor(v);
  if (v instanceof Date) {
    var s = Utilities.formatDate(v, MC.TZ, 'yyyy-MM-dd').split('-');
    return Math.round((Date.UTC(+s[0], +s[1] - 1, +s[2]) - Date.UTC(1899, 11, 30)) / 86400000);
  }
  return null;
}

function mcInfo2_(ss, status, rows, note) {
  var sh = ss.getSheetByName(MC.INFO) || ss.insertSheet(MC.INFO);
  sh.getRange(1, 1, 4, 2).setValues([
    ['Status', status],
    ['Rows', rows],
    ['Last change', Utilities.formatDate(new Date(), MC.TZ, 'dd-MM-yyyy HH:mm')],
    ['Source', note || 'Sanchu Reports / Backend Call Log Report (old file + monthly files), last 3 months']]);
}

function mcInfo_(ss, status, rows) {
  var sh = ss.getSheetByName(MC.INFO) || ss.insertSheet(MC.INFO);
  sh.getRange(1, 1, 4, 2).setValues([
    ['Status', status],
    ['Rows (2026)', rows],
    ['Last change', Utilities.formatDate(new Date(), MC.TZ, 'dd-MM-yyyy HH:mm')],
    ['Source', 'Sanchu Reports / Vetbuddy Master Data 2.xlsx (updated by the daily routine)']]);
}
