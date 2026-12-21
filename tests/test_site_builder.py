import re

import pytest
from test_site_data import make_data, verdict_json

from src.site_builder import build_site, render_markdown, render_site
from src.site_data import load_site_data

REPORT = """# 股癌雙週美股驗證報告

- 涵蓋集數：EP2 ～ EP3（共 2 集：EP2, EP3）
- 產出日期：2026-12-10

> 免責聲明：本報告為資訊整理

## 一、跨週主軸
主軸內容

## 四、潛在布局與觀察清單
- 觀察重點
"""
EPS = [
    ("EP1", "2026-11-01", [("NVDA", "bullish")]), ("EP2", "2026-11-04", [("MU", "neutral")]),
    ("EP3", "2026-11-08", [("NVDA", "cautious")]),
]


def site(tmp_path, eps=EPS, report=REPORT) -> str:
    reports = [("2026-12-10_biweekly_report.md", report)] if report else []
    return render_site(load_site_data(*make_data(tmp_path, eps, reports)))


def section(html: str, sid: str) -> str:
    return re.search(rf'<section id="{re.escape(sid)}".*?</section>', html, re.DOTALL).group()


def test_markdown_cjk_bold_and_br():
    assert "<strong>「看多」</strong>的理由" in render_markdown("**「看多」**的理由")
    out = render_markdown("| a |\n|---|\n| 1<br>2 |\n")
    assert "1<br>2" in out and 'class="table-wrap"' in out


@pytest.mark.parametrize("src, want", [
    ("**輝達（NVDA）**與**美光（MU）**都漲", "<strong>輝達（NVDA）</strong>與<strong>美光（MU）</strong>都漲"),
    ("**「看多」**改為**「謹慎」**", "<strong>「看多」</strong>改為<strong>「謹慎」</strong>"),
    ("**講者觀點：**看多，但認為**短線過熱**，", "<strong>講者觀點：</strong>看多，但認為<strong>短線過熱</strong>，"),
    ("**毛利率 75%（`EP719 23:15`）**仍在高檔", "<strong>毛利率 75%（<code>EP719 23:15</code>）</strong>仍在高檔"),
    ("***重點***與 2 ** 3", "<strong><em>重點</em></strong>與 2 ** 3"),
    (r"\*\*原文\*\*", "**原文**"),
    ("**[路透](https://r.com)**報導", '<strong><a href="https://r.com" target="_blank" rel="noopener noreferrer">路透</a></strong>報導'),
])
def test_markdown_bold_next_to_cjk(src, want):
    assert render_markdown(src) == f"<p>{want}</p>\n"


def test_markdown_uppercase_br():
    assert "1<br>2" in render_markdown("| a |\n|---|\n| 1<BR/>2 |\n")


def test_markdown_blocks_untrusted():
    out = render_markdown("<script>x</script> [a](javascript:x) ![p](https://e.com/p.png) [ok](https://r.com)")
    assert "<script" not in out and 'href="javascript' not in out and "<img" not in out
    assert '<a href="https://r.com" target="_blank" rel="noopener noreferrer">ok</a>' in out


def test_json_and_title_text_escaped(tmp_path):
    cfg, state = make_data(tmp_path, EPS)
    evil = "<img src=x onerror=1>"
    for p in state.processed_episodes:
        p.title = evil
        f = tmp_path / p.json_path
        f.write_text(f.read_text(encoding="utf-8").replace("論點", evil).replace("產業", evil), encoding="utf-8")
    html = render_site(load_site_data(cfg, state))
    assert "<img" not in html and "&lt;img" in html


def test_home_shows_watchlist_then_changes(tmp_path):
    home = section(site(tmp_path), "home")
    assert home.index("觀察重點") < home.index("本期標的變化")
    assert "主軸內容" not in home and "免責聲明" in home
    assert "EP1" in home and "看多 → 謹慎" in home and "相隔 2 集" in home


def test_home_changes_only_cover_report_period(tmp_path):
    eps = [*EPS, ("EP4", "2026-11-11", [("TSM", "bullish"), ("NVDA", "bullish")])]
    home = section(site(tmp_path, eps), "home")
    changes = home[home.index("本期標的變化"):]
    assert "TSM" not in changes and "EP4" not in changes and "EP3" in changes


def test_home_flags_episodes_after_report(tmp_path):
    eps = [*EPS, ("EP4", "2026-11-11", [("NVDA", "bearish"), ("MU", "neutral")]), ("EP5", "2026-11-15", [])]
    home = section(site(tmp_path, eps), "home")
    notice = home[:home.index("觀察重點")]
    assert "此報告之後另有 2 集未納入" in notice and 'href="#e-EP4"' in notice and 'href="#e-EP5"' in notice
    assert "謹慎 → 看空" in notice and 'href="#t-NVDA"' in notice and "t-MU" not in notice


def test_home_no_notice_when_report_is_current(tmp_path):
    assert "未納入" not in section(site(tmp_path), "home")


def test_home_without_chapter_four_shows_full_report(tmp_path):
    home = section(site(tmp_path, report=REPORT.split("## 四")[0]), "home")
    assert "主軸內容" in home


def test_home_unparseable_codes_hides_changes(tmp_path):
    html = site(tmp_path, report=REPORT.replace("共 2 集：", ""))
    assert "本期標的變化" not in section(html, "home")
    assert "主軸內容" in section(html, "r-2026-12-10")


def test_home_no_report_shows_latest_episode(tmp_path):
    home = section(site(tmp_path, report=None), "home")
    assert "尚無雙週報告" in home and "EP3 重點" in home and "EP2 重點" not in home


def test_empty_state_renders(tmp_path):
    assert "尚無內容" in section(site(tmp_path, eps=[], report=None), "home")


def test_all_history_reachable(tmp_path):
    cfg, state = make_data(tmp_path, EPS, [
        ("2026-12-10_biweekly_report.md", REPORT), ("2026-11-26_biweekly_report.md", REPORT)])
    html = render_site(load_site_data(cfg, state))
    ids = re.findall(r'id="([^"]+)"', html)
    links = set(re.findall(r'href="#([^"]+)"', html))
    pages = {"r-2026-12-10", "r-2026-11-26", "e-EP1", "e-EP2", "e-EP3", "t-NVDA", "t-MU"}
    assert links <= set(ids) and pages <= links and len(ids) == len(set(ids))


def test_stock_page(tmp_path):
    page = section(site(tmp_path), "t-NVDA")
    assert "最後提及：EP3（2026/11/08）" in page and page.index("EP3 NVDA 論點") < page.index("EP1 NVDA 論點")
    assert 'href="#r-2026-12-10"' in page and "EP3 23:15" in page


def test_stock_list_rows_and_tools(tmp_path):
    page = section(site(tmp_path), "stocks")
    assert '<div class="row" data-ticker="NVDA" data-stance="cautious" data-seen="2" data-verdict="none">' in page
    assert '<span class="tag cautious">謹慎</span>' in page and '<span class="tag neutral">中性</span>' in page
    assert re.findall(r'type="checkbox" name="stance" value="(\w+)"', page) == ["bullish", "bearish", "neutral", "cautious"]
    assert 'name="verdict"' not in page  # 沒有評估資料時不出現評估篩選


def test_stock_list_empty_has_no_tools(tmp_path):
    page = section(site(tmp_path, eps=[], report=None), "stocks")
    assert "尚無標的" in page and "stock-tools" not in page


def test_sector_page_newest_first(tmp_path):
    page = section(site(tmp_path), "sectors")
    assert page.index("EP3 產業") < page.index("EP1 產業") and "EP3 08:20" in page


def test_no_transcript_or_external_resource(tmp_path):
    html = site(tmp_path)
    assert "逐字稿原文" not in html and "{{" not in html
    assert not re.search(r'(?:src|@import|url\()\s*=?\s*["\']?https?:', html)


def test_build_site_writes_file(tmp_path):
    cfg, state = make_data(tmp_path, EPS)
    assert build_site(cfg, state) == tmp_path / "site" / "index.html"
    assert "EP3 重點" in (tmp_path / "site" / "index.html").read_text(encoding="utf-8")


def site_v(tmp_path, *items) -> str:
    reports = [("2026-12-10_biweekly_report.md", REPORT), ("2026-12-10_biweekly_report_verdicts.json", verdict_json(*items))]
    return render_site(load_site_data(*make_data(tmp_path, EPS, reports)))


def test_stock_row_has_verdict_tag_and_attr(tmp_path):
    page = section(site_v(tmp_path, ("NVDA", "overextended")), "stocks")
    nvda = re.search(r'<div class="row" data-ticker="NVDA".*?</div>', page).group()
    mu = re.search(r'<div class="row" data-ticker="MU".*?</div>', page).group()
    assert 'data-verdict="overextended"' in nvda and "短線漲多" in nvda
    assert 'data-verdict="none"' in mu and not any(x in mu for x in ("位階合理", "短線漲多", "風險升高"))


def test_stock_tools_has_two_filter_groups(tmp_path):
    page = section(site_v(tmp_path, ("NVDA", "overextended")), "stocks")
    assert len(re.findall(r'name="stance"', page)) == 4
    assert re.findall(r'type="checkbox" name="verdict" value="(\w+)"', page) == ["reasonable", "overextended", "risk", "none"]


def test_stock_page_shows_verdict_date_and_reason(tmp_path):
    html = site_v(tmp_path, ("NVDA", "overextended"))
    nvda, mu = section(html, "t-NVDA"), section(html, "t-MU")
    assert "現況評估（2026-12-10 報告）" in nvda and "短線漲多" in nvda and "NVDA 理由" in nvda
    assert 'href="#r-2026-12-10"' in nvda
    assert "2026-12-10 報告未評估此標的" in mu


def test_stock_page_without_verdicts_has_no_section(tmp_path):
    assert "現況評估" not in section(site(tmp_path), "t-NVDA")


def test_verdict_reason_escaped(tmp_path):
    reports = [("2026-12-10_biweekly_report.md", REPORT), ("2026-12-10_biweekly_report_verdicts.json",
               '{"verdicts": [{"ticker": "NVDA", "group": "risk", "reason": "<script>x</script>"}]}')]
    html = render_site(load_site_data(*make_data(tmp_path, EPS, reports)))
    assert "&lt;script&gt;x" in html and "<script>x" not in html


def test_fallback_report_named_by_date_not_latest(tmp_path):
    reports = [("2026-11-26_biweekly_report.md", REPORT), ("2026-11-26_biweekly_report_verdicts.json", verdict_json(("NVDA", "risk"))),
               ("2026-12-10_biweekly_report.md", REPORT)]
    html = render_site(load_site_data(*make_data(tmp_path, EPS, reports)))
    mu = section(html, "t-MU")
    assert "2026-11-26 報告未評估此標的" in mu and "最新報告" not in mu


def test_stock_list_shows_verdict_report_date(tmp_path):
    page = section(site_v(tmp_path, ("NVDA", "overextended")), "stocks")
    assert '<span class="muted">現況評估（2026-12-10 報告）：</span>' in page
