import json
from datetime import datetime, timezone

from src.config import Config
from src.episode_analyzer import process_episode, render_summary
from src.rss_fetcher import Episode
from src.schemas import EpisodeAnalysis

EP = Episode("g-1", "EP721 | 🌵", datetime(2026, 12, 9, 7, 40, tzinfo=timezone.utc), "http://x", "EP721")
ANALYSIS = EpisodeAnalysis.model_validate({
    "summary_bullets": ["重點一"], "macro_view": "偏多", "sentiment_shift": "加碼",
    "sector_themes": [{"theme": "AI", "trend": "up", "bottleneck": "CoWoS", "timestamp": "10:00"}],
    "us_stock_mentions": [{"ticker": "NVDA", "mention_type": "direct", "stance": "bullish", "thesis": "需求強",
                           "catalysts_or_risks": "財報", "timestamp": "23:15"}],
    "qa_highlights": ["紀律"],
})


class FakeClient:
    def generate_structured(self, model, prompt, schema, system=""):
        assert schema is EpisodeAnalysis and "完整逐字稿" in prompt
        return ANALYSIS


def test_render_summary_has_header_and_timestamps():
    md = render_summary(ANALYSIS, EP)
    assert md.startswith("# EP721：EP721 | 🌵") and "2026-12-09" in md and "**NVDA**" in md and "23:15" in md


def test_process_episode_writes_both_files_and_returns_relative_paths(tmp_path):
    cfg = Config("", tmp_path, 8, 8, "turbo", "", "", False, False)
    pe = process_episode(cfg, FakeClient(), "m", EP, "[00:01] 內容")
    assert pe.json_path == "episodes/EP721_structured.json" and pe.summary_path == "episodes/EP721_summary.md"
    assert json.loads((tmp_path / pe.json_path).read_text(encoding="utf-8"))["us_stock_mentions"][0]["ticker"] == "NVDA"
    assert (tmp_path / pe.summary_path).exists()
    assert pe.published_at == "2026-12-09T07:40:00+00:00"
    assert not list(tmp_path.rglob("*.tmp"))
