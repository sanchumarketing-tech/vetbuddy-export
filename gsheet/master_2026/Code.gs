/* ===================================================================
   VETBUDDY MASTER DATA 2 - 2026 (Google Sheet copy)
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
    var ss = SpreadsheetApp.openById(p.getProperty('SHEET_ID'));
    var sh = ss.getSheetByName(MC.DATA) || ss.insertSheet(MC.DATA, 0);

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

function mcInfo_(ss, status, rows) {
  var sh = ss.getSheetByName(MC.INFO) || ss.insertSheet(MC.INFO);
  sh.getRange(1, 1, 4, 2).setValues([
    ['Status', status],
    ['Rows (2026)', rows],
    ['Last change', Utilities.formatDate(new Date(), MC.TZ, 'dd-MM-yyyy HH:mm')],
    ['Source', 'Sanchu Reports / Vetbuddy Master Data 2.xlsx (updated by the daily routine)']]);
}
