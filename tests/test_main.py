import logging
from pathlib import Path

import main as app
from conftest import FIXTURES
from test_episode_analyzer import ANALYSIS

from src.config import Config
from src.state_manager import load_state


def cfg_for(tmp_path, dry_run=False) -> Config:
    return Config("fake-key", tmp_path, 8, 8, "turbo", "", "", False, dry_run)


def patch_feed(monkeypatch):
    monkeypatch.setattr(app, "fetch_feed_bytes", lambda url: (FIXTURES / "feed.xml").read_bytes())


def test_dry_run_lists_8_and_writes_nothing(tmp_path, monkeypatch, caplog):
    patch_feed(monkeypatch)
    cfg = Config("", tmp_path, 8, 8, "turbo", "", "", False, True)  # 無金鑰
    with caplog.at_level(logging.INFO):
        assert app.run(cfg) == 0
    assert "初次執行" in caplog.text and "預計處理 8 集" in caplog.text
    assert list(tmp_path.iterdir()) == []


class FakeClient:
    def __init__(self, key):
        pass

    def pick_model(self, tier, override, fallback):
        return "fake"

    def generate_structured(self, model, prompt, schema, system=""):
        return ANALYSIS


class FakeTranscriber:
    def __init__(self, name):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def test_failure_isolated_exit_1_then_rerun_picks_up_only_failed(tmp_path, monkeypatch):
    patch_feed(monkeypatch)
    monkeypatch.setattr(app, "GeminiClient", FakeClient)
    monkeypatch.setattr(app, "Transcriber", FakeTranscriber)
    fail = {"EP715"}

    def fake_ensure(cfg, ep, tr):
        if ep.episode_code in fail:
            raise RuntimeError("gpu boom")
        p = cfg.transcripts_dir / f"{ep.episode_code}_transcript.txt"
        p.write_text("[00:01] x\n", encoding="utf-8")
        return p

    reports = []
    monkeypatch.setattr(app, "ensure_transcript", fake_ensure)
    monkeypatch.setattr(app, "run_biweekly_report", lambda cfg, c, m, st: reports.append(list(st.pending_for_biweekly)) or Path("r"))

    cfg = cfg_for(tmp_path)
    assert app.run(cfg) == 1
    st = load_state(tmp_path)
    assert st.watermark_guid == "00000000-0000-4000-8000-000000000004"  # EP714 為最舊
    assert len(st.processed_episodes) == 7 and "EP715" not in st.pending_for_biweekly
    assert len(reports[0]) == 7 and st.pending_for_biweekly == [] and st.last_biweekly_report

    fail.clear()
    assert app.run(cfg) == 0
    st = load_state(tmp_path)
    assert len(st.processed_episodes) == 8 and st.pending_for_biweekly == ["EP715"] and len(reports) == 1


def test_main_returns_nonzero_on_unhandled_exception(monkeypatch):
    monkeypatch.setattr(app, "load_config", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert app.main() == 2


def _run_all(tmp_path, monkeypatch) -> Config:
    """處理完 fixture 內全部集數，之後再執行就沒有新集數。"""
    patch_feed(monkeypatch)
    monkeypatch.setattr(app, "GeminiClient", FakeClient)
    monkeypatch.setattr(app, "Transcriber", FakeTranscriber)
    monkeypatch.setattr(app, "run_biweekly_report", lambda *a: Path("r"))

    def fake_ensure(cfg, ep, tr):
        p = cfg.transcripts_dir / f"{ep.episode_code}_transcript.txt"
        p.write_text("[00:01] x\n", encoding="utf-8")
        return p

    monkeypatch.setattr(app, "ensure_transcript", fake_ensure)
    cfg = cfg_for(tmp_path)
    assert app.run(cfg) == 0
    return cfg


def test_site_built_even_without_new_episodes(tmp_path, monkeypatch):
    cfg = _run_all(tmp_path, monkeypatch)
    index = tmp_path / "site" / "index.html"
    index.unlink()
    assert app.run(cfg) == 0
    assert "t-NVDA" in index.read_text(encoding="utf-8")


def test_site_failure_returns_1_and_keeps_state_and_old_page(tmp_path, monkeypatch):
    cfg = _run_all(tmp_path, monkeypatch)
    index = tmp_path / "site" / "index.html"
    old, n = index.read_text(encoding="utf-8"), len(load_state(tmp_path).processed_episodes)

    def boom(cfg, state):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(app, "build_site", boom)
    assert app.run(cfg) == 1
    assert len(load_state(tmp_path).processed_episodes) == n == 8
    assert index.read_text(encoding="utf-8") == old


def _with_report(tmp_path, monkeypatch, verdicts_exist=False):
    cfg = _run_all(tmp_path, monkeypatch)
    rpt = cfg.reports_dir / "2026-12-10_biweekly_report.md"
    rpt.write_text("# t\n\n## 四、潛在布局與觀察清單\n- **NVDA**\n", encoding="utf-8")
    if verdicts_exist:
        (cfg.reports_dir / "2026-12-10_biweekly_report_verdicts.json").write_text('{"verdicts": []}', encoding="utf-8")
    calls = []
    monkeypatch.setattr(app, "extract_verdicts", lambda client, model, report: calls.append(report))
    return cfg, rpt, calls


def test_verdicts_extracted_for_latest_report_missing_json(tmp_path, monkeypatch):
    cfg, rpt, calls = _with_report(tmp_path, monkeypatch)
    assert app.run(cfg) == 0
    assert calls == [rpt]


def test_verdicts_skipped_when_json_exists(tmp_path, monkeypatch):
    cfg, _, calls = _with_report(tmp_path, monkeypatch, verdicts_exist=True)
    assert app.run(cfg) == 0
    assert calls == []


def test_verdict_failure_does_not_fail_run(tmp_path, monkeypatch):
    cfg, _, _ = _with_report(tmp_path, monkeypatch)

    def boom(client, model, report):
        raise RuntimeError("Gemini 掛了")

    monkeypatch.setattr(app, "extract_verdicts", boom)
    index = tmp_path / "site" / "index.html"
    index.unlink()
    assert app.run(cfg) == 0
    assert index.exists()
