# 標的現況評估標籤（短設計）

## 動機
網站標的列表與標的頁的「看多／謹慎」只反映講者在最後一集的立場（`Appearance.stance`）。
講者看好的標的可能已短線過熱，不適合買入。使用者以雙週報告做投資決策，需要在標的旁看到
「經過量化與聯網驗證後」的結論，而不只是講者原話。

## 目標／非目標
- 目標：每檔標的在講者立場旁，多一個來自最新雙週報告第四章的「現況評估」標籤。
- 非目標：不用價格規則自行判斷過熱（方案 B）；不改報告本身的寫法與章節；不取代講者立場。
- 反目標：標籤與報告第四章內容不一致；評估過期卻看不出是哪一期。

## 方案（使用者 2026-12-21 選 A）
- **A（採用）**：報告寫檔後，另用一次 Structured Outputs 從第四章抽出每檔的分組，存 JSON。
  判斷與報告一致；每份報告多一次 Flash 呼叫；評估每兩週才更新。
- B：每次執行用 RSI／52 週高點／2 週漲幅門檻標「過熱」。只看價格，可能與報告矛盾。
- C：同一次報告呼叫在文末附 JSON。Grounding 不能併用 Structured Outputs，格式無保證。

## 設計
1. **資料**：`schemas.py` 新增 `StockVerdict { ticker, group: Literal["reasonable","overextended","risk"], reason: str }`
   與 `ReportVerdicts { verdicts: list[StockVerdict] }`。三組對應第四章：
   邏輯成立且位階合理／邏輯成立但短線漲多／風險升高或出現反證。`reason` 一句話，台灣繁中。
2. **抽取**：`market_verifier.py` 新增 `extract_verdicts(client, model, report)`（最新報告由 `site_data.latest_report_path` 找）：
   - 只處理**最新一份**報告；`reports/{報告檔名去 .md}_verdicts.json` 已存在就跳過。
   - 輸入只給 `extract_watchlist()` 取出的第四章全文；找不到第四章就不抽、記 warning。
   - prompt 要求只照第四章原文分組、不新增判斷；同一格列多檔（如「NVDA 與 TSM」）要拆成各自一筆。
   - ticker 用既有 `normalize_ticker` 驗證，不合法丟棄並 warning。
   - 原子寫入 JSON。失敗只記 warning，不影響 state、不讓本輪失敗。
3. **呼叫時機**：`main.py` 在階段 4 之後、建網站之前，最新報告沒有 JSON 時呼叫 `extract_verdicts`（`DRY_RUN` 除外，需要
   `GEMINI_API_KEY`）。因為只看「最新報告有沒有 JSON」，同一機制同時處理新報告、上次抽取失敗的重試、
   以及既有報告的補抽，不需要另外記 state。
4. **網站**：
   - `site_data.py` 讀最新一份有 JSON 的報告的評估，`SiteData` 多一個 `verdicts: dict[ticker, StockVerdict]`
     與其報告 id／日期。舊報告的 JSON 不用。
   - 標的列表每列：講者立場標籤旁加「位階合理／短線漲多／風險升高」標籤（各自顏色）；不在該期報告的標的不加。
     篩選工具多一組「現況評估」勾選（含「未評估」）。
   - 標的頁頂端：「現況評估（{報告日期} 報告）：短線漲多——{reason}」，連到該期報告；無評估顯示「{報告日期} 報告未評估此標的」。
   - `reason` 與 ticker 一律 `html.escape`，同既有不可信文字規則。
5. **文件**：更新 `2026-12-20-report-site-design.md` 第 16 行的原則（改為「不用正則從內文拆，改由結構化抽取」）、
   CLAUDE.md 第 6 節階段 4／5 與第 4 節目錄樹（新 JSON 檔）。

## 測試
- `extract_verdicts`：無第四章不呼叫 LLM；不合法與重複 ticker 丟棄。（LLM 用 mock）
- `main.py`：JSON 已存在不抽；抽取拋例外時本輪仍回傳 0。
- `site_data`：取最新有 JSON 的報告；JSON 損毀時略過並 warning。
- `site_builder`：列表出現評估標籤與 `data-verdict`；標的頁顯示日期與理由；惡意 `reason` 被跳脫。

## 留給實作者決定
標籤顏色、篩選 UI 的排版細節、prompt 措辭。
