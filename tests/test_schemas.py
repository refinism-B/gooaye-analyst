import json
import logging

import pytest
from conftest import ROOT

from src.schemas import EpisodeAnalysis, State, normalize_ticker, parse_dt


@pytest.mark.parametrize(
    "raw,want",
    [
        ("nvda", "NVDA"), (" NVDA ", "NVDA"), ("brk.b", "BRK.B"), ("bf-b", "BF-B"), ("BRK. B", "BRK.B"),
        ("2330", None), ("", None), ("   ", None), ("TOOLONGX", None), ("AB.CDE", None), ("台積電", None),
    ],
)
def test_normalize_ticker(raw, want):
    assert normalize_ticker(raw) == want


def _mention(ticker):
    return {"ticker": ticker, "stance": "bullish", "thesis": "t",
            "catalysts_or_risks": "c", "timestamp": "01:00"}


def _analysis(mentions):
    return {"summary_bullets": ["a"], "macro_view": "m", "sentiment_shift": "s",
            "sector_themes": [], "us_stock_mentions": mentions, "qa_highlights": []}


def test_invalid_tickers_dropped_with_warning_not_failing_episode(caplog):
    with caplog.at_level(logging.WARNING):
        a = EpisodeAnalysis.model_validate(_analysis([_mention("nvda"), _mention("2330"), _mention(" brk.b ")]))
    assert [m.ticker for m in a.us_stock_mentions] == ["NVDA", "BRK.B"]
    assert "2330" in caplog.text


def test_bad_stance_also_dropped_not_fatal():
    bad = _mention("AMD") | {"stance": "moon"}
    assert EpisodeAnalysis.model_validate(_analysis([bad])).us_stock_mentions == []


def test_colab_state_json_loads_as_initial_state():
    st = State.model_validate_json((ROOT / "colab" / "state.json").read_text(encoding="utf-8"))
    assert st.is_initial and st.schema_version == 1 and st.initial_backfill_limit == 8
    assert st.processed_episodes == [] and st.pending_for_biweekly == []


def test_state_tolerates_missing_fields_and_date_only():
    st = State.model_validate({"watermark_published_at": "2026-12-09", "unknown_field": 1})
    assert st.watermark_published_at == "2026-12-09T00:00:00+00:00"
    assert st.pending_for_biweekly == [] and st.last_biweekly_report is None


def test_state_roundtrip_with_processed_episode():
    raw = {"processed_episodes": [{"guid": "g", "episode_code": "EP721", "published_at": "2026-12-09T07:40:50+00:00"}],
           "pending_for_biweekly": ["EP721"]}
    st = State.model_validate(raw)
    again = State.model_validate(json.loads(st.model_dump_json()))
    assert again == st and again.processed_episodes[0].published_at == "2026-12-09T07:40:50+00:00"


def test_parse_dt_z_and_naive():
    assert parse_dt("2026-12-09T07:40:50Z") == parse_dt("2026-12-09T07:40:50")


def test_legacy_supply_chain_proxy_dropped_direct_kept():
    old = [{**_mention("NVDA"), "mention_type": "direct"}, {**_mention("AMAT"), "mention_type": "supply_chain_proxy"}]
    assert [m.ticker for m in EpisodeAnalysis.model_validate(_analysis(old)).us_stock_mentions] == ["NVDA"]
