"""環境變數、RSS URL、模型 fallback 與路徑設定。Colab 由 runner.ipynb 設環境變數；本機用 .env。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

RSS_URL = "https://feeds.soundon.fm/podcasts/954689a5-3096-43a4-a80b-7810b219cef3.xml"

# models.list() 查詢失敗或沒命中時的 fallback（見 llm.GeminiClient.pick_model）
FALLBACK_MODEL = "gemini-3.8-flash"
# Gemini 4 起名稱不含 flash，自動選擇挑不到，所以單集分析直接指定
DEFAULT_EPISODE_MODEL = "gemini-4-hydrogen"

BIWEEKLY_THRESHOLD = 4
MAX_TICKERS_DEEP = 20


def _bool(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "y")


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class Config:
    gemini_api_key: str
    data_dir: Path
    initial_backfill_limit: int
    max_episodes_per_run: int
    whisper_model: str
    episode_model: str
    verifier_model: str  # 空字串 = 執行期自動選擇
    force_biweekly: bool
    dry_run: bool

    @property
    def transcripts_dir(self) -> Path:
        return self.data_dir / "transcripts"

    @property
    def episodes_dir(self) -> Path:
        return self.data_dir / "episodes"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def site_dir(self) -> Path:
        return self.data_dir / "site"

    def require_api_key(self) -> None:
        if not self.gemini_api_key:
            raise RuntimeError("缺少 GEMINI_API_KEY（非 DRY_RUN 必填）。")


def load_config() -> Config:
    """讀環境變數；.env 只補沒設的值（不覆蓋 Colab 傳入的環境變數）。"""
    load_dotenv()
    return Config(
        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
        data_dir=Path(os.environ.get("DATA_DIR", "").strip() or "./local_data"),
        initial_backfill_limit=_int("INITIAL_BACKFILL_LIMIT", 8),
        max_episodes_per_run=_int("MAX_EPISODES_PER_RUN", 8),
        whisper_model=os.environ.get("WHISPER_MODEL", "").strip() or "turbo",
        episode_model=os.environ.get("EPISODE_MODEL", "").strip() or DEFAULT_EPISODE_MODEL,
        verifier_model=os.environ.get("VERIFIER_MODEL", "").strip(),
        force_biweekly=_bool("FORCE_BIWEEKLY"),
        dry_run=_bool("DRY_RUN"),
    )
