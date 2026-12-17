"""
Regression tests for the 2026-12 case-definition quality pass: subtypes,
page furniture, misplaced sections, English names, dates and update noise.
Snippets are taken from the real CDC documents.
"""
from check_coverage import quality_issues
from data_parser import (
    PARSER_VERSION, build_record, clean_section_text, extract_revision_date,
    parse_case_classification, parse_case_definitions, parse_disease_content,
)
from scraper import changed_fields, diff_texts, upgrade_record

HANTA = """(一) 漢他病毒出血熱併腎症候群
1. 可能病例：NA
2. 極可能病例：
符合臨床條件(一)及檢驗條件(一)。
3. 確定病例：
符合臨床條件(一)及檢驗條件(二)。
(二) 漢他病毒肺症候群
1. 可能病例：NA
2. 極可能病例：NA
3. 確定病例：
符合臨床條件(二)及檢驗條件(二)。"""


# --- subtypes ---------------------------------------------------------------

def test_every_subtype_is_kept():
    note, classes = parse_case_classification(HANTA)
    assert note == ""
    assert [c["subtype"] for c in classes] == ["漢他病毒出血熱併腎症候群", "漢他病毒肺症候群"]
    assert classes[0]["probable_case"] == "符合臨床條件（一）及檢驗條件（一）。"
    assert classes[1]["probable_case"] == "NA"


def test_flat_fields_label_each_subtype():
    flat = parse_case_definitions(HANTA)
    assert flat["confirmed_case"] == (
        "【漢他病毒出血熱併腎症候群】\n符合臨床條件（一）及檢驗條件（二）。\n"
        "【漢他病毒肺症候群】\n符合臨床條件（二）及檢驗條件（二）。")


def test_subtype_written_inside_the_case_heading():
    _, classes = parse_case_classification(
        "(一) AFP 確定病例：\n通報病例經專家判定。\n(二) 小兒麻痺症確定病例：\n符合檢驗條件。")
    assert [(c["subtype"], c["confirmed_case"]) for c in classes] == [
        ("AFP", "通報病例經專家判定。"), ("小兒麻痺症", "符合檢驗條件。")]


def test_repeated_heading_without_subtype_never_overwrites():
    _, classes = parse_case_classification("(一) 確定病例：甲\n(二) 確定病例：乙")
    assert [c["confirmed_case"] for c in classes] == ["甲", "乙"]


def test_numbered_criterion_before_a_heading_is_not_a_subtype():
    _, classes = parse_case_classification(
        "(二) 極可能病例：\n1. 符合臨床條件\n2. 為散發型可能病例 且符合檢驗條件\n(三) 確定病例：\n符合檢驗條件。")
    assert len(classes) == 1 and classes[0]["subtype"] == ""
    assert classes[0]["probable_case"].endswith("符合檢驗條件")


def test_text_before_first_class_becomes_the_note():
    note, classes = parse_case_classification("由防疫醫師審查判定。\n(一) 確定病例：\n符合檢驗條件。")
    assert note == "由防疫醫師審查判定。"
    assert len(classes) == 1


# --- page furniture ---------------------------------------------------------

def test_revision_stamps_and_page_numbers_are_removed():
    text = ("NA\n114年11月修訂\n2026年10月29日\n2019年7月\n2024年11月12日修訂，2025年1月1日實施\n"
            "李斯特菌症（Listeriosis）病例定義-1\n1\n符合檢驗條件。")
    assert clean_section_text(text, bare_page_numbers=True) == "NA\n符合檢驗條件。"


def test_dates_and_numbers_inside_criteria_are_kept():
    text = "2019年7月後曾至流行地區旅遊。\n年齡未滿 24 個月\n15 歲以下"
    assert clean_section_text(text, bare_page_numbers=True) == text


def test_bare_numbers_survive_in_the_sampling_table():
    s = parse_disease_content("四、 通報定義\n符合臨床條件。\n1\n六、 檢體採檢送驗事項\n採檢項目 採檢目的\n血清\n3\nmL")
    assert s["通報定義"] == "符合臨床條件。"
    assert s["檢體採檢送驗事項"] == "採檢項目 採檢目的\n血清\n3\nmL"


# --- section boundaries -----------------------------------------------------

def test_section_with_content_on_the_heading_line():
    s = parse_disease_content("二、檢驗條件\n培養陽性。\n三、流行病學條件：NA\n四、通報定義：\n符合檢驗條件。")
    assert (s["檢驗條件"], s["流行病學條件"], s["通報定義"]) == ("培養陽性。", "NA", "符合檢驗條件。")


def test_appended_sampling_table_leaves_the_definition():
    s = parse_disease_content("五、疾病分類\n(三) 確定病例：\n符合臨床條件。\n"
                              "水痘併發症檢體採檢與檢驗方法\n採檢項目 採檢單位 檢體種類\n痂皮")
    assert s["confirmed_case"] == "符合臨床條件。"
    assert s["檢體採檢送驗事項"].endswith("痂皮")


# --- names and dates --------------------------------------------------------

def test_symptom_is_never_the_english_name():
    r = build_record("百百百百日日日日咳咳咳咳\nPertussis\n（（（（ ））））\n一一一一、、、、 臨臨臨臨床床床床條條條條件件件件\n"
                     "（一） 陣發性咳嗽（Paroxysmal cough）")
    assert r["english_name"] == "Pertussis"
    r = build_record("新型 A 型流感病例定義\n一、 臨床條件\n發燒(≧38℃)", "新型A型流感")
    assert r["english_name"] == "Novel Influenza A Virus Infections"


def test_revision_date():
    assert extract_revision_date("NA\n114年11月修訂") == "2025-11"
    assert extract_revision_date("修訂日期：109 年11月11日\n2019年7月") == "2020-11-11"
    assert extract_revision_date("2024年11月12日修訂，2025年1月1日實施") == "2024-11-12"
    assert extract_revision_date("2019年7月後曾至流行地區。") is None


# --- update noise -----------------------------------------------------------

def test_layout_only_changes_are_not_updates():
    assert changed_fields({"通報定義": "符合 臨床\n條件"}, {"通報定義": "符合臨床條件"}) == []
    assert changed_fields({"通報定義": "符合臨床條件"}, {"通報定義": "符合檢驗條件"}) == ["通報定義"]


def test_diff_marks_wording_only_and_keeps_new_layout():
    out = diff_texts("符合臨床\n條件", "符合 二項臨床條\n件")
    assert "<del" not in out
    assert out.count("<b ") == 1 and ">二項</b>臨床條\n件" in out
    assert out.startswith("符合 ")


def test_upgrade_record_reparses_without_claiming_an_update():
    old = {"name": "甲", "content": "五、 疾病分類\n(一) 極可能病例：\nNA\n114年11月修訂\n四、 通報定義\n符合檢驗條件",
           "疾病分類": "舊", "last_pdf_update": "2023-01-01",
           "probable_case_diff": 'NA<b style="color: #ea580c; background: #ffedd5;">\n114年11月修訂</b>',
           "通報定義_diff": '符合<del style="color: #9ca3af;">臨床</del><b style="color: #ea580c; background: #ffedd5;">檢驗</b>條件'}
    assert upgrade_record(old) is True
    assert old["probable_case"] == "NA" and old["revision_date"] == "2025-11"
    assert old["last_pdf_update"] is None               # placeholder, never a real date
    assert "probable_case_diff" not in old               # only a date stamp
    assert "臨床</del>" in old["通報定義_diff"]            # a real change survives
    assert old["parser_version"] == PARSER_VERSION
    assert upgrade_record(old) is False


# --- quality gate -----------------------------------------------------------

def _good():
    return build_record("測試\n（Test Disease）\n一、 臨床條件\n發燒\n二、 檢驗條件\n陽性\n三、 流行病學條件\nNA\n"
                        "四、 通報定義\n符合臨床條件\n五、 疾病分類\n" + HANTA, "測試")


def test_quality_gate_passes_clean_record_and_catches_each_defect():
    assert quality_issues(_good()) == []
    for change, expected in [
        ({"通報定義": ""}, "is empty"),
        ({"通報定義": "符合臨床條件\n1"}, "page number"),
        ({"檢驗條件": "陽性\n三、流行病學條件：NA"}, "swallowed"),
        ({"流行病學條件": "NA\n採檢項目 採檢目的"}, "sampling table"),
        ({"case_classification": _good()["case_classification"][1:]}, "6 case headings but 3"),
        ({"english_name": "≧38°C"}, "looks wrong"),
        ({"臨床條件": "咳嗽（Whoop）", "english_name": "Whoop"}, "symptom"),
    ]:
        issues = quality_issues({**_good(), **change})
        assert len(issues) == 1 and expected in issues[0], (change, issues)
