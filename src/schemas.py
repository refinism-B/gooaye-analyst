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
    trend: str = Field(description="講者對該主題的趨勢看法")
    bottleneck: str = Field(description="供應鏈瓶頸或限制；沒有則寫「無」")
    timestamp: str = Field(description="逐字稿中的大約時間點，如 23:15")


class USStockMention(BaseModel):
    ticker: str = Field(description="美股或代表性 ETF 代碼，如 NVDA、BRK.B")
    mention_type: Literal["direct", "supply_chain_proxy"]
    stance: Literal["bullish", "neutral", "bearish", "cautious"]
    thesis: str
    catalysts_or_risks: str
    timestamp: str = Field(description="逐字稿中的大約時間點，如 23:15")

    @field_validator("ticker")
    @classmethod
    def _ticker(cls, v: str) -> str:
        n = normalize_ticker(v)
        if n is None:
            raise ValueError(f"不合法的美股代碼：{v!r}")
        return n


class EpisodeAnalysis(BaseModel):
    summary_bullets: list[str] = Field(description="3～5 點單集核心結論")
    macro_view: str
    sentiment_shift: str
    sector_themes: list[SectorTheme]
    us_stock_mentions: list[USStockMention]
    qa_highlights: list[str]

    @field_validator("us_stock_mentions", mode="before")
    @classmethod
    def _drop_invalid(cls, items: Any) -> Any:
        """逐項驗證，不合法（如台股 2330）丟棄並記 warning，不讓整集失敗。"""
        if not isinstance(items, list):
            return items
        kept = []
        for it in items:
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
