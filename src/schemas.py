"""Pydantic 資料結構：state.json 與 Gemini 結構化輸出。"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

log = logging.getLogger(__name__)

TICKER_RE = re.compile(r"^[A-Z]{1,5}([.-][A-Z]{1,2})?$")


def normalize_ticker(raw: str) -> str | None:
    """轉大寫、去空白後須符合美股代碼格式；台股 4 碼數字等不合法者回傳 None。"""
    t = re.sub(r"\s+", "", raw or "").upper()
    return t if TICKER_RE.match(t) else None


def parse_dt(value: str | datetime | date) -> datetime:
    """解析 ISO 8601（含僅日期、Z 結尾）；無時區視為 UTC。回傳 UTC aware datetime。"""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
    else:
        dt = datetime.fromisoformat(str(value).strip())
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(v: Any) -> Any:
    return parse_dt(v).isoformat() if v else None


# ---------- EpisodeAnalysis（Gemini response_schema） ----------

class SectorTheme(BaseModel):
    theme: str = Field(description="產業或主題名稱")
    trend: str = Field(description="講者對該主題的趨勢看法與具體產業資訊（供需、價格、訂單、擴產、技術、政策），不分市場；保留提到的公司名稱、國家與數字")
    bottleneck: str = Field(description="講者明說的供應鏈瓶頸（缺料、產能、交期）；沒提到就只寫「無」，不要填風險、股價因素或重複 trend 的內容")
    timestamp: str = Field(description="逐字稿中的大約時間點，如 23:15")


class USStockMention(BaseModel):
    ticker: str = Field(description="講者親口點名的美股或 ETF 代碼，如 NVDA、BRK.B；只談產業時不得自行補上代表個股")
    stance: Literal["bullish", "neutral", "bearish", "cautious"] = Field(
        description="講者本人對該標的現在的立場，不是市場或聽眾的看法；只是舉例、描述他人行為或沒表態填 neutral"
    )
    thesis: str = Field(
        description="講者的實際論點，含他說的基本面變化、與其他標的的比較結論、與過去看法相比的轉變；不要改寫成一般常識評價"
    )
    catalysts_or_risks: str = Field(description="講者提到且與該標的直接相關的催化劑或風險；沒提到則寫「無」")
    timestamp: str = Field(description="逐字稿中的大約時間點，如 23:15")

    @field_validator("ticker")
    @classmethod
    def _ticker(cls, v: str) -> str:
        n = normalize_ticker(v)
        if n is None:
            raise ValueError(f"不合法的美股代碼：{v!r}")
        return n


class StockVerdict(BaseModel):
    ticker: str = Field(description="第四章點名的美股或 ETF 代碼，如 NVDA、BRK.B；有美國 ADR 用 ADR 代碼")
    group: Literal["reasonable", "overextended", "risk"] = Field(
        description="第四章的分組：reasonable＝邏輯成立且位階合理、overextended＝邏輯成立但短線漲多、risk＝風險升高或出現反證"
    )
    reason: str = Field(description="一句台灣繁體中文，取自第四章對該標的的依據，不新增判斷")


class ReportVerdicts(BaseModel):
    verdicts: list[StockVerdict]


class EpisodeAnalysis(BaseModel):
    summary_bullets: list[str] = Field(description="3～5 點單集核心結論")
    macro_view: str = Field(
        description="講者對總經、利率、資金面與大盤位階的看法；利率須分開寫市場目前預期的方向（升息或降息）與講者期待的轉機，數字保留前後對比"
    )
    sentiment_shift: list[str] = Field(
        description="條列，每點只講一個面向、一到兩句。講者本人自述的持股水位、槓桿、現金、近期買賣與帳面損益（保留數字），以及心態變化；QA 段落提到的也算。也要寫他說自己沒有持有、正在避開或害怕的類別；給聽眾的建議不要寫成他自己的部位。"
        "市場整體情緒不要寫在這裡；講者沒提到的面向就不寫"
    )
    sector_themes: list[SectorTheme] = Field(description="講者談到的所有產業主題，不限美股或台股，沒點名標的也要保留；不同產業分開列")
    us_stock_mentions: list[USStockMention]
    qa_highlights: list[str] = Field(description="QA 段落中與投資、市場、產業有關的心法與講者回答重點；其他問答略過，沒有就留空")

    @field_validator("sentiment_shift", mode="before")
    @classmethod
    def _wrap_legacy_text(cls, v: Any) -> Any:
        """舊版 JSON 是一整段文字，包成單一條列。"""
        return [v] if isinstance(v, str) else v

    @field_validator("us_stock_mentions", mode="before")
    @classmethod
    def _drop_invalid(cls, items: Any) -> Any:
        """逐項驗證，不合法（如台股 2330）丟棄並記 warning，不讓整集失敗。"""
        if not isinstance(items, list):
            return items
        kept = []
        for it in items:
            # 舊版 JSON 的產業對應標的不是講者點名的，不帶進雙週報告
            if isinstance(it, dict) and it.get("mention_type") == "supply_chain_proxy":
                continue
            try:
                kept.append(USStockMention.model_validate(it))
            except ValidationError:
                log.warning("丟棄不合法的 us_stock_mentions 項目：%r", it)
        return kept


# ---------- State ----------

class ProcessedEpisode(BaseModel):
    model_config = ConfigDict(extra="ignore")
    guid: str
    episode_code: str
    title: str = ""
    published_at: str
    transcript_path: str = ""
    summary_path: str = ""
    json_path: str = ""

    @field_validator("published_at", mode="before")
    @classmethod
    def _norm_dt(cls, v: Any) -> Any:
        return _iso(v)


class State(BaseModel):
    model_config = ConfigDict(extra="ignore")
    schema_version: int = 1
    initial_backfill_limit: int = 8
    watermark_guid: str | None = None
    watermark_published_at: str | None = None
    processed_episodes: list[ProcessedEpisode] = []
    pending_for_biweekly: list[str] = []
    last_biweekly_report: str | None = None

    @field_validator("watermark_published_at", mode="before")
    @classmethod
    def _norm_dt(cls, v: Any) -> Any:
        return _iso(v)

    @property
    def is_initial(self) -> bool:
        return (
            self.watermark_guid is None
            and self.watermark_published_at is None
            and len(self.processed_episodes) == 0
        )
