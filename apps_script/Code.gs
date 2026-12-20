// 讀出 Drive 內由 main.py 產生的網頁並顯示。逐層找資料夾，避免讀到別人分享的同名檔。
function doGet() {
  let dir = DriveApp.getRootFolder();
  for (const name of ['GooayeAnalyst', 'data', 'site']) {
    const it = dir.getFoldersByName(name);
    if (!it.hasNext()) return HtmlService.createHtmlOutput('找不到資料夾：' + name);
    dir = it.next();
  }
  let newest = null;
  for (const it = dir.getFilesByName('index.html'); it.hasNext();) {
    const f = it.next();
    if (!newest || f.getLastUpdated() > newest.getLastUpdated()) newest = f;
  }
  if (!newest) return HtmlService.createHtmlOutput('尚未產生網頁，請先執行一次 Colab。');
  return HtmlService.createHtmlOutput(newest.getBlob().getDataAsString('UTF-8'))
    .setTitle('股癌報告')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}
