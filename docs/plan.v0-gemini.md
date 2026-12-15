# CLAUDE.md — 股癌（Gooaye）Podcast 自動化分析與美股驗證系統開發規格書

本文件為 `gooaye-analyst` 專案的開發與協作規格書，供 Claude Code 在本機開發、測試、重構與除錯時作為唯一準則。

## 1. 專案目標與核心設計原則

針對台灣投資 Podcast「股癌（Gooaye）」（每週三、六固定更新），建立一套**零維運（Zero-Ops）**半自動化分析流程：

1. **單集自動解析**：透過 SoundOn RSS 抓取新集數音檔，以 GPU 轉錄為台灣繁體中文逐字稿，再由 LLM 產出單集閱讀摘要與美股關聯結構化 JSON。
2. **雙週美股綜合驗證**：每累積滿 4 集（或手動強制觸發）時，結合 `yfinance` 量化數據與 LLM 聯網搜尋，驗證講者觀點合理性、市場定價位階（Priced-in 檢驗）與反方論點，產出結構化美股研究報告。

### 架構原則：薄型 Colab 啟動器 + 純 Python 模組
- **不做重型維運**：不使用 VPS、Cron、n8n 或外部資料庫。
- **程式碼與資料分離**：
  - 程式碼本體放於本機與 GitHub（由 Claude Code 開發維護）。
  - 執行與 GPU 轉錄由 Google Colab（T4 GPU）負責，透過 `runner.ipynb` 自動 `git pull` 至 Colab 本機暫存 `/content/gooaye-analyst` 後執行 `main.py`（**切勿將 Git Repo 放在 Google Drive FUSE 內**）。
  - 資料與報告全數歸檔於 Google Drive 的 `MyDrive/GooayeAnalyst/data/`。

## 2. 目前專案進度

### 已完成（Google Drive 端）
- 已在 Google Drive 建立 `MyDrive/GooayeAnalyst/` 完整目錄架構：
  - `runner.ipynb`：薄型 Colab 啟動器，已內建參數表單、GPU 檢查（`nvidia-smi`）、Drive 掛載、Secrets 讀取、GitHub 同步至 `/content/gooaye-analyst`、`main.py` 執行與進度總覽。
  - `data/state.json`：已建立初始狀態檔（含 8 集初次抓取上限與 watermark 欄位）。
  - `data/transcripts/`、`data/episodes/`、`data/reports/` 空資料夾皆已就緒。

### 待開發（GitHub Repo `gooaye-analyst` 端 — 本階段任務）
- [ ] 初始化專案架構、`requirements.txt` 與 `.env.example`
- [ ] 實作 `src/config.py`（讀取環境變數並相容本機開發與 Colab 執行）
- [ ] 實作 `src/schemas.py`（Pydantic 結構化輸出與 `state.json` 模型）
- [ ] 實作 `src/rss_fetcher.py`（SoundOn RSS 解析、8 集初次抓取 + watermark 補跑邏輯、MP3 暫存下載）
- [ ] 實作 `src/transcriber.py`（`faster-whisper` GPU 轉錄 + `opencc` 繁中轉換）
- [ ] 實作 `src/episode_analyzer.py`（單集 Gemini 摘要與結構化 JSON 抽取）
- [ ] 實作 `src/market_verifier.py`（`yfinance` 量化表 + LLM 聯網驗證雙週報告）
- [ ] 實作 `main.py` 主調度器（支援 `DRY_RUN`、`FORCE_BIWEEKLY`、冪等寫入與錯誤隔離）
- [ ] 補齊單元測試（RSS 錨點邏輯、ticker 驗證、狀態原子寫入）並完成本機單集端對端測試

## 3. 系統架構與目錄結構

### Google Drive 目錄結構（已建置完成）
```text
Google Drive / MyDrive / GooayeAnalyst /
├── runner.ipynb                 # 薄型 Colab 啟動器
└── data/
    ├── state.json               # 進度與歷史錨點紀錄
    ├── transcripts/             # 完整繁中逐字稿（如 EP721_transcript.txt）
    ├── episodes/                # 單集產出（EP721_summary.md、EP721_structured.json）
    └── reports/                 # 雙週美股驗證報告（如 2026-12-10_biweekly_report.md）
```

### GitHub Repo 目錄結構（待建置）
```text
gooaye-analyst/
├── CLAUDE.md                    # 本文件
├── requirements.txt             # Python 依賴套件
├── .env.example                 # 本機開發用環境變數範本
├── main.py                      # 流程總調度入口
├── src/
│   ├── __init__.py
│   ├── config.py                # 環境變數、RSS URL、模型名稱與路徑設定
│   ├── schemas.py               # Pydantic 資料結構（State、EpisodeAnalysis）
│   ├── state_manager.py         # state.json 載入與原子寫入（temp -> os.replace）
│   ├── rss_fetcher.py           # SoundOn RSS 解析、watermark 篩選與 MP3 下載
│   ├── transcriber.py           # faster-whisper GPU 轉錄 + OpenCC 繁中校對
│   ├── llm_client.py            # LLM 抽象介面（預設 Gemini，預留未來替換彈性）
│   ├── episode_analyzer.py      # 階段 3：單集摘要與結構化抽取
│   └── market_verifier.py       # 階段 4：yfinance 量化數據 + 雙週聯網驗證報告
└── tests/
    ├── test_rss_watermark.py    # 測試初次 8 集與後續補跑錨點邏輯
    └── test_schemas.py          # 測試 ticker 驗證與狀態檔相容性
```

## 4. 與 `runner.ipynb` 的環境變數契約

`runner.ipynb` 在呼叫 `python -u main.py` 前會自動設定以下環境變數，`src/config.py` 必須完整支援（並在本機執行時提供 `.env` fallback）：

| 環境變數 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | （必填） | Gemini API 金鑰（Colab Secrets 注入） |
| `DATA_DIR` | `./local_data` | 資料根目錄（Colab 端會傳入 `/content/drive/MyDrive/GooayeAnalyst/data`） |
| `INITIAL_BACKFILL_LIMIT` | `8` | 初次執行時最多往回抓取的集數（約一個月），更舊集數永久捨棄 |
| `MAX_EPISODES_PER_RUN` | `8` | 單次執行最多處理集數上限（防呆，避免 GPU 超時） |
| `WHISPER_MODEL` | `turbo` | `faster-whisper` 模型名稱（支援 `turbo`、`dropbox-dash/faster-whisper-large-v3-turbo`、`large-v3`） |
| `FORCE_BIWEEKLY` | `false` | 為 `true` 時即使 `pending_for_biweekly` 未滿 4 集也強制產出雙週報告 |
| `DRY_RUN` | `false` | 為 `true` 時僅解析 RSS 並列印預計處理／補跑清單，不下載音檔、不呼叫 GPU 與 LLM |

## 5. 四階段流程與必守工程規範

### 階段 1：SoundOn RSS 抓取與歷史錨點（`rss_fetcher.py`）
- **節目來源**：股癌 SoundOn 節目 ID 為 `954689a5-3096-43a4-a80b-7810b219cef3`（先以 `feedparser` 實測確認官方 RSS XML URL 並寫入 `config.py`）。
- **初次執行規則（嚴格往回只抓 8 集）**：
  - 判斷條件：`state.watermark_guid is None and state.watermark_published_at is None and len(state.processed_episodes) == 0`。
  - 取 RSS 最新的 `INITIAL_BACKFILL_LIMIT`（預設 8）集，**按時間由舊到新排序**準備處理。
  - 將這 8 集當中**最舊那一集**的 `guid` 與 `published_at` 寫入 `watermark_guid` 與 `watermark_published_at`，作為永久歷史下限；更舊的集數一律捨棄。
- **後續執行規則（有限度自動補跑）**：
  - 由新到舊掃描 RSS，遇到「等於 `watermark_guid`」或「發布時間早於 `watermark_published_at`」立即停止掃描（最遠只回溯到初次執行抓的集數範圍，絕不無限往前回溯）。
  - 過濾掉 `guid` 已存在於 `processed_episodes` 的集數，其餘漏跑或上次失敗的集數即為本輪待補跑清單，受 `MAX_EPISODES_PER_RUN` 上限保護，並由舊到新依序處理。
- **集數代碼解析防呆**：股癌標題常含 Emoji（如 `EP714 | 🥏`），偶有特別企劃無 EP 編號。以正則擷取 `EP\d+`；若匹配失敗，fallback 為 `{YYYYMMDD}_{guid[:8]}`，確保檔名合法不衝突。
- **音檔暫存**：MP3 下載至 `/tmp/`，單集轉錄完成後在 `finally` 區塊立即刪除，不佔用 Google Drive 空間。

### 階段 2：GPU 轉錄與繁中轉換（`transcriber.py`）
- 使用 `faster-whisper` 載入 `WHISPER_MODEL`（`device="cuda"`、`compute_type="float16"`，本機無 GPU 測試時可 fallback CPU）。
- **轉錄防幻覺參數**：
  - `language="zh"`（避免片頭英文或音樂導致語種誤判）
  - `vad_filter=True`（過濾靜音）
  - `condition_on_previous_text=False`（避免長音檔重複跳針）
  - `initial_prompt`：注入台灣財經、半導體供應鏈與美股常見術語（如「股癌、台積電、CoWoS、法說會、毛利率、輝達、博通、美光、FOMC、CPI、PCE、AI 伺服器、GB200、ASIC」）。
- **記憶體管理**：單次執行若需轉錄多集，只初始化一次 `WhisperModel`；全部轉錄完成後手動釋放模型並呼叫 `gc.collect()` 與 `torch.cuda.empty_cache()`。
- **繁中統一**：使用 `opencc`（`s2twp`）將逐字稿轉為台灣慣用繁體中文，存檔至 `{DATA_DIR}/transcripts/{episode_code}_transcript.txt`。

### 階段 3：單集摘要與結構化抽取（`episode_analyzer.py`）
- 透過新版 `google-genai` SDK 呼叫（預設模型 `gemini-2.5-flash`），使用 Pydantic 啟用 Structured Outputs。
- **Prompt 防呆要求**：
  - 明確指示**忽略開頭與中段的贊助業配內容**（如 VPN、保健食品、生活用品），不得將業配品牌納入產業或股票標的。
  - 先進行同音錯字語意還原（如「灰達 → 輝達 / NVDA」），再將台灣供應鏈與產業觀點映射為對應的美股直接標的或代表性 ETF。
- **Ticker 驗證**：所有 `us_stock_mentions[].ticker` 必須通過正規化驗證（轉大寫、僅允許 1～5 碼英文字母或含 `-`/`.` 的合法美股代碼，排除台股 4 碼數字代碼）。
- **冪等性與原子寫入**：每完成 1 集，立即輸出 `{episode_code}_summary.md` 與 `{episode_code}_structured.json`，並以「先寫暫存檔再 `os.replace`」更新 `state.json`，確保中途斷線不重複跑已完成集數。

### 階段 4：雙週美股驗證報告（`market_verifier.py`）
- **觸發條件**：本輪所有新集數處理完畢後，若 `len(state.pending_for_biweekly) >= 4` 或 `FORCE_BIWEEKLY=true`，即以目前所有 pending 集數（即使一次補跑超過 4 集也合併涵蓋）產出一份綜合報告，成功寫入檔案後再清空 `pending_for_biweekly` 並更新 `last_biweekly_report`。
- **硬數據層（`yfinance`）**：
  - 彙整 pending 集數中所有不重複美股／ETF 代碼；若超過 20 檔，依「提及集數 + 立場明確度」排序取前 15～20 檔做深度驗證，其餘列為觀察附錄。
  - 批次取得最新收盤價、近 2 週與 3 個月漲跌幅、距 52 週高點回檔幅度、Forward P/E、市值、下次財報日。
  - **容錯**：ETF 無 `forwardPE` 或 `next_earnings_date` 時填 `N/A`；單一 ticker 失敗僅記 warning，不可中斷報告產出。
- **推理與聯網層（Gemini + Google Search Grounding）**：
  - 預設使用高推理模型（如 `gemini-2.5-pro`）開啟 Google Search Grounding，輸入「pending 集數完整逐字稿 + 量化數據表」，輸出 Markdown 報告至 `{DATA_DIR}/reports/{YYYY-MM-DD}_biweekly_report.md`。
  - 報告固定包含四章節：
    1. 跨週主軸與觀點演變
    2. 美股標的量化儀表板（直接嵌入 `yfinance` 實測數據）
    3. 核心論點合理性檢核（基本面佐證、是否已充分定價 Priced-in、最大反方論點 Bear Case）
    4. 潛在布局與觀察清單（分三組：邏輯成立且位階合理 / 邏輯成立但短線漲多 / 風險升高或出現反證）
- **預留 LLM 切換彈性**：透過 `src/llm_client.py` 封裝呼叫介面，讓 Stage 4 未來可透過環境變數（如 `VERIFIER_PROVIDER=gemini|anthropic|openai`）無痛切換或比對不同模型。

## 6. 核心資料結構規格

### `state.json`（已初始化於 Google Drive）
```json
{
  "schema_version": 1,
  "initial_backfill_limit": 8,
  "watermark_guid": null,
  "watermark_published_at": null,
  "processed_episodes": [
    {
      "guid": "soundon-ep-id",
      "episode_code": "EP721",
      "title": "EP721 ...",
      "published_at": "2026-12-09",
      "transcript_path": "transcripts/EP721_transcript.txt",
      "summary_path": "episodes/EP721_summary.md",
      "json_path": "episodes/EP721_structured.json"
    }
  ],
  "pending_for_biweekly": ["EP718", "EP719", "EP720", "EP721"],
  "last_biweekly_report": "2026-11-26"
}
```
（注意：路徑統一存相對於 `DATA_DIR` 的相對路徑，確保本機測試與 Colab 掛載路徑完全相容。）

### `EpisodeAnalysis`（`src/schemas.py`）
- `summary_bullets: list[str]`（3～5 點單集核心結論）
- `macro_view: str`（總經、利率、資金面與大盤位階看法）
- `sentiment_shift: str`（講者自述持股水位或心態變化）
- `sector_themes: list[SectorTheme]`（產業主題、核心趨勢、關鍵瓶頸）
- `us_stock_mentions: list[USStockMention]`
  - `ticker: str`（美股或代表性 ETF 代碼）
  - `mention_type: Literal["direct", "supply_chain_proxy"]`
  - `stance: Literal["bullish", "neutral", "bearish", "cautious"]`
  - `thesis: str`
  - `catalysts_or_risks: str`
- `qa_highlights: list[str]`（QA 段落核心投資心法）

## 7. Claude Code 開發與 MCP 協作建議

- **Google Drive MCP（建議啟用）**：可用於在開發與除錯階段直接檢視 `GooayeAnalyst/data/state.json`、抽查轉錄逐字稿品質、審閱單集摘要與雙週報告，或在調整表單參數時同步更新 `runner.ipynb`。
- **Google Colab（維持手動觸發，不建議自動化）**：Colab T4 GPU 執行階段依賴瀏覽器連線與防自動化機制，維持「每週開啟 `runner.ipynb` 按一次 `Ctrl+F9`」是最穩定且零維護成本的運作方式。
- **程式碼品質要求**：
  - 使用 Python 3.10+ 型別註解（Type Hints）與 `logging` 模組輸出清楚進度。
  - 所有外部 API（RSS、`yfinance`、Gemini）均需具備基本重試（exponential backoff）與單筆失敗隔離。
  - 不將任何 API Key 或 Token 寫入程式碼或日誌中。
