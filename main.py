"""流程總調度：RSS -> 轉錄 -> 單集分析 -> 雙週報告 -> 閱讀網站。python -u main.py"""
from __future__ import annotations

import logging
import sys

from src.config import (
    FALLBACK_MODEL,
    RSS_URL,
    Config,
    load_config,
)
from src.episode_analyzer import process_episode
from src.llm import GeminiClient
from src.market_verifier import extract_verdicts, run_biweekly_report, should_run_biweekly, today_taipei
from src.rss_fetcher import RunPlan, fetch_feed_bytes, parse_feed, plan_run
from src.site_builder import build_site
from src.site_data import latest_report_path, verdicts_path
from src.state_manager import load_state, mark_processed, save_state
from src.transcriber import Transcriber, ensure_transcript

log = logging.getLogger("main")


def setup_logging() -> None:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
        force=True,
    )


def print_plan(plan: RunPlan, cfg: Config) -> None:
    mode = "初次執行（往回抓最新集數）" if plan.is_initial else "後續執行（補跑 watermark 之後尚未處理的集數）"
    log.info("[DRY_RUN] 模式：%s", mode)
    if plan.watermark:
        log.info("[DRY_RUN] 將鎖定 watermark：%s（%s）", plan.watermark.episode_code, plan.watermark.published_at.isoformat())
    log.info("[DRY_RUN] 預計處理 %d 集（由舊到新，上限 %d）：", len(plan.episodes), cfg.max_episodes_per_run)
    for i, e in enumerate(plan.episodes, 1):
        log.info("[DRY_RUN]  %d. %s  %s  %s", i, e.episode_code, e.published_at.strftime("%Y-%m-%d"), e.title)
    log.info("[DRY_RUN] 未下載音檔、未寫入 state。")


def run(cfg: Config) -> int:
    state = load_state(cfg.data_dir)
    episodes = parse_feed(fetch_feed_bytes(RSS_URL))
    log.info("RSS 共 %d 集", len(episodes))
    plan = plan_run(state, episodes, cfg.initial_backfill_limit, cfg.max_episodes_per_run)

    if cfg.dry_run:
        print_plan(plan, cfg)
        return 0

    cfg.require_api_key()
    for d in (cfg.transcripts_dir, cfg.episodes_dir, cfg.reports_dir):
        d.mkdir(parents=True, exist_ok=True)

    if plan.is_initial and plan.watermark:
        # 處理前先鎖定歷史下限，第一輪中途失敗時下限仍固定
        state.watermark_guid = plan.watermark.guid
        state.watermark_published_at = plan.watermark.published_at.isoformat()
        state.initial_backfill_limit = cfg.initial_backfill_limit
        save_state(cfg.data_dir, state)
        log.info("初次執行：watermark = %s", plan.watermark.episode_code)

    log.info("本輪待處理 %d 集：%s", len(plan.episodes), [e.episode_code for e in plan.episodes])
    failed: list[str] = []
    client = None
    episode_model = ""
    if plan.episodes:
        client = GeminiClient(cfg.gemini_api_key)
        episode_model = client.pick_model("flash", cfg.episode_model, FALLBACK_MODEL)
        with Transcriber(cfg.whisper_model) as transcriber:
            for ep in plan.episodes:
                try:
                    log.info("=== 處理 %s %s ===", ep.episode_code, ep.title)
                    tpath = ensure_transcript(cfg, ep, transcriber)
                    done = process_episode(cfg, client, episode_model, ep, tpath.read_text(encoding="utf-8"))
                    mark_processed(state, done)
                    save_state(cfg.data_dir, state)
                    log.info("%s 完成", ep.episode_code)
                except Exception:  # noqa: BLE001 - 單集失敗隔離，下次執行自動重跑
                    log.exception("%s 處理失敗，略過（下次執行會重跑）", ep.episode_code)
                    failed.append(ep.episode_code)

    report_failed = False
    n_pending = len(state.pending_for_biweekly)
    if should_run_biweekly(n_pending, cfg.force_biweekly):
        log.info("階段 4：產出雙週報告（pending %d 集）", n_pending)
        try:
            client = client or GeminiClient(cfg.gemini_api_key)
            # 用 flash：Gemini 已無穩定版 Pro（2.5-pro 淘汰後自動轉到 3.8-flash）
            model = client.pick_model("flash", cfg.verifier_model, FALLBACK_MODEL)
            if run_biweekly_report(cfg, client, model, state) is None:
                save_state(cfg.data_dir, state)  # pending 全部失效已剔除；不算失敗，避免每週永久失敗
            else:
                state.pending_for_biweekly = []
                state.last_biweekly_report = today_taipei().isoformat()
                save_state(cfg.data_dir, state)
        except Exception:  # noqa: BLE001 - pending 保留，下次重試
            log.exception("雙週報告失敗，pending 保留")
            report_failed = True
    else:
        log.info("階段 4 略過：pending %d 集（未達 4 集且未強制）", n_pending)

    # 最新報告沒有現況評估就抽（新報告、上次失敗、既有報告補抽同一條路）；失敗不算本輪失敗，下次再試
    rpt = latest_report_path(cfg.reports_dir)
    if rpt and not verdicts_path(rpt).exists():
        try:
            client = client or GeminiClient(cfg.gemini_api_key)
            extract_verdicts(client, client.pick_model("flash", cfg.verifier_model, FALLBACK_MODEL), rpt)
        except Exception:  # noqa: BLE001
            log.exception("現況評估抽取失敗，下次執行重試")

    site_failed = False
    try:
        build_site(cfg, state)
    except Exception:  # noqa: BLE001 - 網站可隨時重建，不影響已完成的分析與 state
        log.exception("網站產生失敗，保留舊網頁")
        site_failed = True

    if failed or report_failed or site_failed:
        log.error("本輪結束，有失敗：集數 %s；雙週報告失敗=%s；網站失敗=%s", failed, report_failed, site_failed)
        return 1
    log.info("本輪完成。")
    return 0


def main() -> int:
    setup_logging()
    try:
        return run(load_config())
    except Exception:  # noqa: BLE001
        log.exception("未處理的例外")
        return 2


if __name__ == "__main__":
    sys.exit(main())
