import sys
import types
from datetime import date

import pandas as pd
import pytest

from src import market_verifier as mv
from src.config import Config
from src.llm import GroundedResult, GroundingUnavailable
from src.schemas import EpisodeAnalysis, ProcessedEpisode, ReportVerdicts, State, StockVerdict
from src.site_data import latest_report_path
from src.state_manager import atomic_write_text


def mention(t, stance="bullish"):
    return {"ticker": t, "stance": stance, "thesis": "x", "catalysts_or_risks": "y", "timestamp": "01:00"}


def analysis(*ms):
    return EpisodeAnalysis.model_validate({"summary_bullets": [], "macro_view": "", "sentiment_shift": "",
                                           "sector_themes": [], "us_stock_mentions": list(ms), "qa_highlights": []})


@pytest.mark.parametrize("pending,force,want", [(4, False, True), (5, False, True), (3, False, False),
                                                 (0, False, False), (1, True, True), (3, True, True), (0, True, False)])
def test_trigger(pending, force, want):
    assert mv.should_run_biweekly(pending, force) is want


def test_report_path_same_day_suffix(tmp_path):
    d = date(2026, 12, 10)
    p1 = mv.report_path(tmp_path, d)
    assert p1.name == "2026-12-10_biweekly_report.md"
    p1.write_text("a")
    p2 = mv.report_path(tmp_path, d)
    assert p2.name == "2026-12-10_biweekly_report_2.md"
    p2.write_text("b")
    assert mv.report_path(tmp_path, d).name.endswith("_3.md")
    assert p1.read_text() == "a"


def test_collect_tickers_ranking_and_top20_cap():
    an = {"EP1": analysis(mention("AAA", "neutral"), mention("BBB", "bullish")),
          "EP2": analysis(mention("AAA", "neutral"), mention("CCC", "neutral"))}
    top, rest = mv.collect_tickers(an)
    assert top == ["AAA", "BBB", "CCC"] and rest == []  # AAA 兩集；BBB 立場明確優先於 CCC
    many = {"EP1": analysis(*[mention("T" + chr(65 + i) + chr(65 + j)) for i in range(5) for j in range(5)])}
    top, rest = mv.collect_tickers(many)
    assert len(top) == 20 and len(rest) == 5


def test_compute_price_metrics():
    idx = pd.date_range("2025-12-01", "2026-12-01", freq="D")
    close = pd.Series(range(100, 100 + len(idx)), index=idx, dtype=float)
    m = mv.compute_price_metrics(close)
    assert m["price"] == close.iloc[-1] and m["drawdown"] == 0 and m["chg_2w"] > 0 and m["chg_3m"] > m["chg_2w"]
    assert mv.compute_price_metrics(pd.Series([], dtype=float)) == {}


def test_fetch_market_data_returns_empty_when_yfinance_download_always_fails(monkeypatch):
    fake = types.SimpleNamespace(download=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rate limited")))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert mv.fetch_market_data(["NVDA", "AMD"]) == {}


def test_assemble_report_placeholder_and_fallback():
    body = "## 二、x\n<!--QUANT_TABLE-->\n## 三、y"
    out = mv.assemble_report("# H", body, "TABLE", [("t", "http://u")])
    assert "TABLE" in out and "<!--" not in out and "[t](<http://u>)" in out
    out2 = mv.assemble_report("# H", "## 一\nx\n## 三、y", "TABLE", [])
    assert out2.index("TABLE") < out2.index("## 三")


# ----- 端到端（mock LLM 與 yfinance） -----

def _setup(tmp_path, n=4):
    cfg = Config("", tmp_path, 8, 8, "turbo", "", "", False, False)
    st = State()
    for i in range(n):
        code = f"EP{700 + i}"
        atomic_write_text(tmp_path / f"transcripts/{code}_transcript.txt", f"[00:01] {code} 逐字稿\n")
        atomic_write_text(tmp_path / f"episodes/{code}_structured.json", analysis(mention("NVDA")).model_dump_json())
        st.processed_episodes.append(ProcessedEpisode(
            guid=f"g{i}", episode_code=code, published_at="2026-12-01", transcript_path=f"transcripts/{code}_transcript.txt",
            json_path=f"episodes/{code}_structured.json"))
        st.pending_for_biweekly.append(code)
    return cfg, st


class FakeClient:
    def __init__(self, grounding_ok=True):
        self.grounding_ok, self.prompts = grounding_ok, []

    BODY = "## 一、跨週主軸與觀點演變\nA\n## 二、美股標的量化儀表板\n<!--QUANT_TABLE-->\n## 三、核心論點\nEP700 01:00"

    def generate_grounded(self, model, prompt, system=""):
        self.prompts.append(prompt)
        if not self.grounding_ok:
            raise GroundingUnavailable("429")
        return GroundedResult(self.BODY, [("來源", "http://src")])

    def generate_text(self, model, prompt, system=""):
        self.prompts.append(prompt)
        return self.BODY


def test_report_still_produced_when_all_yfinance_fails(tmp_path):
    cfg, st = _setup(tmp_path)
    client = FakeClient()
    path = mv.run_biweekly_report(cfg, client, "m", st, fetch=lambda t: {})
    text = path.read_text(encoding="utf-8")
    assert path.parent == cfg.reports_dir and "數據暫缺" in text and "免責聲明" in text and "EP700 ～ EP703" in text
    assert "數據暫缺" in client.prompts[0] and "[來源](<http://src>)" in text
    assert "未使用聯網驗證" not in text and "NVDA" in text


def test_report_when_fetch_raises_and_grounding_unavailable_downgrades(tmp_path):
    cfg, st = _setup(tmp_path)

    def boom(t):
        raise RuntimeError("yahoo down")

    client = FakeClient(grounding_ok=False)
    path = mv.run_biweekly_report(cfg, client, "m", st, fetch=boom)
    text = path.read_text(encoding="utf-8")
    assert "本期未使用聯網驗證" in text and "未啟用聯網搜尋" in client.prompts[-1]


def test_second_report_same_day_gets_suffix(tmp_path):
    cfg, st = _setup(tmp_path)
    a = mv.run_biweekly_report(cfg, FakeClient(), "m", st, fetch=lambda t: {})
    b = mv.run_biweekly_report(cfg, FakeClient(), "m", st, fetch=lambda t: {})
    assert a != b and b.name.endswith("_2.md") and a.exists()


class VerdictClient:
    def __init__(self, result):
        self.result, self.prompts = result, []

    def generate_structured(self, model, prompt, schema, system=""):
        self.prompts.append(prompt)
        return self.result


CH4_REPORT = "# t\n\n## 四、潛在布局與觀察清單\n- **NVDA** 漲多\n\n## 聯網來源\n- [a](<http://x>)\n"


def test_extract_verdicts_writes_json_dedup_and_drops_bad(tmp_path):
    rpt = tmp_path / "2026-12-10_biweekly_report.md"
    rpt.write_text(CH4_REPORT, encoding="utf-8")
    client = VerdictClient(ReportVerdicts(verdicts=[
        StockVerdict(ticker="nvda", group="overextended", reason="漲多"),
        StockVerdict(ticker="NVDA", group="reasonable", reason="重複"),
        StockVerdict(ticker="2330", group="risk", reason="台股"),
    ]))
    out = mv.extract_verdicts(client, "m", rpt)
    assert out == tmp_path / "2026-12-10_biweekly_report_verdicts.json"
    saved = ReportVerdicts.model_validate_json(out.read_text(encoding="utf-8"))
    assert [(v.ticker, v.group) for v in saved.verdicts] == [("NVDA", "overextended")]
    assert "潛在布局" in client.prompts[0] and "聯網來源" not in client.prompts[0]


def test_extract_verdicts_no_chapter_four_skips_llm(tmp_path):
    rpt = tmp_path / "2026-12-10_biweekly_report.md"
    rpt.write_text("# t\n\n## 一、主軸\n內容\n", encoding="utf-8")
    client = VerdictClient(ReportVerdicts(verdicts=[]))
    assert mv.extract_verdicts(client, "m", rpt) is None
    assert client.prompts == [] and not list(tmp_path.glob("*.json"))


def test_extract_verdicts_empty_list_still_written(tmp_path):
    rpt = tmp_path / "2026-12-10_biweekly_report.md"
    rpt.write_text(CH4_REPORT, encoding="utf-8")
    out = mv.extract_verdicts(VerdictClient(ReportVerdicts(verdicts=[])), "m", rpt)
    assert ReportVerdicts.model_validate_json(out.read_text(encoding="utf-8")).verdicts == []


def test_latest_report_path_orders_by_day_then_suffix(tmp_path):
    for n in ("2026-12-10_biweekly_report.md", "2026-12-10_biweekly_report_2.md",
              "2026-11-26_biweekly_report.md", "2026-12-10_biweekly_report_verdicts.json"):
        (tmp_path / n).write_text("x", encoding="utf-8")
    assert latest_report_path(tmp_path).name == "2026-12-10_biweekly_report_2.md"
    assert latest_report_path(tmp_path / "none") is None


def test_extract_verdicts_dash_and_dot_ticker_are_duplicates(tmp_path):
    rpt = tmp_path / "2026-12-10_biweekly_report.md"
    rpt.write_text(CH4_REPORT, encoding="utf-8")
    client = VerdictClient(ReportVerdicts(verdicts=[
        StockVerdict(ticker="BRK-B", group="reasonable", reason="分組"),
        StockVerdict(ticker="BRK.B", group="risk", reason="文末表格"),
    ]))
    saved = ReportVerdicts.model_validate_json(mv.extract_verdicts(client, "m", rpt).read_text(encoding="utf-8"))
    assert [(v.ticker, v.group) for v in saved.verdicts] == [("BRK.B", "reasonable")]
