import json
from pathlib import Path

import pytest

from src.config import Config
from src.schemas import ProcessedEpisode, State
from src.site_data import extract_watchlist, load_site_data, report_header


def make_data(tmp_path, eps, reports=()) -> tuple[Config, State]:
    """eps：(code, 日期, [(ticker, stance), ...])，依 state 內順序；reports：(檔名, 內文)。"""
    cfg = Config("k", tmp_path, 8, 8, "turbo", "", "", False, False)
    processed = []
    for code, day, mentions in eps:
        analysis = {
            "summary_bullets": [f"{code} 重點"], "macro_view": "大盤", "sentiment_shift": [], "qa_highlights": [],
            "sector_themes": [{"theme": f"{code} 產業", "trend": "擴產", "bottleneck": "無", "timestamp": "08:20"}],
            "us_stock_mentions": [
                {"ticker": t, "stance": s, "thesis": f"{code} {t} 論點", "catalysts_or_risks": "財報", "timestamp": "23:15"}
                for t, s in mentions
            ],
        }
        for rel, text in (
            (f"episodes/{code}_structured.json", json.dumps(analysis, ensure_ascii=False)),
            (f"episodes/{code}_summary.md", f"# {code} | 標題\n\n## 核心結論\n- {code} 重點\n"),
            (f"transcripts/{code}_transcript.txt", "[00:01] 逐字稿原文\n"),
        ):
            (tmp_path / rel).parent.mkdir(exist_ok=True)
            (tmp_path / rel).write_text(text, encoding="utf-8")
        processed.append(ProcessedEpisode(
            guid=code, episode_code=code, title=f"{code} | 標題", published_at=day,
            transcript_path=f"transcripts/{code}_transcript.txt",
            summary_path=f"episodes/{code}_summary.md", json_path=f"episodes/{code}_structured.json",
        ))
    for name, text in reports:
        (tmp_path / "reports").mkdir(exist_ok=True)
        (tmp_path / "reports" / name).write_text(text, encoding="utf-8")
    return cfg, State(processed_episodes=processed)


def test_tags_first_change_and_gap(tmp_path):
    d = load_site_data(*make_data(tmp_path, [
        ("EP1", "2026-11-01", [("NVDA", "bullish")]), ("EP2", "2026-11-04", [("NVDA", "bullish")]),
        ("EP3", "2026-11-08", []), ("EP4", "2026-11-11", [("NVDA", "cautious")]),
    ]))
    assert [a.tags for a in d.stocks["NVDA"]] == [["首次提及"], [], ["看多 → 謹慎", "相隔 2 集"]]


def test_single_appearance_only_first_tag(tmp_path):
    d = load_site_data(*make_data(tmp_path, [
        ("EP1", "2026-11-01", []), ("EP2", "2026-11-04", []), ("EP3", "2026-11-08", [("MU", "neutral")]),
    ]))
    assert [a.tags for a in d.stocks["MU"]] == [["首次提及"]]


def test_processing_order_does_not_matter(tmp_path):
    d = load_site_data(*make_data(tmp_path, [
        ("EP3", "2026-11-08", [("MU", "bearish")]), ("EP1", "2026-11-01", [("MU", "bullish")]), ("EP2", "2026-11-04", []),
    ]))
    assert [e.code for e in d.episodes] == ["EP1", "EP2", "EP3"]
    assert d.stocks["MU"][1].tags == ["看多 → 看空", "相隔 2 集"]


def test_same_episode_twice_uses_last_stance(tmp_path):
    d = load_site_data(*make_data(tmp_path, [
        ("EP1", "2026-11-01", [("NVDA", "bullish"), ("NVDA", "cautious")]), ("EP2", "2026-11-04", [("NVDA", "cautious")]),
    ]))
    assert len(d.stocks["NVDA"][0].mentions) == 2
    assert d.stocks["NVDA"][1].tags == []


def test_dot_and_dash_tickers_merge(tmp_path):
    d = load_site_data(*make_data(tmp_path, [
        ("EP1", "2026-11-01", [("BRK.B", "bullish")]), ("EP2", "2026-11-04", [("BRK-B", "bullish")]),
    ]))
    assert list(d.stocks) == ["BRK.B"] and len(d.stocks["BRK.B"]) == 2


def test_stocks_sorted_by_last_mention(tmp_path):
    d = load_site_data(*make_data(tmp_path, [
        ("EP1", "2026-11-01", [("NVDA", "bullish"), ("MU", "bullish")]), ("EP2", "2026-11-04", [("MU", "bullish")]),
    ]))
    assert list(d.stocks) == ["MU", "NVDA"]


def test_broken_episode_skipped_but_counts_in_gap(tmp_path, caplog):
    cfg, state = make_data(tmp_path, [
        ("EP1", "2026-11-01", [("NVDA", "bullish")]), ("EP2", "2026-11-04", []), ("EP3", "2026-11-08", [("NVDA", "bullish")]),
    ])
    (tmp_path / "episodes/EP2_structured.json").write_text("{壞掉", encoding="utf-8")
    d = load_site_data(cfg, state)
    assert [e.code for e in d.episodes] == ["EP1", "EP3"]
    assert d.stocks["NVDA"][1].tags == ["相隔 2 集"] and "EP2" in caplog.text


def test_transient_read_error_propagates(tmp_path, monkeypatch):
    cfg, state = make_data(tmp_path, [("EP1", "2026-11-01", [])])

    def boom(self, *a, **k):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(Path, "read_text", boom)
    with pytest.raises(OSError):
        load_site_data(cfg, state)


HEADER = "# 報告\n\n- 涵蓋集數：EP718 ～ EP719（共 2 集：EP718, EP719）\n\n## 一、主軸\n"


def test_reports_order_and_codes(tmp_path):
    d = load_site_data(*make_data(tmp_path, [], [
        ("2026-12-10_biweekly_report_2.md", HEADER), ("2026-11-26_biweekly_report.md", HEADER),
        ("2026-12-10_biweekly_report_10.md", HEADER), ("2026-12-10_biweekly_report.md", HEADER), ("notes.md", HEADER),
    ]))
    assert [r.id for r in d.reports] == ["2026-12-10-10", "2026-12-10-2", "2026-12-10", "2026-11-26"]
    assert d.reports[0].codes == ["EP718", "EP719"] and d.reports[0].day == "2026-12-10"


def test_unparseable_header_keeps_report(tmp_path):
    d = load_site_data(*make_data(tmp_path, [], [("2026-12-10_biweekly_report.md", "# 手改過\n\n內容")]))
    assert d.reports[0].codes == [] and d.reports[0].text == "# 手改過\n\n內容"


def test_extract_watchlist():
    t = "# T\n\n- 日期\n\n## 三、檢核\nx\n\n## 四、潛在布局與觀察清單\n### 合理\n- NVDA\n\n## 聯網來源\n- s\n"
    assert extract_watchlist(t) == "## 四、潛在布局與觀察清單\n### 合理\n- NVDA"
    assert extract_watchlist("# T\n\n## 一、主軸\n") is None
    assert report_header(t) == "- 日期"


def test_watchlist_groups_written_as_h2_are_kept():
    t = "## 四、潛在布局與觀察清單\n\n## 邏輯成立且位階合理\n- NVDA\n\n## 風險升高\n- MU\n\n## 聯網來源\n- s\n"
    got = extract_watchlist(t)
    assert "- NVDA" in got and "- MU" in got and "聯網來源" not in got


def test_watchlist_stops_at_next_numbered_chapter():
    assert "附註" not in extract_watchlist("## 四、觀察清單\n- NVDA\n\n## 五、附註\n- x\n")


def test_empty_watchlist_is_none():
    assert extract_watchlist("## 四、潛在布局與觀察清單\n\n## 聯網來源\n- s\n") is None


def verdict_json(*items):
    return json.dumps({"verdicts": [{"ticker": t, "group": g, "reason": f"{t} 理由"} for t, g in items]}, ensure_ascii=False)


NVDA_EP = [("EP1", "2026-11-01", [("NVDA", "bullish"), ("BRK.B", "neutral")])]


def test_verdicts_from_latest_report_with_json(tmp_path):
    d = load_site_data(*make_data(tmp_path, NVDA_EP, [
        ("2026-11-26_biweekly_report.md", "舊"), ("2026-11-26_biweekly_report_verdicts.json", verdict_json(("NVDA", "reasonable"))),
        ("2026-12-10_biweekly_report.md", "新"), ("2026-12-10_biweekly_report_verdicts.json", verdict_json(("NVDA", "overextended"))),
    ]))
    assert d.verdict_report.day == "2026-12-10"
    assert d.verdicts["NVDA"].group == "overextended"


def test_verdicts_fall_back_when_latest_has_none(tmp_path):
    d = load_site_data(*make_data(tmp_path, NVDA_EP, [
        ("2026-11-26_biweekly_report.md", "舊"), ("2026-11-26_biweekly_report_verdicts.json", verdict_json(("NVDA", "risk"))),
        ("2026-12-10_biweekly_report.md", "新"),
    ]))
    assert d.verdict_report.day == "2026-11-26" and d.verdicts["NVDA"].group == "risk"


def test_verdicts_corrupt_json_skipped(tmp_path, caplog):
    d = load_site_data(*make_data(tmp_path, NVDA_EP, [
        ("2026-12-10_biweekly_report.md", "新"), ("2026-12-10_biweekly_report_verdicts.json", "{"),
    ]))
    assert d.verdicts == {} and d.verdict_report is None
    assert "verdicts" in caplog.text


def test_verdict_dash_ticker_matches_stock_key(tmp_path):
    d = load_site_data(*make_data(tmp_path, NVDA_EP, [
        ("2026-12-10_biweekly_report.md", "新"), ("2026-12-10_biweekly_report_verdicts.json", verdict_json(("BRK-B", "reasonable"))),
    ]))
    assert "BRK.B" in d.stocks and d.verdicts["BRK.B"].group == "reasonable"
