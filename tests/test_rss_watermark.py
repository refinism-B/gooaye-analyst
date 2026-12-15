from datetime import timezone

from conftest import FIXTURES

from src.rss_fetcher import make_episode_code, parse_feed, plan_run
from src.schemas import ProcessedEpisode, State

EPS = parse_feed((FIXTURES / "feed.xml").read_bytes())
BY_CODE = {e.episode_code: e for e in EPS}


def guid(i: int) -> str:
    return f"00000000-0000-4000-8000-{i:012d}"


def processed(ep) -> ProcessedEpisode:
    return ProcessedEpisode(guid=ep.guid, episode_code=ep.episode_code, published_at=ep.published_at.isoformat())


def codes(plan) -> list[str]:
    return [e.episode_code for e in plan.episodes]


def test_parse_feed_sorted_newest_first_utc():
    assert len(EPS) == 12
    assert EPS[0].episode_code == "EP720"
    assert [e.published_at for e in EPS] == sorted((e.published_at for e in EPS), reverse=True)
    assert EPS[0].published_at.tzinfo == timezone.utc
    assert EPS[0].audio_url.endswith("/11.mp3")


def test_episode_code_fallback_for_special_episode():
    special = next(e for e in EPS if "特別企劃" in e.title)
    assert special.episode_code == "20261021_00000000"
    assert make_episode_code("無編號", special.published_at, "abcdef1234") == "20261021_abcdef12"


def test_initial_takes_latest_8_oldest_first_and_watermark_is_oldest():
    plan = plan_run(State(), EPS, initial_limit=8, max_per_run=8)
    assert plan.is_initial
    assert codes(plan) == ["EP714", "20261021_00000000", "EP715", "EP716", "EP717", "EP718", "EP719", "EP720"]
    assert plan.watermark.guid == guid(4) and plan.watermark.episode_code == "EP714"


def test_initial_respects_limit_smaller_than_max():
    plan = plan_run(State(), EPS, initial_limit=3, max_per_run=8)
    assert codes(plan) == ["EP718", "EP719", "EP720"] and plan.watermark.episode_code == "EP718"


def _state_with_watermark(done=()):
    wm = BY_CODE["EP714"]
    return State(
        watermark_guid=wm.guid,
        watermark_published_at=wm.published_at.isoformat(),
        processed_episodes=[processed(BY_CODE[c]) for c in done],
    )


def test_followup_includes_watermark_episode_itself_when_unprocessed():
    plan = plan_run(_state_with_watermark(), EPS, 8, 8)
    assert not plan.is_initial and plan.watermark is None
    assert codes(plan)[0] == "EP714" and len(plan.episodes) == 8


def test_followup_excludes_processed_and_ignores_older_than_watermark():
    st = _state_with_watermark(done=["EP714", "20261021_00000000", "EP715", "EP716", "EP717", "EP718"])
    assert codes(plan_run(st, EPS, 8, 8)) == ["EP719", "EP720"]


def test_followup_nothing_new():
    st = _state_with_watermark(done=[e.episode_code for e in EPS if e.published_at >= BY_CODE["EP714"].published_at])
    assert plan_run(st, EPS, 8, 8).episodes == []


def test_followup_caps_at_max_per_run_oldest_first():
    assert codes(plan_run(_state_with_watermark(), EPS, 8, 3)) == ["EP714", "20261021_00000000", "EP715"]


def test_not_initial_once_anything_processed_even_without_watermark():
    st = State(processed_episodes=[processed(BY_CODE["EP719"])])
    assert not st.is_initial
    # 無 watermark 時以最舊已處理集為下限，不會回溯到更舊集數
    assert codes(plan_run(st, EPS, 8, 8)) == ["EP720"]
