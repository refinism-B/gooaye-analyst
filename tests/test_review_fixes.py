"""審查回報 11 條風險的回歸測試。"""
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
from test_market_verifier import FakeClient, _setup, analysis, mention
from test_rss_watermark import BY_CODE, EPS, processed

import main as app
import src.rss_fetcher as rf
import src.transcriber as tr
from conftest import FIXTURES
from src import market_verifier as mv
from src.config import Config
from src.llm import GeminiClient, GroundedResult, GroundingUnavailable, _checked_text
from src.rss_fetcher import Episode, parse_feed, plan_run
from src.schemas import State
from src.state_manager import load_state, save_state
from src.utils import with_retry


@pytest.fixture
def sleeps(monkeypatch):
    calls = []
    monkeypatch.setattr("time.sleep", lambda s: calls.append(s))
    return calls


# ---- 1, 7, 8：yfinance ----

def _fake_yf(download, info=None, calls=None):
    class Tk:
        def __init__(self, sym):
            if calls is not None:
                calls.append(sym)
            self.info = info or {}
            self.calendar = {}

    return types.SimpleNamespace(download=download, Ticker=Tk)


def _df(*syms):
    idx = pd.date_range("2025-12-01", periods=400, freq="D")
    cols = pd.MultiIndex.from_product([syms, ["Close"]])
    return pd.DataFrame({c: range(100, 500) for c in cols}, index=idx)


def test_non_numeric_forward_pe_renders_na_and_dot_ticker_mapped(monkeypatch):
    seen, tickers_built = [], []
    yf = _fake_yf(lambda syms, **k: seen.append(syms) or _df("BRK-B", "AAPL"),
                  info={"forwardPE": "Infinity", "marketCap": float("nan")}, calls=tickers_built)
    monkeypatch.setitem(sys.modules, "yfinance", yf)
    rows = mv.fetch_market_data(["BRK.B", "AAPL"])
    assert seen[0] == ["BRK-B", "AAPL"] and tickers_built == ["BRK-B", "AAPL"]
    assert set(rows) == {"BRK.B", "AAPL"}  # 結果對回原 ticker
    assert rows["BRK.B"].forward_pe is None and rows["BRK.B"].market_cap is None
    table = mv.render_quant_table(["BRK.B", "AAPL"], rows, [])
    assert "| BRK.B |" in table and "N/A" in table


def test_empty_dataframe_is_retried_then_falls_back_to_missing(monkeypatch, sleeps):
    n = []
    monkeypatch.setitem(sys.modules, "yfinance", _fake_yf(lambda *a, **k: n.append(1) or pd.DataFrame()))
    assert mv.fetch_market_data(["NVDA"]) == {}
    assert len(n) == 3 and len(sleeps) == 2


# ---- 2：空報告 ----

def test_empty_report_raises_and_writes_nothing(tmp_path):
    cfg, st = _setup(tmp_path)

    class Empty(FakeClient):
        BODY = ""

    with pytest.raises(ValueError):
        mv.run_biweekly_report(cfg, Empty(), "m", st, fetch=lambda t: {})
    assert not list(cfg.reports_dir.glob("*")) and len(st.pending_for_biweekly) == 4


def test_body_without_chapter_heading_rejected(tmp_path):
    cfg, st = _setup(tmp_path)

    class Trunc(FakeClient):
        BODY = "只有一半的內容"

    with pytest.raises(ValueError):
        mv.run_biweekly_report(cfg, Trunc(), "m", st, fetch=lambda t: {})
    assert not cfg.reports_dir.exists() or not list(cfg.reports_dir.glob("*"))


def test_llm_checked_text_rejects_empty_and_max_tokens():
    def resp(text, fr):
        return types.SimpleNamespace(text=text, candidates=[types.SimpleNamespace(finish_reason=fr)])

    assert _checked_text(resp("ok", "FinishReason.STOP")) == "ok"
    for bad in (resp(None, "STOP"), resp("  ", "STOP"), resp("cut", "FinishReason.MAX_TOKENS")):
        with pytest.raises(ValueError):
            _checked_text(bad)


# ---- 3：空逐字稿、下載不完整 ----

def test_zero_segments_writes_no_transcript_and_removes_mp3(tmp_path, monkeypatch):
    cfg = Config("", tmp_path, 8, 8, "turbo", "", "", False, False)
    mp3 = tmp_path / "x.mp3"
    monkeypatch.setattr(tr, "audio_tmp_path", lambda code: mp3)
    monkeypatch.setattr(tr, "download_audio", lambda url, dest: dest.write_bytes(b"x"))

    class Empty:
        def transcribe(self, p):
            return []

    ep = Episode("g", "EP1", datetime(2026, 1, 1, tzinfo=timezone.utc), "http://x", "EP1")
    with pytest.raises(RuntimeError):
        tr.ensure_transcript(cfg, ep, Empty())
    assert not (tmp_path / "transcripts" / "EP1_transcript.txt").exists() and not mp3.exists()


class _Resp:
    def __init__(self, headers, chunks):
        self.headers, self.chunks = headers, chunks

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, n):
        yield from self.chunks


def test_download_content_length_mismatch_raises_and_deletes(tmp_path, monkeypatch, sleeps):
    monkeypatch.setattr(rf.requests, "get", lambda *a, **k: _Resp({"Content-Length": "10"}, [b"abc"]))
    dest = tmp_path / "a.mp3"
    with pytest.raises(IOError):
        rf.download_audio("http://x", dest)
    assert not dest.exists()


def test_download_ok_without_or_with_matching_length(tmp_path, monkeypatch):
    for headers in ({}, {"Content-Length": "3"}):
        monkeypatch.setattr(rf.requests, "get", lambda *a, h=headers, **k: _Resp(h, [b"abc"]))
        assert rf.download_audio("http://x", tmp_path / "a.mp3").read_bytes() == b"abc"


# ---- 4：episode_code 撞名／淨化 ----

DUP = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>EP721 | 新</title><guid>bbbbbbbb-1</guid><pubDate>Sat, 12 Dec 2026 07:00:00 +0000</pubDate><enclosure url="http://x/2.mp3" length="1" type="audio/mpeg"/></item>
<item><title>EP721 | 舊</title><guid>aaaaaaaa-1</guid><pubDate>Wed, 09 Dec 2026 07:00:00 +0000</pubDate><enclosure url="http://x/1.mp3" length="1" type="audio/mpeg"/></item>
</channel></rss>"""


def test_duplicate_ep_code_in_feed_second_gets_fallback():
    newer, older = parse_feed(DUP)
    assert older.episode_code == "EP721" and newer.episode_code == "20261212_bbbbbbbb"


def test_code_used_by_other_guid_in_state_gets_fallback():
    done = processed(BY_CODE["EP719"]).model_copy(update={"guid": "someone-else"})
    st = State(watermark_published_at=BY_CODE["EP719"].published_at.isoformat(), processed_episodes=[done])
    plan = plan_run(st, EPS, 8, 8)
    mine = next(e for e in plan.episodes if e.guid == BY_CODE["EP719"].guid)
    assert mine.episode_code == "20261107_00000000"


def test_fallback_code_is_sanitized():
    assert rf.make_episode_code("無", datetime(2026, 1, 2, tzinfo=timezone.utc), "a/b c:d?e!f") == "20260102_abcd"  # guid[:8]="a/b c:d?" 淨化後


# ---- 5：Grounding 429 先等再試 ----

class Flaky(FakeClient):
    def __init__(self, codes):
        super().__init__()
        self.codes = list(codes)

    def generate_grounded(self, model, prompt, system=""):
        self.prompts.append(prompt)
        if self.codes:
            raise GroundingUnavailable("x", self.codes.pop(0))
        return GroundedResult(self.BODY, [])


def test_grounding_429_waits_then_retries_grounded(tmp_path):
    cfg, st = _setup(tmp_path)
    waits = []
    p = mv.run_biweekly_report(cfg, Flaky([429]), "m", st, fetch=lambda t: {}, sleep=waits.append)
    assert waits == [60] and "未使用聯網驗證" not in p.read_text(encoding="utf-8")


def test_grounding_429_twice_downgrades(tmp_path):
    cfg, st = _setup(tmp_path)
    waits = []
    p = mv.run_biweekly_report(cfg, Flaky([429, 429]), "m", st, fetch=lambda t: {}, sleep=waits.append)
    assert waits == [60] and "未使用聯網驗證" in p.read_text(encoding="utf-8")


def test_grounding_403_downgrades_without_waiting(tmp_path):
    cfg, st = _setup(tmp_path)
    waits = []
    p = mv.run_biweekly_report(cfg, Flaky([403]), "m", st, fetch=lambda t: {}, sleep=waits.append)
    assert waits == [] and "未使用聯網驗證" in p.read_text(encoding="utf-8")


# ---- 6：429／503 長退避 ----

class HttpErr(Exception):
    def __init__(self, code):
        super().__init__(f"http {code}")
        self.code = code


def _flaky(n, code):
    left = [n]

    def f():
        if left[0] > 0:
            left[0] -= 1
            raise HttpErr(code)
        return "ok"

    return f


def test_with_retry_slow_errors_use_5_attempts_and_15s_backoff(sleeps):
    from src.llm import _SLOW

    assert with_retry(_flaky(4, 429), "x", **_SLOW) == "ok"
    assert sleeps == [15, 30, 60, 120]


def test_with_retry_other_errors_keep_3_attempts(sleeps):
    from src.llm import _SLOW

    with pytest.raises(HttpErr):
        with_retry(_flaky(9, 500), "x", **_SLOW)
    assert sleeps == [2, 4]


def test_generate_text_retries_503_with_long_backoff(sleeps):
    c = GeminiClient.__new__(GeminiClient)
    left = [3]

    def gen(**k):
        if left[0]:
            left[0] -= 1
            raise HttpErr(503)
        return types.SimpleNamespace(text="好", candidates=[types.SimpleNamespace(finish_reason="STOP")])

    c._client = types.SimpleNamespace(models=types.SimpleNamespace(generate_content=gen))
    assert c.generate_text("m", "p") == "好" and sleeps == [15, 30, 60]


# ---- 9：pending 失效 ----

def test_missing_pending_episode_skipped_report_still_made(tmp_path):
    cfg, st = _setup(tmp_path)
    (tmp_path / "episodes/EP701_structured.json").unlink()
    st.pending_for_biweekly.append("EP999")  # 無 processed 紀錄
    text = mv.run_biweekly_report(cfg, FakeClient(), "m", st, fetch=lambda t: {}).read_text(encoding="utf-8")
    assert "EP700, EP702, EP703" in text and "EP701" not in text.split("## 一")[0]


def test_all_pending_invalid_returns_none_and_prunes(tmp_path):
    cfg = Config("", tmp_path, 8, 8, "turbo", "", "", True, False)
    st = State(pending_for_biweekly=["EP1", "EP2"])
    assert mv.run_biweekly_report(cfg, FakeClient(), "m", st) is None
    assert st.pending_for_biweekly == []


def test_main_exit_0_when_all_pending_invalid(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "fetch_feed_bytes", lambda url: (FIXTURES / "feed.xml").read_bytes())

    class C:
        def __init__(self, k):
            pass

        def pick_model(self, *a):
            return "m"

    monkeypatch.setattr(app, "GeminiClient", C)
    newest = BY_CODE["EP720"]
    save_state(tmp_path, State(watermark_guid=newest.guid, watermark_published_at=newest.published_at.isoformat(),
                               processed_episodes=[processed(newest)], pending_for_biweekly=["EP720"]))
    cfg = Config("k", tmp_path, 8, 8, "turbo", "", "", True, False)
    assert app.run(cfg) == 0
    assert load_state(tmp_path).pending_for_biweekly == [] and load_state(tmp_path).last_biweekly_report is None


# ---- 10：有 watermark_guid 但無時間、processed 為空 ----

def test_watermark_guid_without_published_at_and_no_processed_is_treated_as_initial():
    plan = plan_run(State(watermark_guid="x"), EPS, 8, 8)
    assert plan.is_initial and len(plan.episodes) == 8 and plan.watermark.episode_code == "EP714"


# ---- 2026-12-15 code-review 修正 ----

def test_transient_read_error_aborts_report_keeps_pending(tmp_path, monkeypatch):
    cfg, st = _setup(tmp_path)
    before = list(st.pending_for_biweekly)
    real = Path.read_text

    def flaky(self, *a, **k):
        if self.name == "EP701_transcript.txt":
            raise OSError("Transport endpoint is not connected")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", flaky)
    with pytest.raises(OSError):
        mv.run_biweekly_report(cfg, FakeClient(), "m", st, fetch=lambda t: {})
    assert st.pending_for_biweekly == before


def test_source_link_title_escaped():
    out = mv.assemble_report("H", "## 一\nx <!--QUANT_TABLE-->", "T", [("Q3 [10-Q]", "https://e.com/a_(b)")])
    assert "- [Q3 \\[10-Q\\]](<https://e.com/a_(b)>)" in out


def test_structured_max_tokens_gives_up_without_retry(sleeps):
    calls = []

    def gen(**kw):
        calls.append(1)
        return types.SimpleNamespace(text='{"summary', candidates=[types.SimpleNamespace(finish_reason="MAX_TOKENS")])

    c = GeminiClient.__new__(GeminiClient)
    c._client = types.SimpleNamespace(models=types.SimpleNamespace(generate_content=gen))
    with pytest.raises(ValueError, match="MAX_TOKENS"):
        c.generate_structured("m", "p", mv.EpisodeAnalysis)
    assert len(calls) == 1 and sleeps == []


def test_resolve_source_url_follows_google_redirect_once():
    g = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"
    ok = lambda u, **k: types.SimpleNamespace(status_code=302, headers={"Location": "https://reuters.com/x"})
    boom = lambda u, **k: (_ for _ in ()).throw(OSError("net"))
    assert mv.resolve_source_url(g, head=ok) == "https://reuters.com/x"
    assert mv.resolve_source_url(g, head=boom) == g
    assert mv.resolve_source_url("https://other.com/a", head=boom) == "https://other.com/a"  # 非轉址不發請求


def test_report_episodes_sorted_by_published_at(tmp_path):
    cfg, st = _setup(tmp_path, n=3)
    for i, p in enumerate(st.processed_episodes):  # EP700/701/702 依序發布
        p.published_at = f"2026-12-0{i + 1}T00:00:00+00:00"
    st.pending_for_biweekly = ["EP701", "EP702", "EP700"]  # EP700 重跑後才完成
    text = mv.run_biweekly_report(cfg, FakeClient(), "m", st, fetch=lambda t: {}).read_text(encoding="utf-8")
    assert "EP700 ～ EP702（共 3 集：EP700, EP701, EP702）" in text
