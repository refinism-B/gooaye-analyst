"""閱讀網站的資料層：讀 state、單集 JSON／摘要與雙週報告，計算各標的歷次看法的變化標記。不碰 HTML。"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import Config
from .schemas import EpisodeAnalysis, State, USStockMention, parse_dt

log = logging.getLogger(__name__)

STANCE_LABEL = {"bullish": "看多", "bearish": "看空", "neutral": "中性", "cautious": "謹慎"}
REPORT_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_biweekly_report(?:_(\d+))?\.md$")
COVERAGE_RE = re.compile(r"（共 \d+ 集：([^）]+)）")
# 只在下一個編號章節或來源清單結束：模型可能把第四章的三個分組也寫成 ##
WATCHLIST_RE = re.compile(r"^##\s*四[^\n]*\n(.*?)(?=^##\s*(?:[一二三五六七八九十]+、|聯網來源)|\Z)", re.MULTILINE | re.DOTALL)


@dataclass(frozen=True)
class EpisodeDoc:
    index: int  # 在全部 processed_episodes 依發布時間排序後的位置，用來算相隔幾集
    code: str
    title: str
    published: datetime
    analysis: EpisodeAnalysis
    summary_md: str


@dataclass(frozen=True)
class Appearance:
    """一檔標的在一集內的出現。"""
    episode: EpisodeDoc
    mentions: list[USStockMention]
    tags: list[str]

    @property
    def stance(self) -> str:
        return self.mentions[-1].stance


@dataclass(frozen=True)
class ReportDoc:
    id: str
    day: str
    codes: list[str]  # 涵蓋集數；檔頭解析不到時為空
    text: str


@dataclass(frozen=True)
class SiteData:
    episodes: list[EpisodeDoc]  # 舊到新
    reports: list[ReportDoc]  # 新到舊
    stocks: dict[str, list[Appearance]]  # 每檔舊到新；各檔依最後提及時間新到舊


def extract_watchlist(report_text: str) -> str | None:
    m = WATCHLIST_RE.search(report_text)
    return m.group().strip() if m and m.group(1).strip() else None


def report_header(report_text: str) -> str:
    head = re.split(r"^## ", report_text, maxsplit=1, flags=re.MULTILINE)[0]
    return re.sub(r"\A\s*# .*", "", head).strip()


def _load_episodes(cfg: Config, state: State) -> list[EpisodeDoc]:
    docs = []
    for i, p in enumerate(sorted(state.processed_episodes, key=lambda p: parse_dt(p.published_at))):
        try:
            analysis = EpisodeAnalysis.model_validate_json((cfg.data_dir / p.json_path).read_text(encoding="utf-8"))
            summary = (cfg.data_dir / p.summary_path).read_text(encoding="utf-8")
        # 只略過確定缺檔或損毀者；其他 OSError（Drive 暫時讀取失敗）往上拋，避免用缺集的網頁蓋掉舊的
        except (FileNotFoundError, IsADirectoryError, ValueError) as e:
            log.warning("網站略過 %s：檔案缺失或損毀（%s）", p.episode_code, e)
            continue
        docs.append(EpisodeDoc(i, p.episode_code, p.title or p.episode_code, parse_dt(p.published_at), analysis, summary))
    return docs


def _report_key(path: Path) -> tuple[str, int] | None:
    """報告檔的排序鍵 (日期, 同日序號)；不是報告檔回 None。"""
    m = REPORT_NAME_RE.match(path.name)
    return (m.group(1), int(m.group(2) or 1)) if m else None


def latest_report_path(reports_dir: Path) -> Path | None:
    if not reports_dir.exists():
        return None
    return max((p for p in reports_dir.iterdir() if _report_key(p)), key=_report_key, default=None)


def verdicts_path(report: Path) -> Path:
    return report.with_name(report.stem + "_verdicts.json")


def _load_reports(reports_dir: Path) -> list[ReportDoc]:
    if not reports_dir.exists():
        return []
    found = []
    for path in reports_dir.iterdir():
        if not (key := _report_key(path)):
            continue
        day, n = key
        text = path.read_text(encoding="utf-8")
        cov = COVERAGE_RE.search(text)
        codes = [c.strip() for c in cov.group(1).split(",")] if cov else []
        found.append(((day, n), ReportDoc(day if n == 1 else f"{day}-{n}", day, codes, text)))
    return [r for _, r in sorted(found, key=lambda x: x[0], reverse=True)]


def _tags(prev: Appearance | None, stance: str, index: int) -> list[str]:
    if prev is None:
        return ["首次提及"]
    tags = []
    if prev.stance != stance:
        tags.append(f"{STANCE_LABEL[prev.stance]} → {STANCE_LABEL[stance]}")
    if (gap := index - prev.episode.index) > 1:
        tags.append(f"相隔 {gap} 集")
    return tags


def _collect_stocks(episodes: list[EpisodeDoc]) -> dict[str, list[Appearance]]:
    stocks: dict[str, list[Appearance]] = {}
    for ep in episodes:
        by_ticker: dict[str, list[USStockMention]] = {}
        for m in ep.analysis.us_stock_mentions:
            by_ticker.setdefault(m.ticker.replace("-", "."), []).append(m)  # BRK-B 與 BRK.B 是同一檔
        for ticker, mentions in by_ticker.items():
            history = stocks.setdefault(ticker, [])
            prev = history[-1] if history else None
            history.append(Appearance(ep, mentions, _tags(prev, mentions[-1].stance, ep.index)))
    return dict(sorted(stocks.items(), key=lambda kv: (-kv[1][-1].episode.index, kv[0])))


def load_site_data(cfg: Config, state: State) -> SiteData:
    episodes = _load_episodes(cfg, state)
    return SiteData(episodes, _load_reports(cfg.reports_dir), _collect_stocks(episodes))
