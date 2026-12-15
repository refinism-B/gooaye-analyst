"""階段 1：SoundOn RSS 解析、watermark 篩選與 MP3 暫存下載。"""
from __future__ import annotations

import calendar
import logging
import re
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import requests

from .schemas import State, parse_dt
from .utils import with_retry

log = logging.getLogger(__name__)
EP_RE = re.compile(r"EP\d+")


@dataclass(frozen=True)
class Episode:
    guid: str
    title: str
    published_at: datetime  # UTC aware
    audio_url: str
    episode_code: str


@dataclass(frozen=True)
class RunPlan:
    is_initial: bool
    episodes: list[Episode]  # 由舊到新
    watermark: Episode | None  # 僅初次執行：要寫入 state 的歷史下限


def _clean(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", s)


def fallback_code(published_at: datetime, guid: str) -> str:
    return _clean(f"{published_at:%Y%m%d}_{guid[:8]}")


def make_episode_code(title: str, published_at: datetime, guid: str) -> str:
    m = EP_RE.search(title or "")
    return _clean(m.group(0)) if m else fallback_code(published_at, guid)


def fetch_feed_bytes(url: str) -> bytes:
    def _get() -> bytes:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        return r.content

    return with_retry(_get, "下載 RSS")


def parse_feed(content: bytes | str) -> list[Episode]:
    """解析 RSS，回傳由新到舊排序的集數；缺 guid／日期／音檔者略過並 warning。"""
    feed = feedparser.parse(content)
    out: list[Episode] = []
    for e in feed.entries:
        guid, title = e.get("id") or e.get("guid"), e.get("title", "")
        parsed = e.get("published_parsed")
        enc = e.get("enclosures") or []
        if not (guid and parsed and enc and enc[0].get("href")):
            log.warning("略過資訊不全的 RSS 項目：%r", title)
            continue
        pub = datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)
        out.append(Episode(guid, title, pub, enc[0]["href"], make_episode_code(title, pub, guid)))
    # 同一批 RSS 內代碼撞名（如兩集標題都含 EP721）：較舊的保留，較新的改用 fallback
    used: set[str] = set()
    fixed: list[Episode] = []
    for e in sorted(out, key=lambda x: x.published_at):
        if e.episode_code in used:
            log.warning("episode_code %s 重複，%s 改用 fallback", e.episode_code, e.guid)
            e = replace(e, episode_code=fallback_code(e.published_at, e.guid))
        used.add(e.episode_code)
        fixed.append(e)
    return sorted(fixed, key=lambda x: x.published_at, reverse=True)


def plan_run(state: State, episodes: list[Episode], initial_limit: int, max_per_run: int) -> RunPlan:
    """初次：最新 initial_limit 集、由舊到新，最舊那集為 watermark。
    後續：published_at >= watermark（含它本身）且 guid 未處理，由舊到新取前 max_per_run 集。"""
    # 代碼已被 state 中「另一個 guid」占用 → 改用 fallback，避免覆蓋既有檔案
    used = {p.episode_code: p.guid for p in state.processed_episodes}
    episodes = [
        replace(e, episode_code=fallback_code(e.published_at, e.guid))
        if used.get(e.episode_code, e.guid) != e.guid
        else e
        for e in episodes
    ]

    # 有 watermark_guid 但無 published_at 且沒有已處理集：無下限可用，當初次執行
    if state.is_initial or (not state.watermark_published_at and not state.processed_episodes):
        picked = sorted(episodes, key=lambda x: x.published_at, reverse=True)[:initial_limit]
        picked.sort(key=lambda x: x.published_at)
        return RunPlan(True, picked[:max_per_run], picked[0] if picked else None)

    if state.watermark_published_at:
        floor = parse_dt(state.watermark_published_at)
    else:  # state 異常（有已處理集但無 watermark）：以最舊已處理集為下限，不無限回溯
        floor = min(parse_dt(p.published_at) for p in state.processed_episodes)
        log.warning("state 缺 watermark_published_at，改用最舊已處理集 %s 為下限", floor)
    done = {p.guid for p in state.processed_episodes}
    todo = sorted(
        (e for e in episodes if e.published_at >= floor and e.guid not in done),
        key=lambda x: x.published_at,
    )
    return RunPlan(False, todo[:max_per_run], None)


def download_audio(url: str, dest: Path) -> Path:
    """串流下載 MP3 到 dest（呼叫端負責在 finally 刪除）。"""

    def _dl() -> Path:
        with requests.get(url, stream=True, timeout=60) as r:
            r.raise_for_status()
            expected = r.headers.get("Content-Length")
            size = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
                    size += len(chunk)
            # 有提供才比；有 Content-Encoding 時 iter_content 已解壓，長度不可比
            if expected and expected.isdigit() and not r.headers.get("Content-Encoding") and size != int(expected):
                raise IOError(f"音檔下載不完整：收到 {size} bytes，預期 {expected}")
        return dest

    try:
        return with_retry(_dl, f"下載音檔 {dest.name}")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def audio_tmp_path(episode_code: str) -> Path:
    return Path(tempfile.gettempdir()) / f"{episode_code}.mp3"
