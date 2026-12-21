# 標的現況評估標籤 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 從最新雙週報告第四章抽出每檔標的的現況分組，存 JSON，網站在講者立場旁顯示並可篩選。

**Architecture:** `market_verifier.extract_verdicts` 用 `GeminiClient.generate_structured` 只讀第四章，輸出 `ReportVerdicts` 寫成 `reports/{報告檔名 stem}_verdicts.json`。`main.py` 每輪檢查最新報告有沒有 JSON，沒有才抽（同時涵蓋新報告、重試、補抽）。`site_data` 讀最新一份有 JSON 的報告，`site_builder` 加標籤、篩選與標的頁說明。

**Tech Stack:** Python 3.13、Pydantic、google-genai、pytest。

**Spec:** `docs/superpowers/specs/2026-12-21-stock-verdict-design.md`

## Global Constraints

- LLM 文字一律台灣繁體中文；ticker 保留原文。
- 單元測試不得呼叫真實 LLM／網路；LLM 用 fake client（`generate_structured(model, prompt, schema, system="")`）。
- 抽取失敗只記 warning／exception log，不得讓本輪回傳 1，不改 state。
- 網站所有 LLM 文字（`reason`）與 ticker 以 `html.escape` 輸出。
- 分組值固定：`reasonable`＝位階合理、`overextended`＝短線漲多、`risk`＝風險升高；未評估篩選值 `none`＝未評估。
- 測試命令：`.venv/bin/pytest -q`。

## Review Focus

1. LLM 把同一檔放進兩組（第四章常在文末再用表格重列）→ 只保留第一次出現，記 warning。（Task 1 測試）
2. 抽出 `BRK-B`，網站標的鍵是 `BRK.B` → 查詢前把 `-` 換成 `.`。（Task 3 測試）
3. 最新報告抽取失敗、較舊報告有 JSON → 網站用較舊那份，並顯示它的日期。（Task 3 測試）
4. 最新報告沒有第四章 → 不呼叫 LLM、不寫檔。（Task 1 測試）
5. LLM 回傳空清單 → 仍寫 JSON（避免每輪重呼叫），網站全部顯示未評估。（Task 1 測試）

---

### Task 1: 結構與抽取

**Files:**
- Modify: `src/schemas.py`（新增兩個 model）
- Modify: `src/site_data.py`（新增 `latest_report_path`、`verdicts_path`）
- Modify: `src/market_verifier.py`（新增 `VERDICT_SYSTEM`、`extract_verdicts`）
- Test: `tests/test_market_verifier.py`

**Interfaces:**
- Produces:
  - `schemas.StockVerdict(BaseModel)`: `ticker: str`、`group: Literal["reasonable", "overextended", "risk"]`、`reason: str`（各欄加 `Field(description=...)`，description 用繁中，同 `USStockMention` 寫法）
  - `schemas.ReportVerdicts(BaseModel)`: `verdicts: list[StockVerdict]`
  - `site_data.verdicts_path(report: Path) -> Path`：`report.with_name(report.stem + "_verdicts.json")`
  - `site_data.latest_report_path(reports_dir: Path) -> Path | None`：依 `REPORT_NAME_RE` 的 (日期, 序號) 取最新一份 `.md`；目錄不存在回 None。`_load_reports` 的排序鍵改共用同一個 helper。
  - `market_verifier.extract_verdicts(client, model: str, report: Path) -> Path | None`：寫檔成功回 JSON 路徑；無第四章回 None。

- [ ] **Step 1: 寫失敗測試**（`FakeClient` 已存在於該檔，新增 `generate_structured` 方法，記錄 prompt 並回傳建構時給的 `ReportVerdicts`）

```python
def test_extract_verdicts_writes_json_dedup_and_drops_bad(tmp_path):
    rpt = tmp_path / "2026-12-10_biweekly_report.md"
    rpt.write_text("# t\n\n## 四、潛在布局與觀察清單\n- **NVDA** 漲多\n\n## 聯網來源\n", encoding="utf-8")
    client = VerdictClient(ReportVerdicts(verdicts=[
        StockVerdict(ticker="nvda", group="overextended", reason="漲多"),
        StockVerdict(ticker="NVDA", group="reasonable", reason="重複"),
        StockVerdict(ticker="2330", group="risk", reason="台股"),
    ]))
    out = mv.extract_verdicts(client, "m", rpt)
    assert out == tmp_path / "2026-12-10_biweekly_report_verdicts.json"
    saved = ReportVerdicts.model_validate_json(out.read_text(encoding="utf-8"))
    assert [(v.ticker, v.group) for v in saved.verdicts] == [("NVDA", "overextended")]
    assert "潛在布局" in client.prompts[0] and "聯網來源" not in client.prompts[0]

def test_extract_verdicts_no_chapter_four_skips_llm(tmp_path):
    rpt = tmp_path / "2026-12-10_biweekly_report.md"
    rpt.write_text("# t\n\n## 一、主軸\n內容\n", encoding="utf-8")
    client = VerdictClient(ReportVerdicts(verdicts=[]))
    assert mv.extract_verdicts(client, "m", rpt) is None
    assert client.prompts == [] and not list(tmp_path.glob("*.json"))

def test_extract_verdicts_empty_list_still_written(tmp_path): ...  # 斷言 JSON 存在且 verdicts == []

def test_latest_report_path_orders_by_day_then_suffix(tmp_path):
    for n in ("2026-12-10_biweekly_report.md", "2026-12-10_biweekly_report_2.md", "2026-11-26_biweekly_report.md", "2026-12-10_biweekly_report_verdicts.json"):
        (tmp_path / n).write_text("x", encoding="utf-8")
    assert latest_report_path(tmp_path).name == "2026-12-10_biweekly_report_2.md"
    assert latest_report_path(tmp_path / "none") is None
```

- [ ] **Step 2: 跑測試確認失敗**：`.venv/bin/pytest -q tests/test_market_verifier.py` → ImportError／AttributeError。
- [ ] **Step 3: 實作。** `extract_verdicts`：`extract_watchlist(text)` 為 None 就 warning 後回 None；否則 `client.generate_structured(model, ch4, ReportVerdicts, VERDICT_SYSTEM)`；每筆 `normalize_ticker`，不合法或重複者丟棄並 warning；`atomic_write_text(verdicts_path(report), saved.model_dump_json(indent=2))`。`VERDICT_SYSTEM` 內容要點：只依提供的第四章原文分組，不新增判斷；三組對應三個小標；同一格列多檔要拆成各自一筆；`reason` 一句台灣繁中，取自原文依據；有美國 ADR 用 ADR 代碼；不在第四章的標的不要列。
- [ ] **Step 4: 跑測試**：`.venv/bin/pytest -q` 全綠。
- [ ] **Step 5: Commit** `feat: extract per-stock verdicts from biweekly report chapter 4`

### Task 2: main.py 接線

**Files:**
- Modify: `main.py`（階段 4 之後、`build_site` 之前）
- Test: `tests/test_main.py`

**Interfaces:**
- Consumes: `latest_report_path`、`verdicts_path`（Task 1，從 `src.site_data` 匯入）、`extract_verdicts`（Task 1）。

- [ ] **Step 1: 寫失敗測試**（沿用該檔 `FakeClient`／monkeypatch 寫法）
  - `test_verdicts_extracted_for_latest_report_missing_json`：DATA_DIR 下先放一份有第四章的報告、無新集數；跑 `app.run(cfg)` 後 `_verdicts.json` 存在。
  - `test_verdicts_skipped_when_json_exists`：JSON 已存在時 monkeypatch `app.extract_verdicts` 為會記錄呼叫的函式，斷言未被呼叫。
  - `test_verdict_failure_does_not_fail_run`：`app.extract_verdicts` 拋例外，回傳碼仍為 0，網站仍產出。
- [ ] **Step 2: 跑測試確認失敗。**
- [ ] **Step 3: 實作。** `rpt = latest_report_path(cfg.reports_dir)`；`rpt and not verdicts_path(rpt).exists()` 時，在 `try/except Exception: log.exception(...)` 內 `client = client or GeminiClient(cfg.gemini_api_key)`、`model = client.pick_model("flash", cfg.verifier_model, FALLBACK_MODEL)`、`extract_verdicts(client, model, rpt)`。不設任何失敗旗標。
- [ ] **Step 4: 跑測試**：`.venv/bin/pytest -q` 全綠。
- [ ] **Step 5: Commit** `feat: extract verdicts for the latest report on each run`

### Task 3: site_data 讀評估

**Files:**
- Modify: `src/site_data.py`
- Test: `tests/test_site_data.py`

**Interfaces:**
- Consumes: `ReportVerdicts`、`StockVerdict`、`verdicts_path`（Task 1）。
- Produces:
  - `VERDICT_LABEL = {"reasonable": "位階合理", "overextended": "短線漲多", "risk": "風險升高"}`
  - `SiteData` 新增 `verdicts: dict[str, StockVerdict]`（鍵為 `ticker.replace("-", ".")`）與 `verdict_report: ReportDoc | None`，兩者給預設值（空 dict／None），不破壞既有建構呼叫。
  - `ReportDoc` 新增 `path: Path`（`_load_reports` 填入），供找對應 JSON。

- [ ] **Step 1: 寫失敗測試**（`make_data` 的 reports 參數可同時放 `.json` 檔，`_load_reports` 已只認 `.md`）
  - `test_verdicts_from_latest_report_with_json`：兩份報告都有 JSON → `verdict_report.day` 為較新的那份。
  - `test_verdicts_fall_back_when_latest_has_none`：只有較舊報告有 JSON → 用較舊那份。
  - `test_verdicts_corrupt_json_skipped`：最新 JSON 內容為 `"{"` → 記 warning、改用下一份（沒有就空 dict、None）。
  - `test_verdict_dash_ticker_matches_stock_key`：JSON 內 `BRK-B` → `data.verdicts["BRK.B"]` 存在。
- [ ] **Step 2: 跑測試確認失敗。**
- [ ] **Step 3: 實作** `_load_verdicts(reports: list[ReportDoc]) -> tuple[dict[str, StockVerdict], ReportDoc | None]`：依 reports（已新到舊）找第一個 JSON 存在且 `ReportVerdicts.model_validate_json` 成功者；`FileNotFoundError` 直接跳過，`ValueError` warning 後跳過。
- [ ] **Step 4: 跑測試**：全綠。
- [ ] **Step 5: Commit** `feat: load latest stock verdicts for the site`

### Task 4: 網站顯示、篩選與文件

**Files:**
- Modify: `src/site_builder.py`（`_stock_row`、`_stock_tools`、`_stock_page`、`_stocks`）
- Modify: `src/site_template.html`（CSS 三個分組顏色；JS 篩選分兩組）
- Modify: `docs/superpowers/specs/2026-12-20-report-site-design.md`（第 16 行原則；標的頁與列表描述）
- Modify: `CLAUDE.md`（第 4 節 Drive 目錄樹 reports 下加 `*_verdicts.json`；第 6 節階段 4 末加一條抽取說明；階段 5 加一句標籤來源）
- Test: `tests/test_site_builder.py`

**Interfaces:**
- Consumes: `SiteData.verdicts`、`SiteData.verdict_report`、`VERDICT_LABEL`（Task 3）。

- [ ] **Step 1: 寫失敗測試**（以 `site()` helper 加一個寫 JSON 的變體）
  - `test_stock_row_has_verdict_tag_and_attr`：NVDA 有 `overextended` → 該列含 `data-verdict="overextended"` 與 `短線漲多`；MU 無評估 → `data-verdict="none"`，列內不含任何 `VERDICT_LABEL` 值。
  - `test_stock_tools_has_two_filter_groups`：含 `name="stance"` 的勾選 4 個、`name="verdict"` 的勾選 4 個（三組＋`none`）。
  - `test_stock_page_shows_verdict_date_and_reason`：`t-NVDA` 區塊含 `現況評估（2026-12-10 報告）`、`短線漲多`、reason 文字與 `#r-2026-12-10` 連結（`_link(f"r-{r.id}", ...)`）；`t-MU` 含 `最新報告未評估此標的`。
  - `test_verdict_reason_escaped`：reason 為 `<script>x</script>` → 輸出含 `&lt;script&gt;`，不含 `<script>x`。
  - 無任何 JSON 時，既有測試全部照過（標的頁不顯示評估段落）。
- [ ] **Step 2: 跑測試確認失敗。**
- [ ] **Step 3: 實作。** 評估標籤 class 用 `tag v-{group}`，避免與講者立場的 `bullish/bearish` 顏色混淆（樣式由實作者定，需與立場標籤看得出不同，深淺色主題都可讀）。JS：`stances` 改取 `:checked[name=stance]`，新增 `verdicts` 取 `:checked[name=verdict]`，比對 `r.dataset.verdict`，兩組條件 AND。無評估資料時（`verdict_report is None`）`_stock_tools` 不輸出評估勾選組。
- [ ] **Step 4: 跑測試**：`.venv/bin/pytest -q` 全綠；另用 sample 資料手動產一次網頁（`build_site`）並以瀏覽器截圖確認標籤與篩選可用。
- [ ] **Step 5: Commit** `feat: show stock verdict tags and filters on the site`
