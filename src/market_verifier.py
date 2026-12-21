"""階段 4：yfinance 量化數據 + Gemini 聯網驗證的雙週美股報告。yfinance 於函式內延遲 import。"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from .config import BIWEEKLY_THRESHOLD, MAX_TICKERS_DEEP, Config
from .llm import GroundingUnavailable
from .schemas import EpisodeAnalysis, ReportVerdicts, State, normalize_ticker
from .site_data import extract_watchlist, verdicts_path
from .state_manager import atomic_write_text
from .utils import with_retry

log = logging.getLogger(__name__)

DISCLAIMER = "> 免責聲明：本報告為資訊整理，非投資建議；投資決策請自行判斷並承擔風險。"
QUANT_PLACEHOLDER = "<!--QUANT_TABLE-->"
REQUIRED_HEADING = "## 一"
STANCE_RANK = {"bullish": 0, "bearish": 0, "neutral": 1, "cautious": 1}
NA = "N/A"
TAIPEI = timezone(timedelta(hours=8))


def today_taipei() -> date:
    return datetime.now(TAIPEI).date()


def should_run_biweekly(pending: int, force: bool) -> bool:
    return pending >= BIWEEKLY_THRESHOLD or (force and pending >= 1)


def report_path(reports_dir: Path, day: date) -> Path:
    """{YYYY-MM-DD}_biweekly_report.md；同日已存在則 _2、_3…，不覆蓋。"""
    p = reports_dir / f"{day:%Y-%m-%d}_biweekly_report.md"
    n = 2
    while p.exists():
        p = reports_dir / f"{day:%Y-%m-%d}_biweekly_report_{n}.md"
        n += 1
    return p


# ---------- ticker 彙整 ----------

def collect_tickers(analyses: dict[str, EpisodeAnalysis]) -> tuple[list[str], list[str]]:
    """依提及集數降冪、立場明確度（bullish/bearish 優先）排序；前 MAX_TICKERS_DEEP 檔深度驗證，其餘為觀察附錄。"""
    eps: dict[str, set[str]] = {}
    rank: dict[str, int] = {}
    for code, a in analyses.items():
        for m in a.us_stock_mentions:
            eps.setdefault(m.ticker, set()).add(code)
            rank[m.ticker] = min(rank.get(m.ticker, 9), STANCE_RANK[m.stance])
    order = sorted(eps, key=lambda t: (-len(eps[t]), rank[t], t))
    return order[:MAX_TICKERS_DEEP], order[MAX_TICKERS_DEEP:]


# ---------- 量化數據 ----------

@dataclass
class MarketRow:
    ticker: str
    price: float | None = None
    chg_2w: float | None = None
    chg_3m: float | None = None
    drawdown: float | None = None  # 距 52 週高點，<= 0
    forward_pe: float | None = None
    market_cap: float | None = None
    next_earnings: str | None = None


def compute_price_metrics(close) -> dict[str, float | None]:
    """close：以時間為 index 的收盤價 pandas Series。"""
    close = close.dropna()
    if close.empty:
        return {}
    last_dt, last = close.index[-1], float(close.iloc[-1])

    def chg(days: int) -> float | None:
        base = close[close.index <= last_dt - timedelta(days=days)]
        return (last / float(base.iloc[-1]) - 1) * 100 if len(base) else None

    year = close[close.index >= last_dt - timedelta(days=365)]
    return {
        "price": last,
        "chg_2w": chg(14),
        "chg_3m": chg(91),
        "drawdown": (last / float(year.max()) - 1) * 100,
    }


def fetch_market_data(tickers: list[str]) -> dict[str, MarketRow]:
    """批次抓價格 + 逐檔補基本面；任何失敗只記 warning，全失敗回傳 {}。"""
    if not tickers:
        return {}
    try:
        import yfinance as yf  # 延遲 import
    except Exception as e:  # noqa: BLE001
        log.warning("yfinance 無法載入：%s", e)
        return {}

    rows: dict[str, MarketRow] = {}
    ysym = {t: t.replace(".", "-") for t in tickers}  # Yahoo 用 BRK-B，不是 BRK.B

    def _download():
        d = yf.download(list(ysym.values()), period="1y", auto_adjust=True, group_by="ticker", progress=False, threads=False)
        if d is None or d.empty:  # 被限流時常回空表而不拋錯，丟出去讓退避重試接手
            raise RuntimeError("yfinance 回傳空 DataFrame（可能被限流）")
        return d

    try:
        df = with_retry(_download, "yfinance 批次下載", base_delay=5)
    except Exception as e:  # noqa: BLE001
        log.warning("yfinance 批次下載失敗，量化表標示數據暫缺：%s", e)
        return {}
    for t in tickers:
        try:
            try:
                close = df[ysym[t]]["Close"]
            except KeyError:  # 單檔時欄位可能沒有 ticker 這一層
                close = df["Close"]
            if hasattr(close, "columns"):  # 單檔時新版 yfinance 仍可能是 MultiIndex 欄位
                close = close.iloc[:, 0]
            m = compute_price_metrics(close)
            if m:
                rows[t] = MarketRow(ticker=t, **m)
        except Exception as e:  # noqa: BLE001
            log.warning("%s 價格資料處理失敗：%s", t, e)
    for t, row in rows.items():
        _fill_fundamentals(yf, row, ysym[t])
    return rows


def _num(x) -> float | None:
    """只收有限數值；yfinance 可能給 "Infinity"、NaN 等。"""
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def _fill_fundamentals(yf, row: MarketRow, symbol: str) -> None:
    try:
        tk = yf.Ticker(symbol)
        info = with_retry(lambda: tk.info, f"{row.ticker} info", base_delay=3)
        row.forward_pe = _num(info.get("forwardPE"))
        row.market_cap = _num(info.get("marketCap"))
        dates = (tk.calendar or {}).get("Earnings Date") or []
        if dates:
            row.next_earnings = str(dates[0])
    except Exception as e:  # noqa: BLE001 - ETF 常無這些欄位
        log.warning("%s 基本面資料取得失敗：%s", row.ticker, e)


def _fmt(v, kind: str) -> str:
    if _num(v) is None:
        return NA
    if kind == "pct":
        return f"{v:+.1f}%"
    if kind == "cap":
        return f"{v / 1e9:,.1f}B"
    return f"{v:,.2f}"


def render_quant_table(tickers: list[str], rows: dict[str, MarketRow], appendix: list[str]) -> str:
    head = "| 代碼 | 收盤價 | 近2週 | 近3個月 | 距52週高點 | Forward P/E | 市值 | 下次財報日 |\n|---|---|---|---|---|---|---|---|"
    if not rows:
        out = [f"**數據暫缺**：本期 yfinance 未取得任何量化數據。\n\n深度驗證標的：{', '.join(tickers) or '（無）'}"]
    else:
        body = []
        for t in tickers:
            r = rows.get(t)
            if r is None:
                body.append(f"| {t} | 數據暫缺 | | | | | | |")
                continue
            body.append(
                f"| {t} | {_fmt(r.price, 'n')} | {_fmt(r.chg_2w, 'pct')} | {_fmt(r.chg_3m, 'pct')} | "
                f"{_fmt(r.drawdown, 'pct')} | {_fmt(r.forward_pe, 'n')} | {_fmt(r.market_cap, 'cap')} | "
                f"{r.next_earnings or NA} |"
            )
        out = [head, *body]
    if appendix:
        out.append(f"\n觀察附錄（未做量化驗證）：{', '.join(appendix)}")
    return "\n".join(out)


# ---------- 報告 ----------

SYSTEM_PROMPT = """你是台灣美股研究助理，替使用者驗證 Podcast「股癌」的投資觀點，供本人閱讀作為決策輔助（非投資建議）。
規則：
1. 全部使用台灣繁體中文；ticker、公司英文名、財務術語縮寫保留原文。
2. 輸出 Markdown，且僅輸出以下章節，標題與順序固定：
   ## 一、跨週主軸與觀點演變（精簡條列，分「部位與大盤」「選股主軸」「產業與供應鏈」三個小標；每點一句話、約 80 字內，只寫轉折與關鍵數字並附出處，不寫推導過程）
   ## 二、美股標的量化儀表板（此章只寫標題與下一行單獨一行的 <!--QUANT_TABLE-->，數據表由程式嵌入，你不得自行撰寫或改寫任何數字表格）
   ## 三、核心論點合理性檢核（精簡條列：每檔或每組標的一個小標，下面固定四行，每行一句話：講者觀點、基本面佐證、是否已充分定價 Priced-in、最大反方論點 Bear Case；量化表已有的數字只引用支撐判斷的 1～2 個，不逐一重抄）
   ## 四、潛在布局與觀察清單（分三組：邏輯成立且位階合理／邏輯成立但短線漲多／風險升高或出現反證；這是使用者最重視的章節，維持完整：每檔寫清楚依據、關鍵數據與講者立場，不受前兩章精簡要求限制）
3. 第三、四章每個論點都必須標註出處，格式如 `EP719 23:15`（集數＋逐字稿時間點），讓使用者能回查原話。
4. 引用聯網查到的外部資訊時，在該句後以括號標註來源媒體與網域，如「（Reuters，reuters.com）」，讓使用者能對照文末「聯網來源」清單；量化判斷只能引用提供的量化數據表，不得捏造數字。
5. 區分「講者說的」與「你查證到的」。
6. 使用者主要參與美股市場：第三、四章的標的以美股與美國上市 ETF 為限。產業資訊則不分市場，台灣、日本、中國等供應鏈的供需、價格、訂單與政策變化都要以一事一句的條列保留在第一章，並用來佐證第三章的論點。
7. 嚴格區分「具體標的」與「產業」：講者點名的標的以各集 JSON 的 us_stock_mentions 為準。講者只談產業時，以產業名稱列出，不得自行補上代表個股；講者只談單一公司時，不得擴大成整個族群的看法。"""


def build_report_prompt(
    transcripts: dict[str, str], analyses: dict[str, EpisodeAnalysis], table_md: str, data_missing: bool, grounded: bool
) -> str:
    parts = ["請依系統指示產出雙週美股驗證報告。\n"]
    if data_missing:
        parts.append("【注意】本期 yfinance 量化數據全部取得失敗（數據暫缺）；請勿自行編造價格或估值數字，改以聯網資訊與逐字稿論點為主，並在第三章註明量化佐證不足。\n")
    if not grounded:
        parts.append("【注意】本期未啟用聯網搜尋，僅能依逐字稿與量化表判斷，請勿假裝查證過外部資訊。\n")
    parts.append("=== 量化數據表（程式產生）===\n" + table_md + "\n")
    for code in transcripts:
        parts.append(f"=== {code} 單集結構化分析 JSON ===\n{analyses[code].model_dump_json(indent=1)}\n")
    for code, text in transcripts.items():
        parts.append(f"=== {code} 完整逐字稿 ===\n{text}\n")
    return "\n".join(parts)


REDIRECT_HOST = "vertexaisearch.cloud.google.com"


def resolve_source_url(uri: str, head=None) -> str:
    """Grounding 給的是有時效的 Google 轉址；寫檔前取一次 Location 換成真實網址，失敗就保留原 uri。"""
    if urlparse(uri).hostname != REDIRECT_HOST:
        return uri
    try:
        import requests

        r = (head or requests.head)(uri, allow_redirects=False, timeout=10)
        loc = r.headers.get("Location", "")
        return loc if 300 <= r.status_code < 400 and loc.startswith(("http://", "https://")) else uri
    except Exception as e:  # noqa: BLE001 - 解析失敗不影響報告
        log.warning("來源轉址解析失敗，保留原連結：%s", e)
        return uri


def _md_text(s: str) -> str:
    """連結文字跳脫 Markdown 特殊字元，避免來源標題含 [ ] 時連結錯亂。"""
    return "".join("\\" + ch if ch in "\\[]*_`<>" else ch for ch in s)


def assemble_report(header: str, body: str, table_md: str, sources: list[tuple[str, str]]) -> str:
    if QUANT_PLACEHOLDER in body:
        body = body.replace(QUANT_PLACEHOLDER, table_md)
    else:  # 模型漏掉占位符：把表插在第三章前，沒有第三章就接在最後
        idx = body.find("## 三")
        block = f"\n\n{table_md}\n\n"
        body = body + block if idx < 0 else body[:idx] + table_md + "\n\n" + body[idx:]
    out = header + "\n" + body.strip() + "\n"
    if sources:
        out += "\n## 聯網來源\n" + "\n".join(f"- [{_md_text(t)}](<{u}>)" for t, u in sources) + "\n"
    return out


def _load_pending(cfg: Config, state: State) -> tuple[dict[str, str], dict[str, EpisodeAnalysis]]:
    """讀 pending 各集逐字稿與結構化 JSON；紀錄或檔案缺失／損毀者略過並 warning。"""
    by_code = {p.episode_code: p for p in state.processed_episodes}
    transcripts: dict[str, str] = {}
    analyses: dict[str, EpisodeAnalysis] = {}
    # pending 是處理順序（重跑的舊集會排到後面），改依發布時間排；published_at 已正規化為 UTC ISO，字串排序即時間排序
    for c in sorted(state.pending_for_biweekly, key=lambda c: by_code[c].published_at if c in by_code else ""):
        p = by_code.get(c)
        if p is None:
            log.warning("pending 的 %s 在 processed_episodes 找不到紀錄，略過", c)
            continue
        try:
            t = (cfg.data_dir / p.transcript_path).read_text(encoding="utf-8")
            a = EpisodeAnalysis.model_validate_json((cfg.data_dir / p.json_path).read_text(encoding="utf-8"))
        # 只略過確定缺檔或損毀者；其他 OSError（如 Drive FUSE 暫時讀取失敗）往上拋，
        # 讓整份報告失敗、pending 保留，避免該集被靜默剔除後永遠不進報告。
        except (FileNotFoundError, IsADirectoryError, ValueError) as e:  # 路徑空白即目錄；ValidationError 為 ValueError 子類
            log.warning("pending 的 %s 檔案缺失或損毀（%s），略過", c, e)
            continue
        transcripts[c], analyses[c] = t, a
    return transcripts, analyses


def run_biweekly_report(
    cfg: Config, client, model: str, state: State, fetch=fetch_market_data,
    sleep=time.sleep, grounding_429_wait: float = 60,
) -> Path | None:
    """以 state.pending_for_biweekly 可用的集數產出報告並寫檔，回傳路徑。
    成功時不改 state（由呼叫端清空 pending、更新 last_biweekly_report）。
    若 pending 全部失效（無紀錄或檔案缺失）：不產報告，就地把失效 code 從 pending 剔除並回傳 None。"""
    transcripts, analyses = _load_pending(cfg, state)
    codes = list(transcripts)
    if not codes:
        log.warning("pending %s 全部失效，不產報告並從 pending 剔除", state.pending_for_biweekly)
        state.pending_for_biweekly = []
        return None

    tickers, appendix = collect_tickers(analyses)
    try:
        rows = fetch(tickers)
    except Exception as e:  # noqa: BLE001
        log.warning("取得市場數據失敗，仍產出報告：%s", e)
        rows = {}
    table_md = render_quant_table(tickers, rows, appendix)

    def _prompt(grounded: bool) -> str:
        return build_report_prompt(transcripts, analyses, table_md, not rows, grounded)

    grounded = True
    try:
        try:
            res = client.generate_grounded(model, _prompt(True), SYSTEM_PROMPT)
        except GroundingUnavailable as e:
            if e.code != 429:
                raise
            log.warning("Grounding 429，%.0f 秒後重試一次", grounding_429_wait)
            sleep(grounding_429_wait)
            res = client.generate_grounded(model, _prompt(True), SYSTEM_PROMPT)
        body, sources = res.text, [(t, resolve_source_url(u)) for t, u in res.sources]
    except GroundingUnavailable as e:  # 再次 429 或 403／權限
        log.warning("Grounding 不可用（%s），降級為不聯網生成", e)
        grounded, sources = False, []
        body = client.generate_text(model, _prompt(False), SYSTEM_PROMPT)

    if not body or REQUIRED_HEADING not in body:  # 空殼或被截斷：拋錯讓 pending 保留、下次重試
        raise ValueError("Gemini 回傳的報告為空或缺少章節（可能被截斷），不寫檔")

    today = today_taipei()
    first, last = codes[0], codes[-1]
    header = ["# 股癌雙週美股驗證報告", "", f"- 涵蓋集數：{first} ～ {last}（共 {len(codes)} 集：{', '.join(codes)}）", f"- 產出日期：{today:%Y-%m-%d}"]
    if not grounded:
        header.append("- **本期未使用聯網驗證**（Grounding 額度或權限不可用）")
    header += ["", DISCLAIMER]
    text = assemble_report("\n".join(header), body, table_md, sources)

    path = report_path(cfg.reports_dir, today)
    atomic_write_text(path, text)
    log.info("雙週報告已寫入：%s", path)
    return path


VERDICT_SYSTEM = """你會收到一份雙週美股報告的「四、潛在布局與觀察清單」章節原文。請把章節中點名的每一檔美股或美國上市 ETF 依它所在的小標分組：
- reasonable：邏輯成立且位階合理
- overextended：邏輯成立但短線漲多
- risk：風險升高或出現反證
規則：
1. 只依提供的原文分組，不新增、不修改判斷；原文沒列的標的不要列。
2. 同一行或同一格列了多檔（如「NVDA 與 TSM」），拆成各自一筆。
3. 有美國 ADR 的公司用 ADR 代碼；台股等非美國代碼不要列。
4. reason 用一句台灣繁體中文，取自原文對該檔的依據。"""


def extract_verdicts(client, model: str, report: Path) -> Path | None:
    """從報告第四章抽出每檔的現況分組，寫成 {報告 stem}_verdicts.json 並回傳路徑；無第四章回 None。"""
    ch4 = extract_watchlist(report.read_text(encoding="utf-8"))
    if ch4 is None:
        log.warning("%s 找不到第四章，不抽取現況評估", report.name)
        return None
    res = client.generate_structured(model, ch4, ReportVerdicts, VERDICT_SYSTEM)
    kept, seen = [], set()
    for v in res.verdicts:
        t = normalize_ticker(v.ticker)
        t = t and t.replace("-", ".")  # BRK-B 與 BRK.B 是同一檔，與網站標的鍵一致
        if t is None or t in seen:  # 第四章常在文末用表格重列，同檔只留第一次的分組
            log.warning("現況評估略過 %r（不合法或重複）", v.ticker)
            continue
        seen.add(t)
        kept.append(v.model_copy(update={"ticker": t}))
    out = verdicts_path(report)
    atomic_write_text(out, ReportVerdicts(verdicts=kept).model_dump_json(indent=2))
    log.info("現況評估已寫入：%s（%d 檔）", out.name, len(kept))
    return out
