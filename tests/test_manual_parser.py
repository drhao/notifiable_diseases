"""Regression tests for manual_scraper.parse_manual_text."""
from manual_scraper import parse_manual_text


def test_parse_manual_text_basic_sections():
    text = (
        "一、疾病概述\n這是一種急性疾病。\n"
        "二、致病原\n某病毒。\n"
        "三、流行病學\n全球分布。\n"
    )
    r = parse_manual_text(text)
    assert r["疾病概述"] == "這是一種急性疾病。"
    assert r["致病原"] == "某病毒。"
    assert r["流行病學"] == "全球分布。"


def test_parse_manual_text_header_with_english_parenthetical():
    """Headers like '一、疾病概述（Disease description）' should match."""
    text = "一、疾病概述（Disease description）\n內容\n"
    r = parse_manual_text(text)
    assert r["疾病概述"] == "內容"


def test_parse_manual_text_skips_footers():
    text = (
        "一、疾病概述\n第一行\n"
        "112 年修訂\n"
        "第二行\n"
        "二、致病原\n病原內容\n"
    )
    r = parse_manual_text(text)
    # the "年修訂" footer line is dropped, surrounding content is kept
    assert "第一行" in r["疾病概述"]
    assert "第二行" in r["疾病概述"]
    assert "年修訂" not in r["疾病概述"]
    assert r["致病原"] == "病原內容"


def test_parse_manual_text_empty():
    r = parse_manual_text("")
    assert all(v == "" for v in r.values())


# --- heading variants found in real manuals ---------------------------------

from manual_scraper import _has_sections, _keep_previous  # noqa: E402


def test_fake_bold_headings_are_recognised():
    # 布氏桿菌病: every heading glyph is drawn four times.
    text = ("一一一一、、、、 疾疾疾疾病病病病概概概概述述述述（（（（DDDDiiiisssseeeeaaaasssseeee））））\n"
            "人畜共通傳染病。\n"
            "二二二二、、、、致致致致病病病病原原原原\n"
            "布氏桿菌，劑量 100000 CFU。\n")
    out = parse_manual_text(text)
    assert out["疾病概述"] == "人畜共通傳染病。"
    assert out["致病原"] == "布氏桿菌，劑量 100000 CFU。"      # digits untouched


def test_chapter_style_headings_and_alias():
    # 新型A型流感: 第X節 headings, 傳染途徑 instead of 傳染方式, and a
    # compatibility ideograph (U+F9D1) standing in for 六.
    text = ("第一章 疾病概述 ..................... 1\n"      # table of contents: ignored
            "第二節 致病原\n動物流感病毒。\n"
            "第五節 傳染途徑\n接觸禽鳥。\n"
            "第六節 潛伏期\n1~10 日。\n"
            "第四章 疑似或確定病例及病例接觸者之處理\n這段不屬於任何已知章節。\n")
    out = parse_manual_text(text)
    assert out["致病原"] == "動物流感病毒。"
    assert out["傳染方式"] == "接觸禽鳥。"
    assert out["潛伏期"] == "1~10 日。"                       # closed by the unknown chapter
    assert out["疾病概述"] == ""


def test_first_non_empty_section_wins():
    text = ("一、流行病學\n二、傳染窩\n"                        # contents-style listing, empty
            "一、流行病學\n真正的內容。\n二、傳染窩\n野生水禽。\n"
            "一、流行病學\n後面章節的同名小標。\n")
    out = parse_manual_text(text)
    assert out["流行病學"] == "真正的內容。"
    assert out["傳染窩"] == "野生水禽。"


def test_manual_keep_previous():
    results = []
    old = {"name": "漢生病", "疾病概述": "x"}
    assert _keep_previous(results, old, "漢生病", "download error") is True
    assert results == [old]
    assert _keep_previous(results, None, "新手冊", "download error") is False
    assert results == [old]
    assert _has_sections(old) and not _has_sections({"name": "空", "疾病概述": " "})
