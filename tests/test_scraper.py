"""Tests for scraper orchestration helpers."""
from scraper import _keep_previous, diff_texts


def test_keep_previous_retains_old_record():
    results = []
    record = {"issues": []}
    old = {"name": "登革熱", "臨床條件": "old text"}
    assert _keep_previous(results, record, old) is True
    assert results == [old]                       # disease preserved in dataset
    assert "kept previous record" in record["issues"]


def test_keep_previous_noop_without_old_record():
    results = []
    record = {"issues": []}
    assert _keep_previous(results, record, None) is False
    assert results == []
    assert record["issues"] == []


def test_diff_texts_new_only_is_escaped():
    # sanity that diff markup + escaping still holds (guards the XSS invariant)
    out = diff_texts("", "<b>x</b>")
    assert out == "&lt;b&gt;x&lt;/b&gt;"


# --- guards against overwriting good data / silent gaps ---------------------

from scraper import parse_collapsed, summarise_run  # noqa: E402


def test_parse_collapsed_only_when_content_is_lost():
    old = {"臨床條件": "發燒"}
    empty = {"臨床條件": "", "檢驗條件": "  ", "english_name": "X"}
    assert parse_collapsed(old, empty) is True                 # scan-only PDF, layout break
    assert parse_collapsed(old, {"通報定義": "符合臨床條件"}) is False
    assert parse_collapsed(None, empty) is False               # brand-new disease
    assert parse_collapsed({"臨床條件": ""}, empty) is False     # was already empty


def test_summarise_run_separates_missing_from_kept():
    status = [
        {"name": "登革熱", "status": "Success"},
        {"name": "鼠疫", "status": "Fail"},            # failed but previous record kept
        {"name": "流行性斑疹傷寒", "status": "Fail"},   # failed and never parsed
    ]
    results = [{"name": "登革熱"}, {"name": "鼠疫"}]
    assert summarise_run(status, results) == {
        "failed": ["鼠疫", "流行性斑疹傷寒"], "missing": ["流行性斑疹傷寒"]}
