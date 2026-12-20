# 報告閱讀網站 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每次 `main.py` 跑完後，把雙週報告、單集摘要與各標的歷次看法產生成單一 HTML 檔，使用者以只有本人能開的固定網址閱讀。

**Architecture:** `src/site_data.py` 讀檔並計算變化標記（不碰 HTML）；`src/site_builder.py` 把結果填入 `src/site_template.html`，寫到 `data/site/index.html`。Apps Script 只負責讀出這個檔案並顯示。`main.py` 在最後呼叫一次，失敗不影響 state。

**Tech Stack:** Python 3.10+、`markdown-it-py`、原生 HTML/CSS/JS、Google Apps Script。

**Spec:** `docs/superpowers/specs/2026-12-20-report-site-design.md`

## Global Constraints

- 不放逐字稿；出處（如 `EP719 23:15`）照原文顯示。
- 不改分析 prompt、報告格式、`state.json` 結構，不增加 LLM 呼叫。
- LLM 與 RSS 文字一律不可信：Markdown 停用原始 HTML，其餘文字用 `html.escape`。連結只接受 http／https，並加 `target="_blank" rel="noopener noreferrer"`。
- 網頁不載入任何外部資源（含圖片、字型、CDN）。
- 立場顯示：bullish 看多、bearish 看空、neutral 中性、cautious 謹慎。
- 介面文字用台灣繁體中文。手機（375px）與桌面可讀。預設深色，附深／淺色切換按鈕。
- 單元測試不連網。測試指令：`.venv/bin/pytest -q`（基準：92 passed）。
- repo 是公開的：真實報告、摘要、Apps Script 網址都不得 commit。
- 在分支 `feat/report-site` 上工作；不 push、不部署，這兩件由使用者決定。

## Review Focus

1. 中文粗體緊接文字（`**「看多」**的理由`）與表格內的 `<br>`：應正常顯示，不可露出 `**` 或 `<br>` 字樣。→ Task 3
2. `BRK.B` 與 `BRK-B` 兩種寫法：應是同一檔標的，歷史不可斷成兩頁。→ Task 2
3. 報告開頭的集數列被改動而解析不到：報告仍要出現在列表並可閱讀，只是沒有「本期標的變化」。→ Task 2、3
4. 第一次執行、尚無報告或尚無任何集數：應顯示說明文字，不可當掉或空白。→ Task 3
5. Drive 暫時讀取失敗（非缺檔的 `OSError`）：應保留舊網頁並回傳 1，不可產生缺集的網頁蓋掉舊的。→ Task 2、4

## 檔案分工

| 檔案 | 責任 |
|---|---|
| `src/site_template.html` | 版型：CSS、導覽列、切頁 JS；占位符 `{{BODY}}` |
| `src/site_data.py` | 讀 state／JSON／摘要／報告，計算標的歷史與標記 |
| `src/site_builder.py` | Markdown 轉 HTML、組各頁、寫檔 |
| `apps_script/Code.gs`、`appsscript.json`、`README.md` | 顯示網頁的程式、權限設定、部署步驟 |
| `main.py`、`src/config.py` | 接入點與 `site_dir` 路徑 |

---

### Task 1: 版型、Apps Script 與實機試用

先驗證規格列出的三項風險；未通過就不往下做。

**Files:** Create `src/site_template.html`, `apps_script/Code.gs`, `apps_script/appsscript.json`, `apps_script/README.md`

**Interfaces — Produces:**
- 版型含且只含一個 `{{BODY}}`。每頁是 `<section id="..." data-nav="..." hidden>`；`data-nav` 為 `home|reports|episodes|stocks|sectors`，對應導覽列五個連結（首頁、報告、單集、標的、產業看法），連結目標就是同名的 `#home` 等。
- 頁面 id：五個列表頁同上；內頁為 `r-<report id>`、`e-<episode_code>`、`t-<ticker>`。頁內連結一律寫 `<a href="#id">`。
- CSS class：`muted`（次要文字）、`tag`（變化標記）、`row`（列表列）、`table-wrap`（寬表格橫向捲動）。

- [ ] **Step 1: 建分支** `git switch -c feat/report-site`，並 commit 設計與計畫文件：`docs: add report site design and plan`

- [ ] **Step 2: 寫 `src/site_template.html`**

`lang="zh-Hant-TW"`，系統字型，`color-scheme: light dark`，內文最寬約 720px，連結與按鈕可用鍵盤操作且焦點可見，切頁後目前頁的導覽連結設 `aria-current="page"`。切頁 JS 照抄（Apps Script 的 iframe 內要用官方 history API，本機開檔則用 hash）：

```js
const gs = window.google && google.script && google.script.history;
function show(id) {
  const el = document.getElementById(id) || document.getElementById('home');
  document.querySelectorAll('section[data-nav]').forEach(s => { s.hidden = s !== el; });
  document.querySelectorAll('nav a').forEach(a => {
    if (a.getAttribute('href') === '#' + el.dataset.nav) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
  window.scrollTo(0, 0);
}
document.addEventListener('click', e => {
  const a = e.target.closest('a[href^="#"]');
  if (!a) return;
  e.preventDefault();
  const id = a.getAttribute('href').slice(1);
  if (gs) { gs.push(null, {}, id); show(id); } else location.hash = id;
});
if (gs) {
  gs.setChangeHandler(e => show(e.location.hash));
  google.script.url.getLocation(l => show(l.hash));
} else {
  addEventListener('hashchange', () => show(decodeURIComponent(location.hash.slice(1))));
  show(decodeURIComponent(location.hash.slice(1)));
}
```

- [ ] **Step 3: 寫 Apps Script**（逐層找資料夾，避免讀到別人分享的同名檔）

`Code.gs`：
```js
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
```

`appsscript.json`：
```json
{
  "timeZone": "Asia/Taipei",
  "runtimeVersion": "V8",
  "exceptionLogging": "STACKDRIVER",
  "oauthScopes": ["https://www.googleapis.com/auth/drive.readonly"],
  "webapp": { "executeAs": "USER_DEPLOYING", "access": "MYSELF" }
}
```

`README.md`：繁中逐步說明——在 script.google.com 建專案、貼上兩個檔案（含如何顯示資訊清單檔）、部署為網頁應用程式、確認「只有我自己」、處理「未經驗證的應用程式」授權畫面、手機加到主畫面、出現權限錯誤時改用只登入一個帳號的瀏覽器設定檔、改 `Code.gs` 才需要重新部署。

- [ ] **Step 4: 產生試用頁**到 `local_data/site/index.html`（已被 `.gitignore` 排除）：用一次性指令把版型的 `{{BODY}}` 換成五個假資料列表頁、一個內頁 `t-NVDA`、一個含 8 欄表格的 `r-test`，並填充假文字使檔案約 2 MB。

- [ ] **Step 5: 本機檢查**：用 playwright 開啟該檔，375px 與 1280px 各截圖一次；點「標的」→ NVDA → 返回兩次。Expected：依序回到標的列表、首頁；console 無錯誤；無任何外部請求。

- [ ] **Step 6: Commit** `feat: add site template and Apps Script viewer`

- [ ] **Step 7: 停下，交給使用者實機試用**。請使用者把試用頁上傳到 Drive 的 `GooayeAnalyst/data/site/`、照 README 部署，並回報：
  1. 電腦與手機都能開，約 2 MB 的頁面顯示完整。
  2. 登出或換另一個帳號（無痕視窗）打不開。
  3. 手機上切頁與返回鍵正常。

  任一項不行且無法簡單解決：停止，回頭討論改用 Cloudflare。

---

### Task 2: 資料讀取與變化標記

**Files:** Create `src/site_data.py`; Test `tests/test_site_data.py`

**Interfaces**
- Consumes: `State`、`ProcessedEpisode`、`EpisodeAnalysis`、`USStockMention`、`parse_dt`（`src/schemas.py`）；`Config`
- Produces:

```python
STANCE_LABEL = {"bullish": "看多", "bearish": "看空", "neutral": "中性", "cautious": "謹慎"}

@dataclass(frozen=True)
class EpisodeDoc:
    index: int            # 在全部 processed_episodes 依發布時間排序後的位置
    code: str
    title: str
    published: datetime
    analysis: EpisodeAnalysis
    summary_md: str

@dataclass(frozen=True)
class Appearance:         # 一檔標的在一集內的出現
    episode: EpisodeDoc
    mentions: list[USStockMention]
    tags: list[str]
    # property stance -> str：mentions 最後一筆的 stance

@dataclass(frozen=True)
class ReportDoc:
    id: str               # "2026-12-10" 或同日第二份 "2026-12-10-2"
    day: str              # "2026-12-10"
    codes: list[str]      # 解析不到為 []
    text: str

@dataclass(frozen=True)
class SiteData:
    episodes: list[EpisodeDoc]             # 舊到新
    reports: list[ReportDoc]               # 新到舊
    stocks: dict[str, list[Appearance]]    # 每檔舊到新；dict 依最後提及時間新到舊

def load_site_data(cfg: Config, state: State) -> SiteData
def extract_watchlist(report_text: str) -> str | None   # 含「## 四」標題行，到下一個「## 」之前
def report_header(report_text: str) -> str              # 第一個「## 」之前，去掉「# 」標題行
```

規則：
- 標籤順序為首次提及／立場轉變／間隔：`首次提及`、`看多 → 謹慎`、`相隔 9 集`（`index` 差大於 1 才加）。首次提及時不加其他標籤。
- 標的 key 為 `ticker.replace("-", ".")`。
- 集數的 JSON 或摘要：`FileNotFoundError`、`IsADirectoryError`、`ValueError` 記 warning 並略過該集；其他 `OSError` 往上拋。被略過的集數仍佔 `index`。
- 報告檔名符合 `^(\d{4}-\d{2}-\d{2})_biweekly_report(?:_(\d+))?\.md$` 才收，依（日期, 份數）排序，份數以數字比較。集數取自檔頭的 `（共 N 集：EP718, EP719）`。

- [ ] **Step 1: 寫失敗測試**。輔助函式 `make_data(tmp_path, eps, reports=()) -> tuple[Config, State]`：`eps` 為 `(code, "2026-11-01", [(ticker, stance), ...])` 清單，寫出 JSON 與摘要檔；`reports` 為 `(檔名, 內文)`。測試與斷言：

```python
def test_tags_first_change_and_gap(tmp_path):
    # EP1 NVDA 看多；EP2 NVDA 看多；EP3 無；EP4 NVDA 謹慎
    assert [a.tags for a in d.stocks["NVDA"]] == [["首次提及"], [], ["看多 → 謹慎", "相隔 2 集"]]

def test_single_appearance_only_first_tag(tmp_path):
    assert [a.tags for a in d.stocks["MU"]] == [["首次提及"]]

def test_processing_order_does_not_matter(tmp_path):
    # state 內順序為 EP3, EP1, EP2
    assert [e.code for e in d.episodes] == ["EP1", "EP2", "EP3"]

def test_same_episode_twice_uses_last_stance(tmp_path):
    # EP1 NVDA 看多、NVDA 謹慎；EP2 NVDA 謹慎
    assert len(d.stocks["NVDA"][0].mentions) == 2
    assert d.stocks["NVDA"][1].tags == []

def test_dot_and_dash_tickers_merge(tmp_path):
    # EP1 BRK.B；EP2 BRK-B
    assert list(d.stocks) == ["BRK.B"] and len(d.stocks["BRK.B"]) == 2

def test_stocks_sorted_by_last_mention(tmp_path):
    # EP1 NVDA、MU；EP2 MU
    assert list(d.stocks) == ["MU", "NVDA"]

def test_broken_episode_skipped_but_counts_in_gap(tmp_path, caplog):
    # EP1 NVDA；EP2 的 JSON 損毀；EP3 NVDA
    assert [e.code for e in d.episodes] == ["EP1", "EP3"]
    assert d.stocks["NVDA"][1].tags == ["相隔 2 集"] and "EP2" in caplog.text

def test_transient_read_error_propagates(tmp_path, monkeypatch):
    # Path.read_text 拋 OSError(5, "I/O error")
    with pytest.raises(OSError): load_site_data(cfg, state)

def test_reports_order_and_codes(tmp_path):
    # 同日 _report.md、_report_2.md、_report_10.md，加上較舊一份與 notes.md
    assert [r.id for r in d.reports] == ["2026-12-10-10", "2026-12-10-2", "2026-12-10", "2026-11-26"]
    assert d.reports[0].codes == ["EP718", "EP719"]

def test_unparseable_header_keeps_report(tmp_path):
    assert d.reports[0].codes == [] and d.reports[0].text

def test_extract_watchlist():
    t = "# T\n\n- 日期\n\n## 三、檢核\nx\n\n## 四、潛在布局與觀察清單\n### 合理\n- NVDA\n\n## 聯網來源\n- s\n"
    assert extract_watchlist(t) == "## 四、潛在布局與觀察清單\n### 合理\n- NVDA"
    assert extract_watchlist("# T\n\n## 一、主軸\n") is None
    assert report_header(t) == "- 日期"
```

- [ ] **Step 2:** `.venv/bin/pytest tests/test_site_data.py -q` → FAIL（`No module named 'src.site_data'`）
- [ ] **Step 3:** 依上列介面與規則實作 `src/site_data.py`
- [ ] **Step 4:** 同一指令 → 全部 PASS
- [ ] **Step 5: Commit** `feat: load site data and track stance changes per ticker`

---

### Task 3: 產生網頁

**Files:** Create `src/site_builder.py`; Modify `src/config.py`（在 `reports_dir` 旁加 `site_dir` property，回傳 `data_dir / "site"`）、`requirements.txt`（加 `markdown-it-py>=3.0`）; Test `tests/test_site_builder.py`

**Interfaces**
- Consumes: Task 1 的版型與 id 規則；Task 2 的全部介面；`atomic_write_text(path, text)`
- Produces: `render_markdown(text: str) -> str`、`render_site(data: SiteData) -> str`、`build_site(cfg: Config, state: State) -> Path`

Markdown 設定已在 4.4.0 試過可行，照此實作（`**` 的補救是因為 CommonMark 不認得緊接中文字的粗體結尾）：

```python
md = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
md.validateLink = lambda u: u.startswith(("http://", "https://"))
# text 規則：escapeHtml 後，&lt;br&gt;（含 <br/>）還原為 <br>，殘留的 \*\*([^*]+?)\*\* 轉為 <strong>
# link_open 規則：加 target="_blank" rel="noopener noreferrer"
```

表格外層包 `<div class="table-wrap">`。

各頁內容：
- **首頁**：有報告時依序為 `report_header`、`extract_watchlist`（沒有就改放整份報告）、「本期標的變化」、「看完整報告」連結。變化區每檔一列，依 `stocks` 順序，只列本期 `codes` 有提到的標的；列出本期每次出現（舊到新）的集數、立場、標籤，若本期之前提過，最前面再加上一次的集數與立場。`codes` 為空就不顯示此區。無報告時顯示「尚無雙週報告」與最新單集摘要；連單集都沒有時顯示「尚無內容」。
- **報告／單集**：列表新到舊，內頁為全文與返回列表連結。報告列顯示日期與涵蓋集數，單集列顯示標題與日期。
- **標的**：列表顯示代碼、最後提及集數與日期、最近立場。內頁頁首為 `最後提及：EP721（12/09）`，跨年時仍可分辨，故每次出現的標題用完整日期 `2026-12-09`；新到舊列出立場、標籤、論點、催化劑／風險、`EP721 23:15`，並附 `codes` 與該檔出現集數有交集的報告連結。
- **產業看法**：各集新到舊，每筆含主題、看法、瓶頸、`EP721 08:20`；沒有產業主題的集數不列。

- [ ] **Step 1: 裝依賴** `uv pip install -r requirements.txt`
- [ ] **Step 2: 寫失敗測試**（沿用 Task 2 的 `make_data`；`section(html, id)` 輔助函式取出單一 `<section>`）：

```python
def test_markdown_cjk_bold_and_br():
    assert "<strong>「看多」</strong>的理由" in render_markdown("**「看多」**的理由")
    out = render_markdown("| a |\n|---|\n| 1<br>2 |\n")
    assert "1<br>2" in out and 'class="table-wrap"' in out

def test_markdown_blocks_untrusted():
    out = render_markdown("<script>x</script> [a](javascript:x) ![p](https://e.com/p.png) [ok](https://r.com)")
    assert "<script" not in out and 'href="javascript' not in out and "<img" not in out
    assert '<a href="https://r.com" target="_blank" rel="noopener noreferrer">ok</a>' in out

def test_json_and_title_text_escaped(tmp_path):
    # 標題、thesis、theme 皆含 <img src=x onerror=1>
    assert "<img" not in html

def test_home_shows_watchlist_then_changes(tmp_path):
    # EP1 NVDA 看多；EP2 空；EP3 NVDA 謹慎；報告涵蓋 EP2, EP3，第四章含「觀察重點」，第一章含「主軸內容」
    home = section(html, "home")
    assert home.index("觀察重點") < home.index("本期標的變化")
    assert "主軸內容" not in home and "免責聲明" in home
    assert "EP1" in home and "看多 → 謹慎" in home and "相隔 2 集" in home

def test_home_without_chapter_four_shows_full_report(tmp_path): ...   # "主軸內容" in home
def test_home_unparseable_codes_hides_changes(tmp_path): ...          # "本期標的變化" not in home，且 "r-2026-12-10" in html
def test_home_no_report_shows_latest_episode(tmp_path): ...           # "尚無雙週報告" in home，且含最新一集摘要
def test_empty_state_renders(tmp_path): ...                           # "尚無內容" in home

def test_all_history_reachable(tmp_path):
    # 2 份報告、3 集、2 檔標的：每個 href="#x" 都有對應 id="x"，且每份報告、每集、每檔都有內頁
    assert set(re.findall(r'href="#([^"]+)"', html)) <= set(re.findall(r'id="([^"]+)"', html))

def test_stock_page(tmp_path):
    page = section(html, "t-NVDA")
    assert "最後提及：EP3（11/08）" in page and page.index("EP3") < page.index("EP1")
    assert 'href="#r-2026-12-10"' in page

def test_no_transcript_or_external_resource(tmp_path):
    # 逐字稿檔內容為「逐字稿原文」
    assert "逐字稿原文" not in html and "{{" not in html
    assert not re.search(r'(?:src|@import|url\()\s*=?\s*["\']?https?:', html)

def test_build_site_writes_file(tmp_path):
    assert build_site(cfg, state) == tmp_path / "site" / "index.html"
```

- [ ] **Step 3:** `.venv/bin/pytest tests/test_site_builder.py -q` → FAIL
- [ ] **Step 4:** 實作；`{{BODY}}` 用 `str.replace` 填入
- [ ] **Step 5:** 同一指令 → 全部 PASS
- [ ] **Step 6: 看畫面**：以含長論點、8 欄表格、只出現一次與相隔 9 集標的的假資料產生 `local_data/site/index.html`，playwright 以 375px、1280px、深色各截圖首頁、報告、標的內頁。Expected：整頁無橫向捲動（表格只在自己的框內捲動），文字不重疊。
- [ ] **Step 7: Commit** `feat: render report site`

---

### Task 4: 接入主流程與文件

**Files:** Modify `main.py`（`run()` 內階段 4 之後、`if failed or report_failed` 之前）、`CLAUDE.md`; Test `tests/test_main.py`

**Interfaces — Consumes:** `build_site(cfg, state) -> Path`

- [ ] **Step 1: 寫失敗測試**（沿用 `test_main.py` 既有的 `patch_feed`、`FakeClient`、`FakeTranscriber`）：

```python
def test_site_built_even_without_new_episodes(tmp_path, monkeypatch): ...
    # 第二次執行（無新集數）前刪掉 site/index.html；執行後檔案存在且回傳 0

def test_site_failure_returns_1_and_keeps_state_and_old_page(tmp_path, monkeypatch): ...
    # build_site 拋 OSError；run() == 1、processed_episodes 數量不變、舊 index.html 內容不變
```

既有的 `test_dry_run_lists_8_and_writes_nothing` 已涵蓋 `DRY_RUN` 不寫檔。

- [ ] **Step 2:** `.venv/bin/pytest tests/test_main.py -q` → 新測試 FAIL
- [ ] **Step 3: 實作**：以 `try/except Exception` 包住 `build_site`，失敗用 `log.exception("網站產生失敗，保留舊網頁")` 並設 `site_failed = True`；最後的失敗判斷與錯誤訊息納入 `site_failed`
- [ ] **Step 4:** `.venv/bin/pytest -q` → 全部 PASS（含原有 92 項）
- [ ] **Step 5: 更新 `CLAUDE.md`**：第 3 節待開發清單加一項已完成；第 4 節兩個目錄樹加 `data/site/`、`apps_script/` 與三個新檔；第 6 節加「階段 5：閱讀網站」，寫明接入點、失敗隔離、不放逐字稿、變化標記規則、部署見 `apps_script/README.md`
- [ ] **Step 6: Commit** `feat: build report site after each run`

- [ ] **Step 7: 真實資料驗收（使用者）**：合併並 push 後跑一次 Colab，在手機開啟網址。確認首頁是最新一期、舊報告與所有單集都在、任選一檔標的與單集摘要核對一致。在此之前只能宣稱「以假資料驗證通過」。
