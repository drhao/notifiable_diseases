"""Offline tests for tx.py's pure functions, using saved server responses."""
import os
import json
from datetime import datetime, timezone

import pytest

import tx

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def load(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return json.load(f)


# --- request building ------------------------------------------------------

def test_search_params_snomed_and_ecl():
    assert tx.build_search_params("snomed", "fever", 5) == {
        "url": "http://snomed.info/sct?fhir_vs", "filter": "fever", "count": "5"}
    p = tx.build_search_params("snomed", "fever", ecl="<404684003")
    assert p["url"] == "http://snomed.info/sct?fhir_vs=ecl/<404684003"


def test_search_params_loinc():
    assert tx.build_search_params("loinc", "dengue")["url"] == "http://loinc.org/vs"


def test_search_params_reject_bad_input():
    with pytest.raises(ValueError):
        tx.build_search_params("icd10", "fever")
    with pytest.raises(ValueError):
        tx.build_search_params("loinc", "fever", ecl="<1")


def test_lookup_and_validate_params_resolve_alias():
    assert tx.build_lookup_params("snomed", "1") == {
        "system": "http://snomed.info/sct", "code": "1"}
    assert tx.build_validate_params("loinc", "1-2") == {"url": "http://loinc.org", "code": "1-2"}
    assert tx.build_validate_params("http://x", "1", "D")["display"] == "D"


def test_loinc_kind():
    assert tx.loinc_kind("91064-6") == "term"
    assert tx.loinc_kind("LP184362-4") == "part"
    assert tx.loinc_kind("LA6576-8") == "answer"
    assert tx.loinc_kind("LL123-4") == "list"
    assert tx.loinc_kind("") == "other"


# --- $expand ---------------------------------------------------------------

def test_parse_expansion_snomed():
    out = tx.parse_expansion(load("expand_snomed.json"))
    assert {"system": "http://snomed.info/sct", "code": "1373822008",
            "display": "Retro-orbital pain"} in out["codes"]
    assert out["version"]["http://snomed.info/sct"].startswith("http://snomed.info/sct/")


def test_parse_expansion_loinc_marks_parts():
    out = tx.parse_expansion(load("expand_loinc.json"))
    kinds = {c["code"]: c["kind"] for c in out["codes"]}
    assert kinds["91064-6"] == "term"
    assert "part" in kinds.values()  # LP... rows are flagged, so callers can drop them
    assert out["version"]["http://loinc.org"]


def test_parse_expansion_flattens_nested_and_skips_abstract():
    resp = {"resourceType": "ValueSet", "expansion": {"contains": [
        {"system": "s", "code": "A", "display": "a", "abstract": True,
         "contains": [{"system": "s", "code": "B", "display": "b", "inactive": True}]}]}}
    assert tx.parse_expansion(resp)["codes"] == [
        {"system": "s", "code": "B", "display": "b", "inactive": True}]


def test_parse_expansion_empty_and_error():
    assert tx.parse_expansion({"resourceType": "ValueSet", "expansion": {}})["codes"] == []
    with pytest.raises(ValueError, match="Unknown code"):
        tx.parse_expansion(load("lookup_notfound.json"))


# --- $lookup ---------------------------------------------------------------

def test_parse_lookup_snomed():
    out = tx.parse_lookup(load("lookup_snomed.json"))
    assert out["found"] and out["code"] == "386661006" and out["display"] == "Fever"
    assert out["inactive"] is False
    fsn = [d["value"] for d in out["designations"] if d["use"] == "Fully specified name"]
    assert fsn == ["Fever (finding)"]


def test_parse_lookup_loinc_properties():
    out = tx.parse_lookup(load("lookup_loinc.json"))
    assert out["display"].startswith("Dengue virus NS1 Ag [Presence]")
    assert out["properties"]["STATUS"] == ["ACTIVE"]
    assert out["inactive"] is False


def test_parse_lookup_deprecated_loinc_is_inactive():
    assert tx.parse_lookup(load("lookup_loinc_deprecated.json"))["inactive"] is True


def test_parse_lookup_not_found():
    out = tx.parse_lookup(load("lookup_notfound.json"))
    assert out["found"] is False and "Unknown code" in out["messages"][0]


# --- $validate-code --------------------------------------------------------

def test_parse_validate_ok():
    out = tx.parse_validate(load("validate_ok.json"))
    assert out == {"result": True, "system": "http://snomed.info/sct", "code": "386661006",
                   "version": out["version"], "display": "Fever"}


def test_parse_validate_unknown_code():
    out = tx.parse_validate(load("validate_fail.json"))
    assert out["result"] is False and "Unknown code" in out["message"]


def test_parse_validate_wrong_display_fails():
    out = tx.parse_validate(load("validate_wrong_display.json"))
    assert out["result"] is False and "Wrong Display Name" in out["message"]


def test_parse_validate_never_passes_on_error_payload():
    assert tx.parse_validate(load("lookup_notfound.json"))["result"] is False
    assert tx.parse_validate({})["result"] is False
    # a truthy non-boolean must not count as a pass
    resp = {"resourceType": "Parameters", "parameter": [{"name": "result", "valueString": "true"}]}
    assert tx.parse_validate(resp)["result"] is False


# --- misc ------------------------------------------------------------------

def test_evidence_record_shape():
    rec = tx.evidence_record("validate", "https://tx.example/r4", {"code": "1"}, {"result": True},
                             now=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
    assert rec == {"at": "2026-01-02T03:04:05Z", "op": "validate",
                   "server": "https://tx.example/r4", "params": {"code": "1"},
                   "result": {"result": True}}


def test_server_url_comes_only_from_env(monkeypatch):
    monkeypatch.delenv(tx.ENV_SERVER, raising=False)
    with pytest.raises(tx.TxError):
        tx.server_url()
    monkeypatch.setenv(tx.ENV_SERVER, "https://tx.example/r4/")
    assert tx.server_url() == "https://tx.example/r4"
