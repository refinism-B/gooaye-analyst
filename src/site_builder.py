"""把雙週報告、單集摘要與各標的歷次看法產生成單一 HTML 檔，供 apps_script/Code.gs 顯示。"""
from __future__ import annotations

import logging
import re
from html import escape
from pathlib import Path

from markdown_it import MarkdownIt

from .config import Config
from .schemas import State, StockVerdict
from .site_data import STANCE_LABEL, VERDICT_LABEL, Appearance, EpisodeDoc, ReportDoc, SiteData, extract_watchlist, load_site_data, report_header
from .state_manager import atomic_write_text

log = logging.getLogger(__name__)

TEMPLATE = Path(__file__).with_name("site_template.html")


# ---------- Markdown（LLM 文字不可信：停用原始 HTML 與圖片，連結只收 http／https） ----------

def _text(renderer, tokens, idx, options, env) -> str:
    return re.sub(r"&lt;br\s*/?&gt;", "<br>", escape(tokens[idx].content), flags=re.IGNORECASE)


def _bold(state, silent: bool) -> bool:
    """直接配對 **…**。CommonMark 的規則在標點緊鄰中文字時（如 **「看多」**的）會配錯或不配對。"""
    src, start = state.src, state.pos + 2
    if not src.startswith("**", state.pos):
        return False
    end = src.find("**", start, state.posMax)
    while end > 0 and src[end - 1] == "\\":  # 跳過已跳脫的 \*\*
        end = src.find("**", end + 1, state.posMax)
    if end <= start or src[start].isspace() or src[end - 1].isspace():
        return False
    if src.startswith("***", end) and end + 3 <= state.posMax:  # ***粗斜體***：多的 * 留給內層
        end += 1
    if not silent:
        pos_max = state.posMax
        state.push("strong_open", "strong", 1)
        state.pos, state.posMax = start, end
        state.md.inline.tokenize(state)
        state.posMax = pos_max
        state.push("strong_close", "strong", -1)
    state.pos = end + 2
    return True


def _link_open(renderer, tokens, idx, options, env) -> str:
    tokens[idx].attrSet("target", "_blank")
    tokens[idx].attrSet("rel", "noopener noreferrer")
    return renderer.renderToken(tokens, idx, options, env)


_md = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
_md.validateLink = lambda url: url.startswith(("http://", "https://"))
_md.inline.ruler.before("emphasis", "bold_cjk", _bold)
_md.add_render_rule("text", _text)
_md.add_render_rule("link_open", _link_open)
_md.add_render_rule("table_open", lambda *a: '<div class="table-wrap"><table>\n')
_md.add_render_rule("table_close", lambda *a: "</table></div>\n")


def render_markdown(text: str) -> str:
    return _md.render(text)


# ---------- 頁面 ----------

def _section(sid: str, nav: str, *parts: str) -> str:
    return f'<section id="{escape(sid)}" data-nav="{nav}" hidden>\n' + "\n".join(parts) + "\n</section>"


def _link(sid: str, label: str) -> str:
    return f'<a href="#{escape(sid)}">{escape(label)}</a>'


def _muted(text: str) -> str:
    return f'<div class="muted">{escape(text)}</div>'


def _back(sid: str, label: str) -> str:
    return f"<p>{_link(sid, '← ' + label)}</p>"


def _row(*parts: str) -> str:
    return '<div class="row">' + "".join(parts) + "</div>"


def _stance(a: Appearance) -> str:
    return STANCE_LABEL[a.stance] + "".join(f'<span class="tag">{escape(t)}</span>' for t in a.tags)


def _report_label(r: ReportDoc) -> str:
    return r.day if r.id == r.day else f"{r.day}（第 {r.id.rsplit('-', 1)[1]} 份）"


def _changes(report: ReportDoc, stocks: dict[str, list[Appearance]]) -> str:
    """本期各標的的看法；本期之前提過者，最前面附上一次的立場供對照。"""
    rows = []
    for ticker, history in stocks.items():
        current = [i for i, a in enumerate(history) if a.episode.code in report.codes]
        if not current:
            continue
        lines = [f"<div>{escape(history[i].episode.code)} {_stance(history[i])}</div>" for i in current]
        if current[0] > 0:
            prev = history[current[0] - 1]
            lines.insert(0, _muted(f"{prev.episode.code} {STANCE_LABEL[prev.stance]}"))
        rows.append(_row(_link(f"t-{ticker}", ticker), *lines))
    return "<h2>本期標的變化</h2>\n" + "\n".join(rows) if rows else ""


def _newer_notice(report: ReportDoc, data: SiteData) -> str:
    """報告之後又有新集數時提醒，避免把報告當時的立場當成現在的。"""
    covered = [e.index for e in data.episodes if e.code in report.codes]
    newer = [e for e in data.episodes if covered and e.index > max(covered)]
    if not newer:
        return ""
    out = f"<p>此報告之後另有 {len(newer)} 集未納入：{'、'.join(_link(f'e-{e.code}', e.code) for e in newer)}</p>"
    changed = []
    for ticker, history in data.stocks.items():
        in_report = [a for a in history if a.episode.code in report.codes]
        last = history[-1]
        if in_report and last.episode.index > max(covered) and last.stance != in_report[-1].stance:
            change = f"{STANCE_LABEL[in_report[-1].stance]} → {STANCE_LABEL[last.stance]}"
            changed.append(f'{_link(f"t-{ticker}", ticker)}<span class="tag">{change}</span>（{escape(last.episode.code)}）')
    if changed:
        out += f"<p>其中立場已改變：{'、'.join(changed)}</p>"
    return f'<div class="notice">{out}</div>'


def _home(data: SiteData) -> str:
    if data.reports:
        r = data.reports[0]
        watchlist = extract_watchlist(r.text)
        content = f"{report_header(r.text)}\n\n{watchlist}" if watchlist else r.text  # 找不到第四章就放整份
        return _section(
            "home", "home", "<h1>最新雙週報告</h1>" if watchlist else "", _newer_notice(r, data), render_markdown(content),
            _changes(r, data.stocks), f"<p>{_link(f'r-{r.id}', '看完整報告')}</p>",
        )
    if data.episodes:
        return _section("home", "home", "<p>尚無雙週報告，先顯示最新單集摘要。</p>", render_markdown(data.episodes[-1].summary_md))
    return _section("home", "home", "<h1>尚無內容</h1>", "<p>處理完第一集後，這裡會顯示摘要。</p>")


def _reports(data: SiteData) -> list[str]:
    rows = [_row(_link(f"r-{r.id}", _report_label(r)), _muted("涵蓋 " + "、".join(r.codes)) if r.codes else "") for r in data.reports]
    out = [_section("reports", "reports", "<h1>歷期雙週報告</h1>", *(rows or ["<p>尚無報告。</p>"]))]
    return out + [_section(f"r-{r.id}", "reports", _back("reports", "歷期雙週報告"), render_markdown(r.text)) for r in data.reports]


def _episodes(data: SiteData) -> list[str]:
    newest = data.episodes[::-1]
    rows = [_row(_link(f"e-{e.code}", e.title), _muted(f"{e.published:%Y-%m-%d}")) for e in newest]
    out = [_section("episodes", "episodes", "<h1>單集摘要</h1>", *(rows or ["<p>尚無單集。</p>"]))]
    return out + [_section(f"e-{e.code}", "episodes", _back("episodes", "單集摘要"), render_markdown(e.summary_md)) for e in newest]


def _last_seen(e: EpisodeDoc) -> str:
    return f"最後提及：{e.code}（{e.published:%Y/%m/%d}）"


def _verdict_tag(v: StockVerdict, report: ReportDoc) -> str:
    return f'<span class="tag v-{v.group}" title="現況評估（{report.day} 報告）">{VERDICT_LABEL[v.group]}</span>'


def _verdict_line(ticker: str, data: SiteData) -> str:
    r = data.verdict_report
    if r is None:
        return ""
    if (v := data.verdicts.get(ticker)) is None:
        return _muted("現況評估：最新報告未評估此標的")
    return f"<p>現況評估（{_link(f'r-{r.id}', f'{r.day} 報告')}）：{_verdict_tag(v, r)}　{escape(v.reason)}</p>"


def _stock_page(ticker: str, history: list[Appearance], data: SiteData) -> str:
    codes = {a.episode.code for a in history}
    related = [_link(f"r-{r.id}", _report_label(r)) for r in data.reports if codes & set(r.codes)]
    parts = [_back("stocks", "標的"), f"<h1>{escape(ticker)}</h1>", _verdict_line(ticker, data),
             f"<p>{escape(_last_seen(history[-1].episode))}</p>"]
    if related:
        parts.append(f"<p>相關雙週報告：{'、'.join(related)}</p>")
    for a in reversed(history):
        e = a.episode
        parts.append(f"<h2>{_link(f'e-{e.code}', e.code)}，{e.published:%Y-%m-%d}：{_stance(a)}</h2>")
        for m in a.mentions:
            stance = f"<p>立場：{STANCE_LABEL[m.stance]}</p>" if len(a.mentions) > 1 else ""  # 單筆時標題已寫
            parts.append(
                f"{stance}<p>論點：{escape(m.thesis)}</p>"
                f"<p>催化劑／風險：{escape(m.catalysts_or_risks)}</p>" + _muted(f"出處 {e.code} {m.timestamp}")
            )
    return _section(f"t-{ticker}", "stocks", *parts)


def _stock_row(ticker: str, last: Appearance, data: SiteData) -> str:
    """data-* 供版型內的 JS 搜尋、篩選與排序。"""
    v = data.verdicts.get(ticker)
    return (
        f'<div class="row" data-ticker="{escape(ticker)}" data-stance="{last.stance}" data-seen="{last.episode.index}"'
        f' data-verdict="{v.group if v else "none"}">'
        f'{_link(f"t-{ticker}", ticker)}<span class="tag {last.stance}">{STANCE_LABEL[last.stance]}</span>'
        f'{_verdict_tag(v, data.verdict_report) if v else ""}'
        f"{_muted(_last_seen(last.episode))}</div>"
    )


def _checks(name: str, title: str, hint: str, options: dict[str, str]) -> str:
    boxes = "".join(f'<label><input type="checkbox" name="{name}" value="{k}"> {v}</label>' for k, v in options.items())
    return f'<div role="group" aria-label="只看這些{title}（{hint}）"><span class="muted">{title}：</span>{boxes}</div>'


def _stock_tools(data: SiteData) -> str:
    checks = _checks("stance", "講者看法", "不勾選為全部", STANCE_LABEL)
    if data.verdict_report is not None:
        checks += _checks("verdict", "現況評估", f"{data.verdict_report.day} 報告；不勾選為全部", VERDICT_LABEL | {"none": "未評估"})
    return (
        '<div id="stock-tools">'
        '<input type="search" aria-label="搜尋標的代號" placeholder="搜尋代號，如 NVDA, MU" autocomplete="off" autocapitalize="characters" spellcheck="false">'
        '<select aria-label="排序"><option value="-1">最後提及：新到舊</option><option value="1">最後提及：舊到新</option></select>'
        f"{checks}</div>"
    )


def _stocks(data: SiteData) -> list[str]:
    rows = [_stock_row(t, h[-1], data) for t, h in data.stocks.items()]
    content = [_stock_tools(data), '<div id="stock-rows">', *rows, "</div>", '<p id="stock-empty" role="status"></p>'] if rows else ["<p>尚無標的。</p>"]
    out = [_section("stocks", "stocks", "<h1>標的</h1>", *content)]
    return out + [_stock_page(t, h, data) for t, h in data.stocks.items()]


def _sectors(data: SiteData) -> str:
    parts = ["<h1>產業看法</h1>"]
    for e in reversed(data.episodes):
        if not e.analysis.sector_themes:
            continue
        parts.append(f"<h2>{_link(f'e-{e.code}', e.code)}，{e.published:%Y-%m-%d}</h2>")
        for t in e.analysis.sector_themes:
            parts.append(
                f"<h3>{escape(t.theme)}</h3><p>{escape(t.trend)}</p><p>瓶頸：{escape(t.bottleneck)}</p>"
                + _muted(f"出處 {e.code} {t.timestamp}")
            )
    if len(parts) == 1:
        parts.append("<p>尚無產業看法。</p>")
    return _section("sectors", "sectors", *parts)


def render_site(data: SiteData) -> str:
    body = "\n".join([_home(data), *_reports(data), *_episodes(data), *_stocks(data), _sectors(data)])
    return TEMPLATE.read_text(encoding="utf-8").replace("{{BODY}}", body)


def build_site(cfg: Config, state: State) -> Path:
    data = load_site_data(cfg, state)
    path = cfg.site_dir / "index.html"
    atomic_write_text(path, render_site(data))
    log.info("網站已更新：%d 份報告、%d 集、%d 檔標的", len(data.reports), len(data.episodes), len(data.stocks))
    return path
