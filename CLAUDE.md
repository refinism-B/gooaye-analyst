# CLAUDE.md — 股癌（Gooaye）Podcast 自動化分析與美股驗證系統開發規格書

本文件為 `gooaye-analyst` 專案的開發與協作規格書，供 Claude Code 在本機開發、測試、重構與除錯時作為唯一準則。
（v1，2026-12-12 由 Claude 依可行性評估修訂；原 Gemini 版本保留於 `docs/plan.v0-gemini.md`，差異見第 9 節。）

## 1. 專案目標與核心設計原則

針對台灣投資 Podcast「股癌（Gooaye）」（每週三、六固定更新，單集約 50～55 分鐘），建立一套**零維運（Zero-Ops）**半自動化分析流程：

1. **單集自動解析**：透過 SoundOn RSS 抓取新集數音檔，以 GPU 轉錄為台灣繁體中文逐字稿，再由 LLM 產出單集閱讀摘要與美股關聯結構化 JSON。
2. **雙週美股綜合驗證**：每累積滿 4 集（或手動強制觸發）時，結合 `yfinance` 量化數據與 LLM 聯網搜尋，驗證講者觀點合理性、市場定價位階（Priced-in 檢驗）與反方論點，產出結構化美股研究報告。

### 使用情境與品質底線
- 產出物供使用者本人**直接閱讀，作為投資決策的輔助參考**（非自動交易、不對外發佈）。
- 因此**可回查性優先於精簡**：必須保留完整逐字稿（含時間戳），報告中的關鍵論點要能回溯到「哪一集、約幾分幾秒」，讓使用者能回頭查證講者原話與數字。
- 報告是資訊整理，不是投資建議；雙週報告開頭固定一行免責聲明。
- 所有 LLM 產出（摘要、JSON 文字欄位、報告）一律使用**台灣繁體中文**；ticker、公司英文名、財務術語縮寫保留原文。

### 規模估計（Claude 判斷，供實作參考）
- 單集約 51 分鐘，逐字稿約 1.5～2 萬字，約 2～3 萬 token。雙週報告輸入 4～8 集，約 10～25 萬 token，在 Gemini 長上下文範圍內，**不做分段 map-reduce**。
- T4 + `turbo` float16 轉錄單集預估數分鐘，8 集約半小時內，遠低於 Colab 時限，`MAX_EPISODES_PER_RUN=8` 安全；每集完成即寫 state，中途斷線最多損失一集。首次實跑時記錄實際耗時回填此處。
- 無 `EP\d+` 編號的特別集照常處理（用 fallback 代碼），不另外過濾。

### 架構原則：薄型 Colab 啟動器 + 純 Python 模組
- **不做重型維運**：不使用 VPS、Cron、n8n 或外部資料庫。
- **程式碼與資料分離**：
  - 程式碼本體放於本機與 GitHub（由 Claude Code 開發維護）。
  - 執行與 GPU 轉錄由 Google Colab（T4 GPU）負責，透過 `runner.ipynb` 自動 `git pull` 至 Colab 本機暫存 `/content/gooaye-analyst` 後執行 `main.py`（**切勿將 Git Repo 放在 Google Drive FUSE 內**）。
  - 資料與報告全數歸檔於 Google Drive 的 `MyDrive/GooayeAnalyst/data/`。
- **觸發方式**：使用者每週開啟 `runner.ipynb` 按一次 `Ctrl+F9`。漏按不會漏集，下次執行由補跑邏輯補上（見階段 1）。

## 2. 方案比較（已決定：方案 A）

| 方案 | 轉錄方式 | 觸發 | 取捨 |
| :--- | :--- | :--- | :--- |
| **A（採用）** | Colab T4 + `faster-whisper` | 每週手動 | 免費；逐字稿品質最可控；沿用已建好的 Drive 架構。代價是要手動按。 |
| B | GitHub Actions 排程 + 雲端 Whisper API（如 Groq） | 全自動 | 多一把 API 金鑰與少量費用；音檔約 49MB 需切段；Drive 寫入需服務帳號；`runner.ipynb` 作廢。 |
| C | GitHub Actions + CPU `faster-whisper` | 全自動 | 免費但單集轉錄時間未知，可能逼近 runner 時限，需先實測。 |
| 不採用 | Gemini 直接吃音檔做摘要／轉錄 | — | 長音檔逐字轉錄易漏段、改寫成書面語或重複迴圈，不符「可回查原話」的需求。 |

選 A 的理由：符合既定的零維運手動觸發方針、Drive 架構已建、零成本。未來若嫌手動麻煩，只需把 `transcriber.py` 換成方案 B 的實作，其餘模組不動——因此 `transcriber.py` 對外只暴露「音檔路徑 → 帶時間戳的段落列表」這一個介面。

## 3. 目前專案進度

### 已完成（Google Drive 端，由 Gemini 建置，**Claude 尚未能直接檢視**）
- 已在 Google Drive 建立 `MyDrive/GooayeAnalyst/` 目錄架構：
  - `runner.ipynb`：薄型 Colab 啟動器，內建參數表單、GPU 檢查（`nvidia-smi`）、Drive 掛載、Secrets 讀取、GitHub 同步至 `/content/gooaye-analyst`、`main.py` 執行與進度總覽。
  - `data/state.json`：初始狀態檔（含 8 集初次抓取上限與 watermark 欄位）。
  - `data/transcripts/`、`data/episodes/`、`data/reports/` 空資料夾。
- **待辦**：開發環境目前沒有 Google Drive MCP。請使用者將 `runner.ipynb` 與 `state.json` 各複製一份到 repo 的 `colab/` 目錄，由 Claude 檢視並對齊本規格。此後 `colab/runner.ipynb` 是唯一正本，Drive 上的副本從 repo 更新。
- `runner.ipynb` 必須滿足的要求（檢視時逐條核對）：
  1. 依本文件第 5 節傳入全部環境變數。
  2. 執行 `main.py` 後（不論成功或失敗）呼叫 `drive.flush_and_unmount()`，確保寫入 Drive 的檔案確實同步，避免 Colab 斷線時遺失。
  3. GitHub repo `gooaye-analyst` 為**公開** repo（使用者 2026-12-12 決定），runner 直接 clone／pull，不需 token。因為公開，repo 內不得出現金鑰、`.env`、逐字稿或任何 `data/` 產出（`.gitignore` 排除 `.env`、`local_data/`）。

### 已驗證事實（2026-12-12）
- 官方 RSS：`https://feeds.soundon.fm/podcasts/954689a5-3096-43a4-a80b-7810b219cef3.xml`（HTTP 200，共 721 集）。
- `guid` 為 UUID 格式；近 60 集標題皆含 `EP\d+`（如 `EP721 | 🌵`）；單集長度約 3,000～3,300 秒。

### 待開發（GitHub Repo `gooaye-analyst` 端 — 本階段任務）
- [x] 初始化專案架構、`requirements.txt` 與 `.env.example`
- [x] 實作 `src/config.py`（讀取環境變數並相容本機開發與 Colab 執行）
- [x] 實作 `src/schemas.py`（Pydantic 結構化輸出與 `state.json` 模型）
- [x] 實作 `src/state_manager.py`（state 載入與原子寫入）
- [x] 實作 `src/rss_fetcher.py`（RSS 解析、8 集初次抓取 + watermark 補跑邏輯、MP3 暫存下載）
- [x] 實作 `src/transcriber.py`（`faster-whisper` GPU 轉錄 + `opencc` 繁中轉換 + 時間戳）
- [x] 實作 `src/llm.py`（Gemini 呼叫薄封裝：重試、結構化輸出、Search Grounding）
- [x] 實作 `src/episode_analyzer.py`（單集摘要與結構化 JSON 抽取）
- [x] 實作 `src/market_verifier.py`（`yfinance` 量化表 + LLM 聯網驗證雙週報告）
- [x] 實作 `main.py` 主調度器（支援 `DRY_RUN`、`FORCE_BIWEEKLY`、冪等寫入與錯誤隔離）
- [x] 補齊單元測試
- [ ] 完成本機單集端對端測試
- [x] 檢視並對齊 `colab/runner.ipynb`
- [x] 實作閱讀網站（`src/site_data.py`、`src/site_builder.py`、`apps_script/`）

## 4. 系統架構與目錄結構

### Google Drive 目錄結構（已建置完成）
```text
Google Drive / MyDrive / GooayeAnalyst /
├── runner.ipynb                 # 薄型 Colab 啟動器（正本在 repo colab/）
└── data/
    ├── state.json               # 進度與歷史錨點紀錄
    ├── transcripts/             # 完整繁中逐字稿（如 EP721_transcript.txt）
    ├── episodes/                # 單集產出（EP721_summary.md、EP721_structured.json）
    ├── reports/                 # 雙週美股驗證報告（如 2026-12-10_biweekly_report.md）與其現況評估（*_verdicts.json）
    └── site/index.html          # 閱讀網站（每次執行重建，由 Apps Script 顯示）
```

### GitHub Repo 目錄結構（待建置）
```text
gooaye-analyst/
├── CLAUDE.md                    # 本文件
├── requirements.txt             # Python 依賴套件
├── .env.example                 # 本機開發用環境變數範本
├── main.py                      # 流程總調度入口
├── colab/
│   └── runner.ipynb             # Colab 啟動器正本
├── apps_script/                 # 閱讀網站的 Google 網頁應用程式（部署步驟見其 README.md）
├── src/
│   ├── __init__.py
│   ├── config.py                # 環境變數、RSS URL、模型名稱與路徑設定
│   ├── schemas.py               # Pydantic 資料結構（State、EpisodeAnalysis）
│   ├── state_manager.py         # state.json 載入與原子寫入（temp -> os.replace）
│   ├── rss_fetcher.py           # SoundOn RSS 解析、watermark 篩選與 MP3 下載
│   ├── transcriber.py           # faster-whisper GPU 轉錄 + OpenCC 繁中轉換
│   ├── llm.py                   # Gemini 呼叫薄封裝（重試、結構化輸出、Grounding）
│   ├── episode_analyzer.py      # 階段 3：單集摘要與結構化抽取
│   ├── market_verifier.py       # 階段 4：yfinance 量化數據 + 雙週聯網驗證報告
│   ├── site_data.py             # 階段 5：讀檔並計算標的變化標記
│   ├── site_builder.py          # 階段 5：產生單一 HTML 檔
│   └── site_template.html       # 階段 5：版型（CSS、切頁與深淺色 JS）
└── tests/
    ├── test_rss_watermark.py    # 初次 8 集、後續補跑、watermark 那集失敗可重跑
    ├── test_schemas.py          # ticker 驗證與狀態檔相容性
    └── test_state_manager.py    # 原子寫入、冪等跳過
```

## 5. 與 `runner.ipynb` 的環境變數契約

`runner.ipynb` 在呼叫 `python -u main.py` 前設定以下環境變數，`src/config.py` 必須完整支援（並在本機執行時提供 `.env` fallback，用 `python-dotenv`）：

| 環境變數 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | （必填，`DRY_RUN` 時可缺） | Gemini API 金鑰（Colab Secrets 注入） |
| `DATA_DIR` | `./local_data` | 資料根目錄（Colab 端傳入 `/content/drive/MyDrive/GooayeAnalyst/data`） |
| `INITIAL_BACKFILL_LIMIT` | `8` | 初次執行時最多往回抓取的集數（約一個月），更舊集數永久捨棄 |
| `MAX_EPISODES_PER_RUN` | `8` | 單次執行最多處理集數上限（防呆，避免 GPU 超時） |
| `WHISPER_MODEL` | `turbo` | `faster-whisper`（≥ 1.1）模型名稱：`turbo`（即 large-v3-turbo）或 `large-v3` |
| `EPISODE_MODEL` | `gemini-4-hydrogen` | 階段 3 單集分析用的 Gemini 模型 ID |
| `VERIFIER_MODEL` | 見下方說明 | 階段 4 雙週報告用的 Gemini 模型 ID（Flash 級，需支援 Google Search Grounding；免費層不支援 Grounding，會降級為不聯網） |
| `FORCE_BIWEEKLY` | `false` | 為 `true` 時即使 `pending_for_biweekly` 未滿 4 集也強制產出雙週報告 |
| `DRY_RUN` | `false` | 為 `true` 時僅解析 RSS 並列印預計處理／補跑清單，不下載音檔、不呼叫 GPU 與 LLM、不寫 state |

**模型 ID 預設值**：單集分析固定預設 `gemini-4-hydrogen`（`config.py` 的 `DEFAULT_EPISODE_MODEL`；使用者 2026-12-17 決定試用）。Gemini 4 起名稱不含 flash，自動選擇挑不到。`VERIFIER_MODEL` 留空時執行期以 `client.models.list()` 自動挑最新穩定版 Flash，失敗才用 `config.py` 的 `FALLBACK_MODEL`。雙週報告原定 Pro 級，但 Gemini 已無穩定版 Pro（2026-12-15 查官方文件），故同用 Flash；要用旗艦模型就填 `VERIFIER_MODEL`。不傳 `temperature` 等取樣參數（官方已淘汰，未來模型會回 400）。

## 6. 四階段流程與必守工程規範

### 階段 1：SoundOn RSS 抓取與歷史錨點（`rss_fetcher.py`）
- **節目來源**：使用第 3 節已驗證的 RSS URL，寫入 `config.py` 常數。以 `feedparser` 解析，下載音檔取 `enclosure` URL。
- **時間欄位**：`published_at` 一律存成含時區的 ISO 8601 字串（UTC，如 `2026-12-09T07:40:50+00:00`），比較時轉 `datetime`。
- **初次執行規則（嚴格往回只抓 8 集）**：
  - 判斷條件：`state.watermark_guid is None and state.watermark_published_at is None and len(state.processed_episodes) == 0`。
  - 取 RSS 最新的 `INITIAL_BACKFILL_LIMIT`（預設 8）集，**按時間由舊到新排序**準備處理。
  - 將這 8 集當中**最舊那一集**的 `guid` 與 `published_at` 寫入 `watermark_guid` 與 `watermark_published_at`，作為永久歷史下限；更舊的集數一律捨棄。watermark 在**開始處理前**就寫入 state，確保第一輪中途失敗時下限仍然固定。
- **後續執行規則（有限度自動補跑）**：
  - 候選集合 = RSS 中 `published_at >= watermark_published_at` 的所有集數（**含 watermark 那一集本身**，以免它在初次執行失敗後永遠不被重跑）。早於 watermark 的一律忽略，絕不無限往前回溯。
  - 過濾掉 `guid` 已存在於 `processed_episodes` 的集數，其餘即為本輪待補跑清單，由舊到新排序後取前 `MAX_EPISODES_PER_RUN` 集處理。
- **集數代碼解析防呆**：以正則擷取標題中的 `EP\d+`；若匹配失敗，fallback 為 `{YYYYMMDD}_{guid[:8]}`，確保檔名合法不衝突。
- **音檔暫存**：MP3 下載至 `/tmp/`，單集轉錄完成後在 `finally` 區塊立即刪除，不佔用 Google Drive 空間。

### 階段 2：GPU 轉錄與繁中轉換（`transcriber.py`）
- 使用 `faster-whisper` 載入 `WHISPER_MODEL`（`device="cuda"`、`compute_type="float16"`；本機無 GPU 時 fallback `device="cpu"`、`compute_type="int8"`）。
- **轉錄防幻覺參數**：
  - `language="zh"`（避免片頭英文或音樂導致語種誤判）
  - `vad_filter=True`（過濾靜音）
  - `condition_on_previous_text=False`（避免長音檔重複跳針）
  - `initial_prompt`：以**繁體中文**撰寫（同時引導輸出偏向繁體），注入台灣財經、半導體供應鏈與美股常見術語（如「股癌、台積電、CoWoS、法說會、毛利率、輝達、博通、美光、FOMC、CPI、PCE、AI 伺服器、GB200、ASIC」）。
- **時間戳**：逐字稿每個 segment 一行，格式 `[mm:ss] 文字`（超過一小時用 `[h:mm:ss]`），供使用者回查與階段 3、4 引用。
- **冪等**：若 `{DATA_DIR}/transcripts/{episode_code}_transcript.txt` 已存在，跳過下載與轉錄直接沿用（LLM 階段失敗後重跑時不必重燒 GPU）。逐字稿以「先寫暫存檔再 `os.replace`」寫入，避免半截檔被誤當成完成。
- **記憶體管理**：單次執行若需轉錄多集，只初始化一次 `WhisperModel`（且只在確實有集數要轉錄時才載入）；全部轉錄完成後 `del model` 並呼叫 `gc.collect()`。（`faster-whisper` 底層是 CTranslate2，不需要 `torch.cuda.empty_cache()`，也不需把 `torch` 列入依賴。）
- **繁中統一**：使用 `opencc`（`s2tw`，只轉字不換詞；`s2twp` 會把「設備」改成「裝置」，無法回查原話）將逐字稿轉為台灣繁體中文，存檔至 `{DATA_DIR}/transcripts/{episode_code}_transcript.txt`。
- **已知陷阱**：Colab 若出現 `libcudnn` 相關錯誤，通常是 CTranslate2 與 Colab 的 CUDA／cuDNN 版本不相容，先比對版本，不要改轉錄邏輯。

### 階段 3：單集摘要與結構化抽取（`episode_analyzer.py`）
- 透過 `google-genai` SDK 呼叫 `EPISODE_MODEL`，以 Pydantic 模型 `EpisodeAnalysis` 作為 `response_schema` 啟用 Structured Outputs。輸入為該集完整逐字稿（含時間戳）。
- **Prompt 防呆要求**：
  - 明確指示**忽略開頭與中段的贊助業配內容**（如 VPN、保健食品、生活用品），不得將業配品牌納入產業或股票標的。
  - 先進行同音錯字語意還原（如「灰達 → 輝達 / NVDA」）；只還原，不延伸。
  - **嚴格區分「產業」與「具體標的」**：`us_stock_mentions` 只列講者親口點名的美股／ETF（有美國 ADR 的公司用 ADR 代碼）。只談產業時不得自行補上代表個股，看法仍完整保留在 `sector_themes`；只談單一公司時不得擴大成整個族群。雙週報告同此原則。
  - 每筆 `us_stock_mentions` 與 `sector_themes` 附上逐字稿中的大約時間點（`timestamp` 欄位，如 `"23:15"`），供回查。
- **Ticker 驗證**：所有 `us_stock_mentions[].ticker` 必須通過正規化驗證：轉大寫、去空白，符合 `^[A-Z]{1,5}([.-][A-Z]{1,2})?$`（如 `NVDA`、`BRK.B`、`BF-B`），排除台股 4 碼數字代碼。不合法的項目**丟棄並記 warning**，不讓整集失敗。
- **摘要 Markdown**：`{episode_code}_summary.md` 由 `EpisodeAnalysis` 以固定模板渲染（不另外呼叫 LLM），開頭含集數、標題、發布日期。
- **冪等性與原子寫入**：每完成 1 集，依序寫出 `{episode_code}_structured.json`、`{episode_code}_summary.md`（皆為暫存檔 + `os.replace`），兩者都成功後才把該集加入 `processed_episodes` 與 `pending_for_biweekly`，並以原子寫入更新 `state.json`。

### 階段 4：雙週美股驗證報告（`market_verifier.py`）
- **觸發條件**：本輪所有新集數處理完畢後，若 `len(state.pending_for_biweekly) >= 4` 或 `FORCE_BIWEEKLY=true`（且 pending 至少 1 集），即以目前所有 pending 集數（即使一次補跑超過 4 集也合併涵蓋）產出一份綜合報告，成功寫入檔案後再清空 `pending_for_biweekly` 並更新 `last_biweekly_report`。報告失敗時 pending 保留，下次執行自動重試。
- **硬數據層（`yfinance`）**：
  - 彙整 pending 集數中所有不重複美股／ETF 代碼；若超過 20 檔，依「提及集數」降冪、再依「立場明確度」（bullish/bearish 優先於 neutral/cautious）排序取前 20 檔做深度驗證，其餘列為觀察附錄。
  - 取得最新收盤價、近 2 週與 3 個月漲跌幅、距 52 週高點回檔幅度、Forward P/E、市值、下次財報日。價格類欄位優先用一次 `yf.download()` 批次抓取歷史價格自行計算，減少請求數。
  - **容錯**：ETF 無 `forwardPE` 或財報日時填 `N/A`；單一 ticker 失敗僅記 warning。Colab 共用 IP 常被 Yahoo 限流，請求需 exponential backoff；**即使 yfinance 全部失敗，報告仍要產出**，量化表標示「數據暫缺」並在 prompt 中告知模型。
- **推理與聯網層（Gemini + Google Search Grounding）**：
  - 使用 `VERIFIER_MODEL` 開啟 Google Search Grounding，輸入「pending 集數完整逐字稿 + 各集 `EpisodeAnalysis` JSON + 量化數據表」，輸出 Markdown 報告至 `{DATA_DIR}/reports/{YYYY-MM-DD}_biweekly_report.md`（同日已存在則加 `_2` 後綴，不覆蓋）。Grounding 與 Structured Outputs 不併用，此階段只要 Markdown。
  - 若 Grounding 因額度或方案限制失敗（429 或權限錯誤），降級為不聯網生成，並在報告開頭標註「本期未使用聯網驗證」。
  - 報告開頭：涵蓋集數範圍、產出日期、免責聲明一行。報告固定包含四章節：
    1. 跨週主軸與觀點演變（精簡條列，一事一句附出處）
    2. 美股標的量化儀表板（直接嵌入 `yfinance` 實測數據表，由程式產生，不由 LLM 重寫數字）
    3. 核心論點合理性檢核（精簡條列，每檔固定四行：講者觀點、基本面佐證、是否已充分定價 Priced-in、最大反方論點 Bear Case）
    4. 潛在布局與觀察清單（分三組：邏輯成立且位階合理 / 邏輯成立但短線漲多 / 風險升高或出現反證；使用者最重視的章節，維持完整不精簡）
  - 2026-12-18 使用者決定：第一、三章精簡條列以縮短閱讀時間與 output token，第四章維持完整。
  - 第 3、4 章的每個論點標註出處（如 `EP719 23:15`）；聯網查到的外部資訊附來源連結（取自 grounding metadata）。
- **現況評估抽取**（2026-12-21 使用者決定）：每輪若最新報告沒有 `{報告 stem}_verdicts.json`，就以 `VERIFIER_MODEL` 用 Structured Outputs 只讀第四章，把每檔歸入 `reasonable`／`overextended`／`risk` 三組並附一句理由（`market_verifier.extract_verdicts`）。失敗只記 log、不算本輪失敗，下輪重試。

### 階段 5：閱讀網站（`site_builder.py`）
- 每次執行最後重建 `site/index.html`（`DRY_RUN` 除外，無新集數也重建）；失敗只回傳 1 並保留舊網頁，不影響 state。
- 標的旁的「看多／謹慎」是講者立場；「位階合理／短線漲多／風險升高」是現況評估，取自最新有 JSON 的報告。
- 網站**不放逐字稿**，只能本人存取；LLM 與 RSS 文字一律跳脫，不載入外部資源。真實網址與資料夾 ID 不得進 repo。
- 設計與變化標記規則見 `docs/superpowers/specs/2026-12-20-report-site-design.md`，部署見 `apps_script/README.md`。

## 7. 核心資料結構規格

### `state.json`（已初始化於 Google Drive）
```json
{
  "schema_version": 1,
  "initial_backfill_limit": 8,
  "watermark_guid": null,
  "watermark_published_at": null,
  "processed_episodes": [
    {
      "guid": "840da0e7-17d5-4437-a7f4-fbd900c181a7",
      "episode_code": "EP721",
      "title": "EP721 | 🌵",
      "published_at": "2026-12-09T07:40:50+00:00",
      "transcript_path": "transcripts/EP721_transcript.txt",
      "summary_path": "episodes/EP721_summary.md",
      "json_path": "episodes/EP721_structured.json"
    }
  ],
  "pending_for_biweekly": ["EP718", "EP719", "EP720", "EP721"],
  "last_biweekly_report": "2026-11-26"
}
```
- 上例為**運行一段時間後**的示意，不是初始內容。初始檔應為 `watermark_*` 皆 `null`、`processed_episodes` 與 `pending_for_biweekly` 皆空、`last_biweekly_report` 為 `null`；實際檔案以使用者複製進 `colab/` 的版本核對。
- `pending_for_biweekly` 存 `episode_code`。EP 編號本身唯一，fallback 代碼含 `guid[:8]`，不會衝突。
- 路徑統一存相對於 `DATA_DIR` 的相對路徑，確保本機測試與 Colab 掛載路徑完全相容。
- 載入時須相容 Gemini 已建立的初始檔（欄位缺漏時套用預設值；`published_at` 若只有日期也要能解析）。

### `EpisodeAnalysis`（`src/schemas.py`）
- `summary_bullets: list[str]`（3～5 點單集核心結論）
- `macro_view: str`（總經、利率、資金面與大盤位階看法）
- `sentiment_shift: list[str]`（條列講者自述持股水位或心態變化；舊版單段文字載入時自動包成一條）
- `sector_themes: list[SectorTheme]`（`theme`、`trend`、`bottleneck`、`timestamp`）
- `us_stock_mentions: list[USStockMention]`
  - `ticker: str`（講者點名的美股或 ETF 代碼，經第 6 節規則驗證）
  - `stance: Literal["bullish", "neutral", "bearish", "cautious"]`
  - `thesis: str`
  - `catalysts_or_risks: str`
  - `timestamp: str`（逐字稿中的大約時間點）
- `qa_highlights: list[str]`（QA 段落核心投資心法）

## 8. Claude Code 開發與協作建議

- **Google Drive MCP（建議啟用）**：可用於直接檢視 `GooayeAnalyst/data/state.json`、抽查逐字稿品質、審閱摘要與報告。目前未啟用，改由使用者把檔案複製進 repo。
- **Google Colab（維持手動觸發）**：Colab T4 GPU 執行階段依賴瀏覽器連線與防自動化機制，維持「每週開啟 `runner.ipynb` 按一次 `Ctrl+F9`」。
- **程式碼品質要求**：
  - 使用 Python 3.10+ 型別註解（Type Hints）與 `logging` 模組輸出清楚進度。
  - 所有外部 API（RSS、音檔下載、`yfinance`、Gemini）均需具備基本重試（exponential backoff，最多 3 次；例外：Gemini 回 429／503 限流時改用長退避，起始 15 秒、最多 5 次，見 `src/llm.py` 的 `_SLOW`）與單筆失敗隔離：單集失敗記 error 後繼續下一集，不寫入 `processed_episodes`，下次自動重跑。
  - 不將任何 API Key 或 Token 寫入程式碼或日誌中。
- **測試**：`pytest`。單元測試不得呼叫真實 GPU、LLM、網路；RSS 用存下來的 XML fixture，LLM 與 yfinance 用 mock。本機端對端測試以 `DRY_RUN=true` 加單集實跑（CPU 轉錄可接受較慢）。

### 常用命令
```bash
uv venv .venv && uv pip install -r requirements.txt -r requirements-dev.txt   # 建 venv 並裝依賴（本機 Python 3.13）
.venv/bin/pytest -q                                                          # 單元測試（不連網、不需 GPU／金鑰）
DRY_RUN=true DATA_DIR=$(mktemp -d) .venv/bin/python main.py                  # 只解析 RSS 並列印預計處理清單
cp .env.example .env                                                         # 本機實跑：填 GEMINI_API_KEY 後 .venv/bin/python -u main.py
```

## 9. v1 修訂紀錄（相對 Gemini 原版）

1. 補跑候選集合改為**包含** watermark 那一集；watermark 在處理前就寫入。原版「遇到 watermark 立即停止」會讓初次最舊那集失敗後永遠不重跑。
2. `runner.ipynb` 結尾必須 `drive.flush_and_unmount()`；runner 正本納入 repo `colab/`。
3. 模型 ID 改為環境變數 `EPISODE_MODEL`／`VERIFIER_MODEL`，預設值實作時以 `models.list()` 確認；移除來源不明的 `dropbox-dash/...` Whisper 模型 ID。
4. `llm_client.py` 多供應商切換（`VERIFIER_PROVIDER`）刪除，改為單一 `llm.py` 薄封裝。日後真要切換再加。
5. 逐字稿加時間戳，結構化 JSON 與報告論點附出處時間點，滿足「可回查」需求。
6. 逐字稿存在即跳過轉錄（階段級冪等），LLM 失敗重跑不重燒 GPU。
7. yfinance 限流降級：全失敗仍出報告；Grounding 不可用時降級為不聯網並標註。
8. 移除 `torch.cuda.empty_cache()`（CTranslate2 不用 torch）；`published_at` 改為完整 ISO 時間。
9. 新增方案比較（第 2 節）與使用情境（第 1 節）。
