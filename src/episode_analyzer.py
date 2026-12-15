"""階段 3：單集摘要與結構化 JSON 抽取。"""
from __future__ import annotations

import json
import logging

from .config import Config
from .rss_fetcher import Episode
from .schemas import EpisodeAnalysis, ProcessedEpisode
from .state_manager import atomic_write_text

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是台灣美股研究助理，負責分析 Podcast「股癌」單集逐字稿（每行開頭為 [mm:ss] 或 [h:mm:ss] 時間戳）。
規則：
1. 所有文字欄位一律使用台灣繁體中文；ticker、公司英文名、財務術語縮寫保留原文。
2. 明確忽略開頭與中段的贊助業配內容（如 VPN、保健食品、生活用品），不得把業配品牌納入產業或股票標的。
3. 逐字稿是語音辨識結果，含同音錯字（例如「灰達」其實是「輝達 / NVDA」）。先依語意還原，再把台灣供應鏈與產業觀點對應到美股直接標的或代表性 ETF（mention_type 分別填 direct / supply_chain_proxy）。
4. 只列美股或美國上市 ETF 的代碼；台股代碼（如 2330）不要放進 us_stock_mentions。
5. 每筆 us_stock_mentions 與 sector_themes 的 timestamp 填逐字稿中的大約時間點（如 "23:15"），方便使用者回頭查證原話。
6. 只根據逐字稿內容，不要補充講者沒說過的觀點或數字。"""


def build_prompt(ep: Episode, transcript: str) -> str:
    return (
        f"集數：{ep.episode_code}\n標題：{ep.title}\n發布日期：{ep.published_at:%Y-%m-%d}\n\n"
        f"請分析以下完整逐字稿並依指定結構輸出。\n\n=== 逐字稿 ===\n{transcript}"
    )


def render_summary(a: EpisodeAnalysis, ep: Episode) -> str:
    """固定模板渲染，不呼叫 LLM。"""
    L = [f"# {ep.episode_code}：{ep.title}", "", f"- 發布日期：{ep.published_at:%Y-%m-%d}", "", "## 核心結論"]
    L += [f"- {b}" for b in a.summary_bullets]
    L += ["", "## 總經與大盤看法", a.macro_view, "", "## 講者心態與持股水位", a.sentiment_shift, "", "## 產業主題"]
    L += [f"- **{t.theme}**（約 {t.timestamp}）：{t.trend}；瓶頸：{t.bottleneck}" for t in a.sector_themes] or ["- （無）"]
    L += ["", "## 美股標的"]
    for s in a.us_stock_mentions:
        kind = "直接提及" if s.mention_type == "direct" else "供應鏈對應"
        L += [f"- **{s.ticker}**（{kind}／{s.stance}，約 {s.timestamp}）：{s.thesis}；催化劑／風險：{s.catalysts_or_risks}"]
    if not a.us_stock_mentions:
        L.append("- （無）")
    L += ["", "## QA 重點"] + ([f"- {q}" for q in a.qa_highlights] or ["- （無）"])
    return "\n".join(L) + "\n"


def process_episode(cfg: Config, client, model: str, ep: Episode, transcript: str) -> ProcessedEpisode:
    """分析並依序寫 structured.json、summary.md（皆原子寫入）；回傳可加入 state 的紀錄。"""
    analysis = client.generate_structured(model, build_prompt(ep, transcript), EpisodeAnalysis, SYSTEM_PROMPT)
    code = ep.episode_code
    json_rel, summary_rel = f"episodes/{code}_structured.json", f"episodes/{code}_summary.md"
    atomic_write_text(cfg.data_dir / json_rel, json.dumps(analysis.model_dump(), ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(cfg.data_dir / summary_rel, render_summary(analysis, ep))
    return ProcessedEpisode(
        guid=ep.guid,
        episode_code=code,
        title=ep.title,
        published_at=ep.published_at.isoformat(),
        transcript_path=f"transcripts/{code}_transcript.txt",
        summary_path=summary_rel,
        json_path=json_rel,
    )
