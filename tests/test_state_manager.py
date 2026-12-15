import os

import pytest

from src import state_manager as sm
from src.config import Config
from src.rss_fetcher import Episode
from src.schemas import ProcessedEpisode, State
from src.transcriber import ensure_transcript


def test_save_load_roundtrip_leaves_no_tmp(tmp_path):
    st = State(pending_for_biweekly=["EP1"])
    sm.save_state(tmp_path, st)
    assert sm.load_state(tmp_path) == st
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_load_missing_returns_default_without_writing(tmp_path):
    assert sm.load_state(tmp_path).is_initial
    assert list(tmp_path.iterdir()) == []


def test_failed_replace_keeps_old_file_and_cleans_tmp(tmp_path, monkeypatch):
    sm.save_state(tmp_path, State(pending_for_biweekly=["OLD"]))

    def boom(*a, **k):
        raise OSError("disk gone")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        sm.save_state(tmp_path, State(pending_for_biweekly=["NEW"]))
    monkeypatch.undo()
    assert sm.load_state(tmp_path).pending_for_biweekly == ["OLD"]
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_mark_processed_is_idempotent():
    st = State()
    ep = ProcessedEpisode(guid="g1", episode_code="EP1", published_at="2026-12-09")
    sm.mark_processed(st, ep)
    sm.mark_processed(st, ep)
    assert len(st.processed_episodes) == 1 and st.pending_for_biweekly == ["EP1"]


def test_existing_transcript_skips_download_and_transcribe(tmp_path, monkeypatch):
    cfg = Config("", tmp_path, 8, 8, "turbo", "", "", False, False)
    (tmp_path / "transcripts").mkdir()
    (tmp_path / "transcripts" / "EP1_transcript.txt").write_text("[00:01] x\n", encoding="utf-8")
    import src.transcriber as tr

    monkeypatch.setattr(tr, "download_audio", lambda *a: pytest.fail("should not download"))
    from datetime import datetime, timezone

    ep = Episode("g", "EP1 | t", datetime(2026, 1, 1, tzinfo=timezone.utc), "http://x/a.mp3", "EP1")
    out = ensure_transcript(cfg, ep, transcriber=None)
    assert out.read_text(encoding="utf-8") == "[00:01] x\n"
