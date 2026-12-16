"""Offline tests for build.py: the guards behind the skill's hard rules."""
import copy

import build

SCT, LOINC = build.SYSTEMS["snomed"], build.SYSTEMS["loinc"]
BASE = "https://example.org/fhir"

DISEASE = {
    "name": "測試病",
    "url": "https://www.cdc.gov.tw/File/Get/x",
    "actual_pdf_url": "https://www.cdc.gov.tw/Uploads/x.pdf",
    "pdf_hash": "a" * 64,
    "last_pdf_update": "2026-05-15",
    "臨床條件": "突發發燒並伴隨\n頭痛",
    "檢驗條件": "（一） 抗原檢測陽性。",
}


def ev(*records):
    return build.index_evidence(list(records))


def search(system, *codes):
    return {"op": "search", "server": "https://tx.example/r4", "params": {},
            "result": {"codes": [{"system": system, "code": c, "display": c} for c in codes]}}


def validate(system, code, ok=True, display="D", version="v1"):
    result = {"result": ok, "display": display, "version": version}
    if not ok:
        result["message"] = "Unknown code"
    return {"op": "validate", "server": "https://tx.example/r4",
            "params": {"url": system, "code": code}, "result": result}


def lookup(system, code, inactive=False):
    return {"op": "lookup", "params": {"system": system, "code": code},
            "result": {"found": True, "system": system, "code": code, "inactive": inactive}}


GOOD_EVIDENCE = [search(SCT, "111", "222"), validate(SCT, "111", display="Fever"),
                 validate(SCT, "222", display="Headache"),
                 search(LOINC, "1234-5"), validate(LOINC, "1234-5", display="Ag test")]

MAPPING = {"disease": "測試病", "valuesets": [
    {"id": "t-fever", "name": "TFever", "title": "發燒", "section": "臨床條件",
     "clause": "突發發燒並伴隨 頭痛", "system": "snomed",
     "concepts": [{"code": "111", "term": "發燒"}, {"code": "222", "term": "頭痛"}]},
    {"id": "t-ag", "name": "TAg", "title": "抗原", "section": "檢驗條件",
     "clause": "（一） 抗原檢測陽性。", "system": "loinc",
     "concepts": [{"code": "1234-5", "term": "抗原檢測"}]},
]}

LOGIC = {
    "disease": "測試病", "source": {"pdf_hash": "a" * 64},
    "conditions": {
        "clinical": {"section": "臨床條件", "source_text": DISEASE["臨床條件"],
                     "expr": {"all": [{"valueset": "t-fever"},
                                      {"manual": "R1", "text": "突發"}]}},
        "laboratory": {"section": "檢驗條件", "source_text": DISEASE["檢驗條件"], "items": {
            "1": {"text": "（一） 抗原檢測陽性。",
                  "expr": {"valueset": "t-ag", "interpretation": {"type": "positive"}}}}},
    },
    "classification": {"confirmed": {"expr": {"ref": "conditions.laboratory.items.1"}}},
}
REVIEW = "# review\n\n### R1 突發\n\n說明\n"


def check_all(mapping=MAPPING, logic=LOGIC, evidence=None, review=REVIEW, disease=DISEASE):
    evidence = evidence if evidence is not None else ev(*GOOD_EVIDENCE)
    ids = [e["id"] for e in mapping["valuesets"]]
    return (build.check_mapping(mapping, disease, evidence)
            + build.check_logic(logic, ids, disease, evidence, review))


def test_good_inputs_pass():
    assert check_all() == []


# --- rule: codes only from tx.py results, each validated --------------------

def test_code_never_returned_by_tx_is_rejected():
    evidence = ev(validate(SCT, "111"), validate(SCT, "222"), *GOOD_EVIDENCE[3:])
    problems = build.check_mapping(MAPPING, DISEASE, evidence)
    assert any("111: not found in any tx.py search/lookup result" in p for p in problems)


def test_code_without_validation_is_rejected():
    evidence = ev(search(SCT, "111", "222"), validate(SCT, "111"), *GOOD_EVIDENCE[3:])
    problems = build.check_mapping(MAPPING, DISEASE, evidence)
    assert any("222: no passing $validate-code record" in p for p in problems)


def test_later_failed_validation_overrides_earlier_pass():
    evidence = ev(*GOOD_EVIDENCE, validate(SCT, "111", ok=False))
    problems = build.check_mapping(MAPPING, DISEASE, evidence)
    assert any("111: $validate-code failed" in p for p in problems)


def test_inactive_code_is_rejected():
    evidence = ev(*GOOD_EVIDENCE, lookup(SCT, "111", inactive=True))
    assert any("inactive" in p for p in build.check_mapping(MAPPING, DISEASE, evidence))


def test_loinc_part_cannot_be_a_test_code():
    evidence = ev(search(LOINC, "LP1-2"), validate(LOINC, "LP1-2"))
    assert any("not a LOINC term" in p for p in build.check_code(LOINC, "LP1-2", evidence))


def test_coding_inside_logic_needs_evidence_and_server_display():
    logic = copy.deepcopy(LOGIC)
    interp = logic["conditions"]["laboratory"]["items"]["1"]["expr"]["interpretation"]
    interp["codings"] = [{"system": SCT, "code": "999", "display": "Made up"}]
    assert any("999: not found" in p for p in check_all(logic=logic))
    interp["codings"] = [{"system": SCT, "code": "111", "display": "Wrong"}]
    assert any("display of 111 must be 'Fever'" in p for p in check_all(logic=logic))


# --- rule: section/system pairing, verbatim clause -------------------------

def test_wrong_system_for_section():
    mapping = copy.deepcopy(MAPPING)
    mapping["valuesets"][1]["system"] = "snomed"
    assert any("檢驗條件 must use loinc" in p for p in check_all(mapping=mapping))


def test_clause_must_be_verbatim_ignoring_whitespace():
    mapping = copy.deepcopy(MAPPING)
    mapping["valuesets"][0]["clause"] = "突然發燒"
    assert any("not a verbatim excerpt" in p for p in check_all(mapping=mapping))


def test_term_must_occur_in_section():
    mapping = copy.deepcopy(MAPPING)
    mapping["valuesets"][0]["concepts"][0]["term"] = "咳嗽"
    assert any("does not occur in 臨床條件" in p for p in check_all(mapping=mapping))


def test_duplicate_ids_and_codes():
    mapping = copy.deepcopy(MAPPING)
    mapping["valuesets"][0]["concepts"].append({"code": "111", "term": "發燒"})
    mapping["valuesets"][1]["id"] = "t-fever"
    problems = build.check_mapping(mapping, DISEASE, ev(*GOOD_EVIDENCE))
    assert any("duplicate codes" in p for p in problems)
    assert any("duplicate id" in p for p in problems)


# --- ValueSet output --------------------------------------------------------

def built(entry_index=0):
    return build.build_valueset(MAPPING["valuesets"][entry_index], DISEASE, ev(*GOOD_EVIDENCE),
                                BASE + "/", "2026-12-16", "https://tx.example/r4")


def test_valueset_uses_server_display_and_version():
    vs = built()
    block = vs["compose"]["include"][0]
    assert block["system"] == SCT and block["version"] == "v1"
    assert [(c["code"], c["display"]) for c in block["concept"]] == [
        ("111", "Fever"), ("222", "Headache")]
    assert block["concept"][0]["extension"][0]["valueString"] == "發燒"
    assert vs["status"] == "draft" and vs["experimental"] is True
    assert vs["url"] == BASE + "/ValueSet/t-fever"


def test_valueset_records_clause_urls_and_hash():
    vs = built()
    source = {p["url"]: next(v for k, v in p.items() if k.startswith("value"))
              for p in vs["extension"][1]["extension"]}
    assert source["clause"] == "突發發燒並伴隨 頭痛"
    assert source["sourcePage"] == DISEASE["url"]
    assert source["sourcePdf"] == DISEASE["actual_pdf_url"]
    assert source["pdfHash"] == "sha256:" + "a" * 64
    assert vs["extension"][0]["valueUri"] == DISEASE["actual_pdf_url"]
    assert build.check_valueset(vs) == []


def test_check_valueset_catches_broken_output():
    vs = built()
    vs["status"] = "active"
    vs["compose"]["include"][0]["concept"][0].pop("display")
    vs["extension"][1]["extension"] = [p for p in vs["extension"][1]["extension"]
                                       if p["url"] != "pdfHash"]
    problems = build.check_valueset(vs)
    assert any("must have status 'draft'" in p for p in problems)
    assert any("code and display" in p for p in problems)
    assert any("pdfHash" in p for p in problems)


# --- logic.json -------------------------------------------------------------

def test_lab_leaf_requires_interpretation():
    logic = copy.deepcopy(LOGIC)
    logic["conditions"]["laboratory"]["items"]["1"]["expr"].pop("interpretation")
    assert any("lab leaf needs an interpretation" in p for p in check_all(logic=logic))


def test_manual_node_needs_review_section():
    assert any("no section R1" in p for p in check_all(review="# empty\n"))


def test_unknown_and_unused_valuesets():
    logic = copy.deepcopy(LOGIC)
    logic["conditions"]["clinical"]["expr"]["all"][0]["valueset"] = "nope"
    problems = check_all(logic=logic)
    assert any("unknown valueset 'nope'" in p for p in problems)
    assert any("'t-fever' is never referenced" in p for p in problems)


def test_stale_pdf_hash_is_flagged():
    disease = dict(DISEASE, pdf_hash="b" * 64)
    assert any("pdf_hash does not match" in p for p in check_all(disease=disease))


def test_node_must_have_exactly_one_kind():
    logic = copy.deepcopy(LOGIC)
    logic["conditions"]["clinical"]["expr"]["all"].append({"label": "nothing"})
    assert any("exactly one of" in p for p in check_all(logic=logic))


def test_review_ids_and_squash():
    assert build.review_ids("## R1 a\n### R12 b\n# R3 no\ntext R4\n") == {"R1", "R12"}
    assert build.squash("a b\n c") == "abc"
