"""Structured 檢體採檢送驗事項 tables (sampling_tables.py) and sentence re-joining."""
import zipfile

import pytest

import scraper
from check_coverage import quality_issues
from data_parser import join_wrapped_lines, parse_disease_content
from sampling_tables import (TABLES_VERSION, _Cell, _without_underlines, clean_cell,
                             extract_sampling_tables, is_sampling_header, stitch)

HEADER = ["傳染病\n名稱", "採檢項目", "採檢目的", "採檢時間", "注意事項"]


def grid(*rows):
    return [[c if isinstance(c, _Cell) else _Cell(c) for c in row] for row in rows]


# --- tables -----------------------------------------------------------------

def test_merged_cells_are_repeated_in_every_row():
    name = _Cell("登革\n熱")
    tables = stitch([grid(HEADER, [name, "血清", "抗體檢\n測", "急性期", "a"],
                          [name, "尿液", "抗體檢\n測", "恢復期", "b"])])
    assert tables == [{"columns": ["傳染病名稱", "採檢項目", "採檢目的", "採檢時間", "注意事項"],
                       "rows": [["登革熱", "血清", "抗體檢測", "急性期", "a"],
                                ["登革熱", "尿液", "抗體檢測", "恢復期", "b"]]}]


def test_merged_cell_running_over_a_page_break_fills_all_its_rows():
    blank = _Cell()
    rows = stitch([grid(HEADER, ["茲卡", "血清", "檢測", "急性期（7日內）", "1. 見2.8.3 備註"]),
                   grid([blank, _Cell(), _Cell(), "恢復期", "說明。\n2. 必採。"],
                        [blank, "尿液", "檢測", "急性期", "另見手冊。"])])[0]["rows"]
    note = "1. 見2.8.3 備註說明。\n2. 必採。"
    assert rows == [["茲卡", "血清", "檢測", "急性期（7日內）", note],
                    ["茲卡", "血清", "檢測", "恢復期", note],
                    ["茲卡", "尿液", "檢測", "急性期", "另見手冊。"]]


def test_lone_text_after_a_page_break_belongs_to_the_row_above():
    rows = stitch([grid(HEADER, ["流腦", "菌株", "鑑定", "立即", "1. 請參考"]),
                   grid(["", "", "", "", "第3.9節。"])])[0]["rows"]
    assert rows == [["流腦", "菌株", "鑑定", "立即", "1. 請參考第3.9節。"]]


def test_report_form_is_not_a_sampling_table():
    assert not is_sampling_header(["個案姓名", "出生日期", "身分證字號（護照號碼）"])
    assert stitch([grid(["個案姓名", "出生日期"], ["", ""])]) == []


def test_two_different_tables_stay_separate():
    other = ["採檢單位", "採檢項目", "檢驗方法", "收件單位"]
    assert len(stitch([grid(HEADER, ["a"] * 5), grid(other, ["b"] * 4)])) == 2


@pytest.mark.parametrize("raw, expected", [
    ("2-8 oC\n(B類感染\n性物 質 包\n裝)", "2-8°C (B類感染性物質包裝)"),
    ("病原體檢\n測\n抗體檢\n測", "病原體檢測\n抗體檢測"),
    ("病毒株\n（30日）\n陽性血清\n（30日）", "病毒株（30日）\n陽性血清（30日）"),
    ("見2.8.4 備\n註說明，請參考第\n3.3 節。\n2. 另見", "見2.8.4 備註說明，請參考第3.3 節。\n2. 另見"),
])
def test_clean_cell(raw, expected):
    assert clean_cell(raw) == expected


def test_compatibility_ideographs_become_searchable():
    assert _Cell(chr(0x6aa2) + chr(0xf9d0)).text == "檢類"


class FakePage:
    edges = [{"orientation": "v", "x0": x, "height": 50} for x in (10, 100)]

    def filter(self, keep):
        return keep


def test_underlines_are_not_table_rules():
    keep = _without_underlines(FakePage())
    rect = {"object_type": "rect", "height": 0.5}
    assert keep({**rect, "x0": 10, "x1": 100, "width": 90})
    assert not keep({**rect, "x0": 11.5, "x1": 98, "width": 86.5})
    assert keep({"object_type": "char", "x0": 11, "x1": 20, "width": 9, "height": 9})


def test_docx_tables_with_merged_cells(tmp_path):
    def tc(text, merge=""):
        return f"<w:tc><w:tcPr>{merge}</w:tcPr><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"
    start, cont = '<w:vMerge w:val="restart"/>', "<w:vMerge/>"
    rows = ["".join(map(tc, ["採檢項目", "採檢目的", "採檢時間"])),
            tc("血清", start) + tc("抗體檢測") + tc("急性期"), tc("", cont) + tc("抗原檢測") + tc("恢復期")]
    xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl>'
           + "".join(f"<w:tr>{r}</w:tr>" for r in rows) + "</w:tbl></w:body></w:document>")
    path = tmp_path / "x.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)
    assert extract_sampling_tables(str(path))[0]["rows"] == [["血清", "抗體檢測", "急性期"], ["血清", "抗原檢測", "恢復期"]]


# --- wiring -----------------------------------------------------------------

def test_unchanged_document_is_extracted_once_per_tables_version(monkeypatch):
    calls = []
    monkeypatch.setattr(scraper, "extract_sampling_tables", lambda p: calls.append(p) or [])
    record = {"name": "x", "last_pdf_update": "2020-01-01"}
    assert scraper.refresh_sampling_tables(record, "a.pdf")
    assert not scraper.refresh_sampling_tables(record, "a.pdf")
    assert calls == ["a.pdf"]
    assert record == {"name": "x", "last_pdf_update": "2020-01-01", "sampling_tables": [], "tables_version": TABLES_VERSION}


def test_unreadable_document_keeps_the_record_and_is_retried(monkeypatch):
    def fail(path):
        raise ValueError("broken")
    monkeypatch.setattr(scraper, "extract_sampling_tables", fail)
    record = {"name": "x", "sampling_tables": ["old"], "tables_version": 0}
    assert not scraper.refresh_sampling_tables(record, "a.pdf")
    assert record == {"name": "x", "sampling_tables": ["old"], "tables_version": 0}


def test_gate_reports_a_table_that_was_not_structured():
    rec = {"檢體採檢送驗事項": "採檢項目 檢體種類 採檢目的", "sampling_tables": []}
    assert any("not structured" in i for i in quality_issues(rec))
    rec["sampling_tables"] = [{"columns": ["a", "b"], "rows": [["1"]]}]
    assert any("does not match" in i for i in quality_issues(rec))


# --- sentences broken by the page layout --------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("且無\n其他明顯病因。\n（一） 發燒", "且無其他明顯病因。\n（一） 發燒"),
    ("符合檢驗條件第\n（一）項。", "符合檢驗條件第（一）項。"),
    ("條件之（一）、\n（二）、（四）。", "條件之（一）、（二）、（四）。"),
    ("陽性\n※1。", "陽性※1。"),
    ("（一） 共同飲食。\n（二） 與確定病例接觸。", "（一） 共同飲食。\n（二） 與確定病例接觸。"),
    ("曾有接觸，或\n（二） 符合檢驗條件。", "曾有接觸，或\n（二） 符合檢驗條件。"),
    ("（Brucella\nabortus）。", "（Brucella abortus）。"),
    ("請參考第\n3.9 節。", "請參考第3.9 節。"),
    ("（一） 可能病例\n符合臨床條件", "（一） 可能病例\n符合臨床條件"),
    ("新型庫賈氏病（vCJD）\n具有下列任一個條件：", "新型庫賈氏病（vCJD）\n具有下列任一個條件："),
    ("素 免 疫 分 析 法 （ EIA ）", "素免疫分析法（EIA）"),
    ("NA\n符合", "NA\n符合"),
])
def test_join_wrapped_lines(raw, expected):
    assert join_wrapped_lines(raw) == expected
    assert join_wrapped_lines(expected) == expected


def test_case_classes_are_joined_after_they_are_separated():
    out = parse_disease_content("五、疾病分類\n（一） 可能病例：NA\n（二） 極可能病例：符合臨床\n條件。\n（三） 確定病例：符合檢驗條件第\n（一）項。")
    assert out["probable_case"] == "符合臨床條件。"
    assert out["confirmed_case"] == "符合檢驗條件第（一）項。"
