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
3. 逐字稿是語音辨識結果，含同音錯字（例如「灰達」其實是「輝達 / NVDA」）。先依語意還原講者說的公司與術語；只還原，不延伸。
4. 嚴格區分「具體標的」與「產業」，不得互相延伸：
   - us_stock_mentions 只列講者親口點名，並談到其業務、股價或投資看法的公司或 ETF；純粹舉例或閒聊帶到的不列。
   - 講者只講產業或族群（如「資安股」「設備股」）時，不得自行補上代表個股或 ETF，任何欄位都不得出現講者沒提到的公司。
   - 產業看法一律寫進 sector_themes；即使沒有點名任何標的，也要完整保留為講者對該產業的看法。
   - 講者只談單一公司（如只談 AVGO）時，看法只屬於那家公司，不得擴大成整個族群（如硬體股）的看法。
5. ticker 只填美國掛牌的股票或 ETF；講者點名的公司若有美國 ADR，用 ADR 代碼（如台積電填 TSM）。沒有美國掛牌的公司（如多數台股）不放進 us_stock_mentions，改寫進相關的 sector_themes，並註明講者談的是那家公司。
6. 產業資訊不分市場：講者談到台灣、日本、中國、歐美等任何市場的供需、價格、訂單、擴產、技術或政策，都要盡量完整保留在 sector_themes，不要因為不是美股就省略。
7. 每筆 us_stock_mentions 與 sector_themes 的 timestamp 填逐字稿中的大約時間點（如 "23:15"），方便使用者回頭查證原話。
8. 只根據逐字稿內容，不要補充講者沒說過的觀點、數字或心態。
9. 講者陳述的事件（如人事異動、調查、禁令、財報）若與你既有的知識不同，以逐字稿為準並照實寫出，不要淡化或改寫成你熟悉的版本。
10. 注意轉折與比較（「以前…但現在…」「理性上應該…但大家…」）：寫出講者最後的結論，不要只取前半句，也不要把他描述的市場行為當成他的主張。
11. 講者提到的市場傳聞（如砍單、加單）要寫進相關的 sector_themes，並註明是傳聞以及講者或其消息來源的判斷。
12. 講者談到自己買賣的標的但沒點名時，他說的本益比、漲跌幅與部位寫在 sector_themes 或 sentiment_shift，並註明講者沒有點名個股。
13. 評論要留在原本的對象上：講者對台股某個族群的評語，不得寫成對美股個股或美股同族群的評語。
14. 保留講者的確定程度：他說「說不定」「搞不好」「我猜」的內容要寫明是推測；假設情境、最差情境與傳聞分開寫，不要合併成一個數字區間。
15. 必寫講者的看法轉變（原本怎麼想、現在怎麼想、是否更確定）、結論的例外或失效條件，以及他對消息可信度的評論。
16. 講者用具體數字或門檻說明的公司風險（如負債比上限、損益兩平價、回本年限）要寫清楚，並寫明誰受害、誰受惠。
17. 漲跌方向與操作用詞照原話寫：「收斂漲幅」不可寫成「收斂跌幅」；「縮小／加大部位」不可寫成「降低／提高槓桿」，講者明說槓桿時才寫槓桿。輸出前逐一核對漲跌、增減、買賣的方向。
18. 因果與影響也照原話：講者說的是價格下修，就不要改寫成心理衝擊之類的其他影響。前後兩段若可能在講同一筆交易，不要自行拆成兩筆；不確定就註明。
19. 與投資無關的生活內容（如運動、遊戲、品酒、親子、家庭或感情）不寫進任何欄位；但從中引出的投資心法要保留。"""


def build_prompt(ep: Episode, transcript: str) -> str:
    return (
        f"集數：{ep.episode_code}\n標題：{ep.title}\n發布日期：{ep.published_at:%Y-%m-%d}\n\n"
        f"請分析以下完整逐字稿並依指定結構輸出。\n\n=== 逐字稿 ===\n{transcript}"
    )


def render_summary(a: EpisodeAnalysis, ep: Episode) -> str:
    """固定模板渲染，不呼叫 LLM。"""
    heading = ep.title if ep.episode_code in ep.title else f"{ep.episode_code}：{ep.title}"
    L = [f"# {heading}", "", f"- 發布日期：{ep.published_at:%Y-%m-%d}", "", "## 核心結論"]
    L += [f"- {b}" for b in a.summary_bullets]
    L += ["", "## 總經與大盤看法", a.macro_view, "", "## 講者心態與持股水位"]
    L += [f"- {x}" for x in a.sentiment_shift] or ["- （無）"]
    L += ["", "## 產業主題"]
    for t in a.sector_themes:
        L += [f"- **{t.theme}**（約 {t.timestamp}）", f"  - 看法：{t.trend}", f"  - 瓶頸：{t.bottleneck}"]
    if not a.sector_themes:
        L.append("- （無）")
    L += ["", "## 美股標的"]
    for s in a.us_stock_mentions:
        L += [f"- **{s.ticker}**（{s.stance}，約 {s.timestamp}）", f"  - 論點：{s.thesis}", f"  - 催化劑／風險：{s.catalysts_or_risks}"]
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
