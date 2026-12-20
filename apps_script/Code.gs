// 讀出 Drive 內由 main.py 產生的網頁並顯示。
// 放報告的帳號：保持空字串。其他帳號：填入分享過來的 site 資料夾 ID（見 README）。
const SITE_FOLDER_ID = '';

// 逐層找資料夾，避免讀到別人分享的同名檔
function findSiteFolder() {
  if (SITE_FOLDER_ID) return DriveApp.getFolderById(SITE_FOLDER_ID);
  let dir = DriveApp.getRootFolder();
  for (const name of ['GooayeAnalyst', 'data', 'site']) {
    const it = dir.getFoldersByName(name);
    dir = null;
    while (it.hasNext() && !dir) {
      const d = it.next();
      if (!d.isTrashed()) dir = d; // 查詢結果可能含垃圾桶內的同名項目
    }
    if (!dir) return null;
  }
  return dir;
}

function doGet() {
  const dir = findSiteFolder();
  if (!dir) return HtmlService.createHtmlOutput('找不到資料夾 GooayeAnalyst/data/site');
  let newest = null;
  for (const it = dir.getFilesByName('index.html'); it.hasNext();) {
    const f = it.next();
    if (f.isTrashed()) continue;
    if (!newest || f.getLastUpdated() > newest.getLastUpdated()) newest = f;
  }
  if (!newest) return HtmlService.createHtmlOutput('尚未產生網頁，請先執行一次 Colab。');
  return HtmlService.createHtmlOutput(newest.getBlob().getDataAsString('UTF-8'))
    .setTitle('股癌報告')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}
