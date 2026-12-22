"""Offline tests for the case-screening scripts (lookup.py, fhir_to_text.py)."""
import json
from pathlib import Path

import pytest

import fhir_to_text
import lookup

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "synthetic_case_01.json"

RECORDS = [
    {"name": "登革熱", "english_name": "Dengue Fever", "source_category": "第二類",
     "url": "https://example.test/dengue", "revision_date": "2025-01-01",
     "臨床條件": "突發發燒≧38°C", "檢驗條件": "核酸檢測陽性", "流行病學條件": "",
     "通報定義": "符合臨床條件。", "疾病分類": "確定病例：符合檢驗條件。",
     "sampling_tables": [{"columns": ["採檢項目", "採檢時間"],
                          "rows": [["血清", "發病1-5天\n內"], ["", "恢復期"]]}],
     "content": "登革熱病例定義"},
    {"name": "球黴菌症", "english_name": "Coccidioidomycosis", "source_category": "其他",
     "url": "https://example.test/cocci", "last_pdf_update": None,
     "臨床條件": "胸部X光異常", "檢驗條件": "", "流行病學條件": "流行地區活動史",
     "通報定義": "", "疾病分類": "", "檢體採檢送驗事項": "血清 抗體檢測",
     "content": "衛生福利部疾病管制署\n球黴菌症送驗條件、檢體採檢及運送規定"},
    {"name": "退伍軍人病", "english_name": "Legionellosis", "source_category": "第三類",
     "url": "https://example.test/legion", "last_pdf_update": "2026-04-02",
     "臨床條件": "退退退退伍伍伍伍軍軍軍軍人人人人病病病病", "檢驗條件": "尿液抗原陽性",
     "流行病學條件": "", "通報定義": "", "疾病分類": "", "content": "退伍軍人病病例定義"},
]


def run_get(capsys, *names, **kw):
    code = lookup.cmd_get(RECORDS, "測試資料", list(names), kw.get("full", False), kw.get("sampling", False))
    return code, capsys.readouterr().out


def test_find_matches_chinese_english_and_ignores_spacing():
    assert [r["name"] for r in lookup.find(RECORDS, "dengue fever")] == ["登革熱"]
    assert [r["name"] for r in lookup.find(RECORDS, "球黴菌")] == ["球黴菌症"]
    assert lookup.find(RECORDS, "") == []


def test_get_prints_fields_source_and_revision(capsys):
    code, out = run_get(capsys, "登革熱")
    assert code == 0
    assert "## 臨床條件\n突發發燒≧38°C" in out
    assert "來源：https://example.test/dengue" in out
    assert "文件修訂日期：2025-01-01" in out
    assert "## 採檢表" not in out          # opt-in only
    assert "流行病學條件" in out.split("[注意]")[1]  # empty field is flagged


def test_detected_change_date_is_not_called_a_revision_date(capsys):
    _, out = run_get(capsys, "退伍軍人病")
    assert "repo 於 2026-04-02 偵測到 PDF 異動" in out
    assert "退伍軍人病" in out and "退退退退" not in out  # quadrupled glyphs squashed


def test_lab_submission_only_document_is_not_presented_as_a_definition(capsys):
    _, out = run_get(capsys, "球黴菌症")
    assert "只有「送驗條件」，不是通報定義" in out
    assert "可能是解析失敗" not in out
    assert "## 完整原文" not in out
    assert not lookup.lab_submission_only(RECORDS[0])


def test_sampling_flag_prints_one_line_per_row(capsys):
    _, out = run_get(capsys, "登革熱", sampling=True)
    table = out.split("## 採檢表\n")[1].split("\n\n")[0].splitlines()
    assert table == ["採檢項目｜採檢時間", "血清｜發病1-5天 內", "—｜恢復期"]


def test_sampling_falls_back_to_text_when_no_table(capsys):
    _, out = run_get(capsys, "球黴菌症", sampling=True)
    assert "## 採檢表\n血清 抗體檢測" in out


def test_unknown_name_is_reported_with_exit_code(capsys):
    code, out = run_get(capsys, "登革熱", "不存在的病")
    assert code == 1
    assert "[查無資料] 不存在的病" in out


def test_explicit_data_file_is_used(tmp_path, monkeypatch):
    f = tmp_path / "d.json"
    f.write_text(json.dumps(RECORDS, ensure_ascii=False), encoding="utf-8")
    monkeypatch.delenv("TCDC_DISEASES_JSON", raising=False)
    records, source = lookup.load(str(f), offline=True)
    assert len(records) == 3 and str(f) in source


def test_inside_repo_reads_repo_copy(monkeypatch):
    monkeypatch.delenv("TCDC_DISEASES_JSON", raising=False)
    records, source = lookup.load(offline=True)
    assert source == "repo 內的 diseases.json"
    assert {"name", "臨床條件", "通報定義"} <= set(records[0])


def test_fhir_example_becomes_one_fact_per_line():
    text = fhir_to_text.to_text(json.loads(EXAMPLE.read_text(encoding="utf-8")))
    lines = text.splitlines()
    assert lines[0] == "病人：性別 male，出生 1958-03-02"
    assert "檢驗或觀察：A 型流感病毒核酸檢測（呼吸道檢體），結果 陽性，2026-12-10" in lines
    assert any("血液細菌培養" in ln and "無結果（結果未出）" in ln and "狀態 registered" in ln for ln in lines)


@pytest.mark.parametrize("cc,expected", [
    ({"coding": [{"system": "http://loinc.org", "code": "1234-5"}]}, "無文字說明 [LOINC 1234-5]"),
    ({"text": "發燒", "coding": [{"system": "http://snomed.info/sct", "code": "386661006"}]}, "發燒 [SNOMED 386661006]"),
    (None, "未記錄"),
])
def test_codes_without_text_are_never_guessed(cc, expected):
    assert fhir_to_text.concept(cc) == expected


def test_unhandled_resources_are_counted_not_dropped():
    text = fhir_to_text.to_text([{"resourceType": "Coverage"}, {"resourceType": "Coverage"}])
    assert text == "（未轉換的資源：Coverage×2）"


ALIAS_RECORDS = [
    {"name": "中東呼吸症候群冠狀病毒感染症", "english_name": "Middle East Respiratory Syndrome Coronavirus Infection"},
    {"name": "後天免疫缺乏症候群", "english_name": "AIDS"},
    {"name": "人類免疫缺乏病毒(愛滋病毒)感染", "english_name": "HIV Infection"},
    {"name": "TB 測試", "english_name": ""},
]


@pytest.mark.parametrize("query,expected", [
    ("MERS", ["中東呼吸症候群冠狀病毒感染症"]),
    ("mers-cov", ["中東呼吸症候群冠狀病毒感染症"]),
    ("愛滋病", ["後天免疫缺乏症候群", "人類免疫缺乏病毒(愛滋病毒)感染"]),
    ("TB 測試", ["TB 測試"]),          # a real name wins over the alias table
])
def test_abbreviations_resolve_to_official_names(query, expected):
    assert [r["name"] for r in lookup.find(ALIAS_RECORDS, query)] == expected


def test_alias_whose_target_is_missing_falls_back_to_normal_search():
    assert [r["name"] for r in lookup.find(ALIAS_RECORDS[:1], "CJD")] == []
