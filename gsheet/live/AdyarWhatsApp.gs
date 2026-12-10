/* ===================================================================
   ADYAR DAILY PICTURE TO WHATSAPP  (reuses the Sales Report Green API login)
   GitHub (adyar-daily.yml) makes the picture every morning and saves it to
   SharePoint: Sales Reports Sanchu / Adyar Daily / Adyar_Daily_<yesterday>.png
   This script picks it up and posts it with the same WhatsApp login
   (WA_API_URL / WA_INSTANCE_ID / WA_API_TOKEN) the sales picture uses.

   Setup (once), run from the editor:
     adyarChooseChat     - type a group name, or a phone number (91xxxxxxxxxx)
     adyarSendNow        - test: sends yesterday's picture now
     adyarInstallTrigger - checks every 30 min, sends once a day (7:30-12:00)
   =================================================================== */

var ADY = { FOLDER: 'Adyar Daily', FROM_MIN: 7 * 60 + 30, TO_MIN: 12 * 60 };

function adyarYesterday_() {
  return Utilities.formatDate(new Date(Date.now() - 864e5), SPI.TZ, 'yyyy-MM-dd');
}

// find Adyar_Daily_<day>.png in SharePoint; null if GitHub has not made it yet
function adyarPicture_(day) {
  var g = spiGraph_();
  var path = ADY.FOLDER + '/Adyar_Daily_' + day + '.png';
  var url = 'https://graph.microsoft.com/v1.0/drives/' + g.drive + '/root:/' +
            path.split('/').map(encodeURIComponent).join('/');
  var item;
  try { item = spiGet_(url, g.token); }
  catch (e) { if (/SharePoint 404/.test(e.message)) return null; throw e; }
  var bytes = spiDownload_(item);
  return Utilities.newBlob(bytes, 'image/png', 'Adyar_Daily_' + day + '.png');
}

function adyarCaption_(day) {
  var d = new Date(day + 'T12:00:00+05:30');
  return 'Adyar Unit - Daily Report - ' + Utilities.formatDate(d, SPI.TZ, 'd MMM yyyy (EEE)');
}

function adyarSend_(day) {
  var chats = String(waProps_().getProperty('ADYAR_WA_CHAT') || '').split(';').filter(String);
  if (!chats.length) throw new Error('Adyar WhatsApp chat not chosen. Run adyarChooseChat first.');
  var img = adyarPicture_(day);
  if (!img) return false;
  var cap = adyarCaption_(day);
  chats.forEach(function (chat) {
    var j = waCall_('sendFileByUpload', {
      method: 'post',
      payload: { chatId: chat, caption: cap, fileName: img.getName(), file: img }
    });
    if (!j.idMessage) throw new Error('WhatsApp did not accept the Adyar picture: ' + JSON.stringify(j).slice(0, 300));
  });
  waProps_().setProperty('ADYAR_SENT_DATE', day);
  spiLog_('', '', 'Adyar picture posted to WhatsApp (' + (waProps_().getProperty('ADYAR_WA_NAME') || chats.join(', ')) + '): ' + day);
  return true;
}

// ---------------- timer (every 30 min) ----------------
function adyarTick() {
  var now = new Date();
  var hm = Utilities.formatDate(now, SPI.TZ, 'HH:mm').split(':');
  var min = +hm[0] * 60 + +hm[1];
  if (min < ADY.FROM_MIN || min > ADY.TO_MIN) return;
  var day = adyarYesterday_();
  if (waProps_().getProperty('ADYAR_SENT_DATE') === day) return;          // already sent today
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) return;
  try {
    if (waProps_().getProperty('ADYAR_SENT_DATE') === day) return;
    var ok = adyarSend_(day);
    if (!ok) console.log('Adyar picture for ' + day + ' not in SharePoint yet - will try again in 30 min.');
  } finally { lock.releaseLock(); }
}

function adyarInstallTrigger() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'adyarTick') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('adyarTick').timeBased().everyMinutes(30).create();
  var msg = 'Adyar morning send is ON: checks every 30 min, sends once a day between 7:30 and 12:00.';
  try { SpreadsheetApp.getUi().alert(msg); } catch (e) { console.log(msg); }
}

// ---------------- setup / test ----------------
// Run from the editor. Set ADYAR_CHAT_QUERY first only if you are not in the sheet UI.
function adyarChooseChat() {
  var ui = null;
  try { ui = SpreadsheetApp.getUi(); } catch (e) {}
  var q = '';
  if (ui) {
    var r = ui.prompt('Adyar WhatsApp chat', 'Type the WhatsApp group name, or a phone number like 919876543210.\n' +
                      'For more than one, separate with ;', ui.ButtonSet.OK_CANCEL);
    if (r.getSelectedButton() !== ui.Button.OK) return;
    q = r.getResponseText().trim();
  } else {
    q = String(waProps_().getProperty('ADYAR_CHAT_QUERY') || '').trim();
  }
  if (!q) return;
  var groups = null, ids = [], names = [];
  q.split(';').map(function (s) { return s.trim(); }).filter(String).forEach(function (one) {
    if (/@(c|g)\.us$/.test(one)) { ids.push(one); names.push(one); return; }
    var digits = one.replace(/[^\d]/g, '');
    if (digits.length >= 10 && digits.length === one.replace(/[\s+\-]/g, '').length) {
      if (digits.length === 10) digits = '91' + digits;
      ids.push(digits + '@c.us'); names.push('+' + digits); return;
    }
    if (!groups) groups = waCall_('getContacts', { method: 'get' }).filter(function (c) { return c.type === 'group' || /@g\.us$/.test(c.id); });
    var lq = one.toLowerCase();
    var hit = groups.filter(function (g) { return String(g.name || '').toLowerCase().indexOf(lq) >= 0; });
    if (hit.length > 1) hit = hit.filter(function (g) { return String(g.name || '').toLowerCase() === lq; });
    if (hit.length !== 1) throw new Error('Group "' + one + '" not found exactly. Groups: ' + groups.map(function (g) { return g.name; }).join(' | '));
    ids.push(hit[0].id); names.push(hit[0].name);
  });
  waProps_().setProperty('ADYAR_WA_CHAT', ids.join(';'));
  waProps_().setProperty('ADYAR_WA_NAME', names.join(', '));
  var msg = 'Adyar picture will go to: ' + names.join(', ');
  if (ui) ui.alert(msg); else console.log(msg);
}

function adyarSendNow() {
  var day = adyarYesterday_();
  var msg;
  try { msg = adyarSend_(day) ? 'Sent Adyar picture for ' + day + ' to ' + (waProps_().getProperty('ADYAR_WA_NAME') || '')
                              : 'No Adyar picture for ' + day + ' in SharePoint yet (GitHub has not made it).'; }
  catch (e) { msg = 'Adyar send failed: ' + e.message; }
  try { SpreadsheetApp.getUi().alert(msg); } catch (e2) { console.log(msg); }
}
