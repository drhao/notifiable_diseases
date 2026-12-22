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


# ---- travel alerts ----

MERS = "中東呼吸症候群冠狀病毒感染症"
TRAVEL_RECORDS = [
    {"name": MERS, "流行病學條件": "發病前14日內，具有疫情流行地區之旅遊或居住史。"},
    {"name": "鼠疫", "流行病學條件": "具有鼠疫流行地區之旅遊史"},
    {"name": "霍亂", "流行病學條件": "曾經與確定病例具有密切接觸"},
    {"name": "嚴重急性呼吸道症候群", "流行病學條件": "有 SARS 流行地區（經 WHO 宣布）之旅遊史"},
]
ALERTS = {
    "source": "疾病管制署", "page": "https://example.test/alerts", "checked": "2026-12-22",
    "levels": {"1": "第一級:注意(Watch)", "2": "第二級:警示(Alert)", "3": "第三級:警告(Warning)"},
    "places": {
        "CN": {"name": "中國大陸", "aliases": ["中國"]},
        "CN-65": {"name": "新疆維吾爾自治區", "country": "CN", "aliases": ["新疆"]},
        "CN-11": {"name": "北京市", "country": "CN", "aliases": ["北京"]},
        "AE": {"name": "阿拉伯聯合大公國", "aliases": ["UAE"]},
        "QA": {"name": "卡達", "aliases": ["Qatar"]},
        "GE": {"name": "喬治亞共和國", "aliases": ["喬治亞"]},
        "US": {"name": "美國", "aliases": []},
        "US-GA": {"name": "喬治亞", "country": "US", "aliases": []},
    },
    "alerts": [
        {"disease": MERS, "place": "CN-65", "level": 1, "from": "2026-12-19", "to": None},
        {"disease": MERS, "place": "QA", "level": 2, "from": "2026-12-04", "to": None},
        {"disease": MERS, "place": "AE", "level": 1, "from": "2015-09-30", "to": "2025-04-11"},
        {"disease": "霍亂", "place": "US", "level": 1, "from": "2026-01-01", "to": None},
        {"disease": "嚴重急性呼吸道症候群", "place": "QA", "level": 1, "from": "2026-01-01", "to": None},
    ],
}


def travel(capsys, name=None, areas=(), dates=(), today="2026-12-22"):
    code = lookup.cmd_travel(TRAVEL_RECORDS, "測試", ALERTS, "測試", name, list(areas), list(dates), today)
    return code, capsys.readouterr().out


@pytest.mark.parametrize("area,dates,expected", [
    ("卡達", ["2026-12-10"], "旅遊期間在警示名單上：第二級"),
    ("新疆", ["2026-12-10"], "旅遊時還沒有警示，之後才發布：第一級"),
    ("中國新疆", [], "未提供旅遊日期"),
    ("UAE", ["2025-04-01", "2025-04-20"], "旅遊期間在警示名單上：第一級"),   # lifted during the trip
])
def test_listed_places_meet_the_endemic_area_clause(capsys, area, dates, expected):
    code, out = travel(capsys, "MERS", [area], dates)
    assert code == 0 and expected in out
    assert "「流行地區」：符合" in out
    assert "發病前14日內" in out        # the rest of the clause is still shown


@pytest.mark.parametrize("name,area,dates,expected", [
    ("MERS", "中國", [], "要先確認去了哪裡：新疆維吾爾自治區"),        # only a region is listed
    ("MERS", "北京", [], "不在警示名單上"),
    ("MERS", "UAE", ["2026-12-10"], "旅遊時不在名單上。過去的紀錄"),
    ("MERS", "新疆", ["2026-01-10"], "旅遊結束 90 天後才發布"),
    ("鼠疫", "卡達", [], "不在警示名單上"),
])
def test_unlisted_is_never_reported_as_not_met(capsys, name, area, dates, expected):
    _, out = travel(capsys, name, [area], dates)
    assert expected in out
    assert "資訊不足（不可標為不符合）" in out and "「流行地區」：符合" not in out


def test_definitions_with_their_own_basis_or_no_such_clause_do_not_use_alerts(capsys):
    _, out = travel(capsys, "SARS", ["卡達"])
    assert "要另外查 WHO" in out and "「流行地區」：符合" not in out
    _, out = travel(capsys, "霍亂", ["美國"])
    assert "定義沒有這項條件" in out


def test_unknown_place_is_not_reported_as_unlisted(capsys):
    code, out = travel(capsys, "MERS", ["杜哈"])
    assert code == 1 and "[無法辨識的地名]" in out and "不在警示名單上" not in out


def test_taiwan_is_not_judged_by_travel_alerts(capsys):
    _, out = travel(capsys, "MERS", ["臺灣"])
    assert "旅遊警示只列國外地區" in out


def test_same_name_places_are_all_shown(capsys):
    _, out = travel(capsys, "MERS", ["喬治亞"])
    assert "[同名地區]" in out and "美國 喬治亞" in out and "喬治亞共和國" in out


def test_area_without_disease_lists_every_alert(capsys):
    _, out = travel(capsys, None, ["卡達"])
    assert f"- {MERS}：" in out and "- 嚴重急性呼吸道症候群：" in out and "霍亂" not in out


def test_stale_alert_data_is_flagged(capsys):
    _, out = travel(capsys, "MERS", ["卡達"], today="2027-01-10")
    assert "19 天沒有更新" in out
