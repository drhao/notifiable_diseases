"""
check_coverage.py - Guardrail against silent parsing regressions.

The CDC occasionally changes its page/PDF layout. When that happens the scrapers
keep running but produce records with empty section fields, or drop diseases
entirely — and without a check the broken data would be committed and published.

This script inspects the freshly-scraped diseases.json / disease_manuals.json and
fails (exit 1) if parsing quality has collapsed, so the CI run stops before
committing and the existing "open an issue on failure" step alerts a maintainer.

Two signals are checked per dataset:
  * well-parsed rate -- fraction of records whose key sections are populated
    (catches "records present but fields empty" layout breaks);
  * shrinkage -- record count dropping sharply vs the previously committed data
    (catches "diseases silently disappeared" breaks).

Those two only see collapse. A third check, quality_issues(), reads each case
definition for content that is present but wrong (lost subtypes, page furniture,
a symptom as the English name...). Every issue is annotated; the run fails only
when more than COVERAGE_MAX_QUALITY of the records have one, so a single odd
document can't block everyone else's update.

Thresholds are env-tunable: COVERAGE_MIN_RATE (default 0.6),
COVERAGE_MAX_SHRINK (default 0.30) and COVERAGE_MAX_QUALITY (default 0.10).
"""
import os
import re
import sys
import json
import logging
import subprocess

from cdc_common import setup_logging
from data_parser import count_case_headers, is_noise_line

logger = logging.getLogger(__name__)

# A case-definition record counts as well-parsed if it has any of the core
# textual fields or any structured case definition.
CASE_CORE = ["通報定義", "臨床條件", "疾病分類"]
CASE_STRUCT = ["suspected_case", "probable_case", "confirmed_case"]

# Manual sections; a manual counts as well-parsed with at least MANUAL_MIN of them.
MANUAL_SECTIONS = [
    "疾病概述", "致病原", "流行病學", "傳染窩", "傳染方式", "潛伏期",
    "可傳染期", "感受性及抵抗力", "病例定義", "檢體採檢送驗事項", "防疫措施",
]
MANUAL_MIN = 3


def _nonempty(v):
    return bool(v) and (not isinstance(v, str) or bool(v.strip()))


def case_ok(rec):
    return (any(_nonempty(rec.get(k)) for k in CASE_CORE)
            or any(_nonempty(rec.get(k)) for k in CASE_STRUCT))


def manual_ok(rec):
    return sum(1 for k in MANUAL_SECTIONS if _nonempty(rec.get(k))) >= MANUAL_MIN


PROSE_SECTIONS = ["臨床條件", "檢驗條件", "流行病學條件", "通報定義", "疾病分類"]
# Sections a document genuinely does not have (checked by hand against the PDF).
KNOWN_ABSENT = {
    "新冠併發重症": {"流行病學條件"},
    "球黴菌症": {"檢驗條件", "通報定義", "疾病分類"},   # 送驗條件 only, no case definition
}
_SECTION_HEADING = re.compile(
    r'^\s*[一二三四五六]\s*、\s*(?:' + '|'.join(PROSE_SECTIONS + ["檢體採檢送驗事項"]) + r')\s*(?:[:：]|$)')
_TABLE_HEADER = re.compile(r'採檢項目.*(?:採檢目的|檢體種類|採檢單位)')


def quality_issues(rec):
    """Human-readable problems with one case definition (empty list == clean)."""
    issues = []
    absent = KNOWN_ABSENT.get(rec.get("name"), set())
    for key in PROSE_SECTIONS:
        text = rec.get(key) or ""
        if not text.strip() and key not in absent:
            issues.append(f"{key} is empty")
        lines = text.split("\n")
        if any(is_noise_line(l, bare_page_numbers=True) for l in lines):
            issues.append(f"{key} contains a page number or revision stamp")
        if any(_SECTION_HEADING.match(l) for l in lines):
            issues.append(f"{key} swallowed the next section")
        if any(_TABLE_HEADER.search(l) for l in lines):
            issues.append(f"{key} contains the sampling table")

    # Records get sampling_tables on their first run after the feature shipped
    if "sampling_tables" in rec:
        tables = rec["sampling_tables"]
        if not tables and _TABLE_HEADER.search(rec.get("檢體採檢送驗事項") or ""):
            issues.append("檢體採檢送驗事項 has a table that was not structured")
        if any(len(row) != len(t["columns"]) for t in tables for row in t["rows"]):
            issues.append("sampling_tables has a row that does not match its columns")

    expected = count_case_headers(rec.get("疾病分類"))
    found = sum(1 for c in rec.get("case_classification") or []
                for k in CASE_STRUCT if _nonempty(c.get(k)))
    if found != expected:
        issues.append(f"疾病分類 has {expected} case headings but {found} were structured")

    name = rec.get("english_name") or ""
    if not re.search(r"[A-Za-z]{3}", name):
        issues.append(f"english_name looks wrong: {name!r}")
    elif f"（{name}）".lower() in (rec.get("臨床條件") or "").lower():
        issues.append(f"english_name is a symptom: {name!r}")
    return issues


def dataset_stats(records, ok_fn):
    total = len(records)
    ok = sum(1 for r in records if ok_fn(r))
    return {"total": total, "ok": ok, "rate": ok / total if total else 1.0}


def evaluate(name, stats, prev_count=None, min_rate=0.6, max_shrink=0.30):
    """Return a list of problem strings (empty == healthy)."""
    problems = []
    if stats["total"] == 0:
        problems.append(f"{name}: dataset is empty (0 records)")
        return problems
    if stats["rate"] < min_rate:
        problems.append(
            f"{name}: only {stats['ok']}/{stats['total']} records well-parsed "
            f"(rate {stats['rate']:.0%} < {min_rate:.0%})"
        )
    if prev_count:
        shrink = (prev_count - stats["total"]) / prev_count
        if shrink > max_shrink:
            problems.append(
                f"{name}: record count fell {shrink:.0%} "
                f"({prev_count} -> {stats['total']}, max allowed {max_shrink:.0%})"
            )
    return problems


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _prev_count(path):
    """Record count in the last committed version of path, or None if unknown."""
    try:
        out = subprocess.run(
            ["git", "show", f"HEAD:{path}"],
            capture_output=True, text=True, timeout=15,
        )
        if out.returncode == 0:
            return len(json.loads(out.stdout))
    except Exception:
        pass
    return None


def gap_messages(metadata):
    """
    Per-disease problems recorded by scraper.py in metadata.json, as
    (level, message) pairs. These never fail the run -- one broken disease must
    not block everyone else's update -- but they are surfaced as annotations,
    and the workflow opens a `data-gap` issue for `missing` ones, because the
    aggregate thresholds above cannot see a single disease silently absent.
    """
    metadata = metadata if isinstance(metadata, dict) else {}
    missing = list(metadata.get("missing") or [])
    messages = [("error", f"{name}: listed by CDC but has no record in diseases.json")
                for name in missing]
    messages += [("warning", f"{name}: fetch/parse failed this run; previous record kept")
                 for name in metadata.get("failed") or [] if name not in missing]
    return messages


def _annotate(level, msg):
    # GitHub Actions workflow-command protocol (stdout), surfaced in the run UI.
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::{level}::{msg}")


def main():
    setup_logging()
    min_rate = float(os.environ.get("COVERAGE_MIN_RATE", "0.6"))
    max_shrink = float(os.environ.get("COVERAGE_MAX_SHRINK", "0.30"))

    max_quality = float(os.environ.get("COVERAGE_MAX_QUALITY", "0.10"))

    case_records = _load("diseases.json")
    cases = dataset_stats(case_records, case_ok)
    manuals = dataset_stats(_load("disease_manuals.json"), manual_ok)
    logger.info("Case definitions: %d records, %d well-parsed (%.0f%%)",
                cases["total"], cases["ok"], cases["rate"] * 100)
    logger.info("Disease manuals:  %d records, %d well-parsed (%.0f%%)",
                manuals["total"], manuals["ok"], manuals["rate"] * 100)

    problems = evaluate("case definitions", cases, _prev_count("diseases.json"),
                        min_rate, max_shrink)
    problems += evaluate("disease manuals", manuals, _prev_count("disease_manuals.json"),
                         min_rate, max_shrink)

    flagged = {r.get("name"): q for r in case_records if (q := quality_issues(r))}
    logger.info("Case definitions: %d of %d have quality issues", len(flagged), cases["total"])
    for name, issues in flagged.items():
        msg = f"{name}: " + "; ".join(issues)
        logger.warning(msg)
        _annotate("warning", msg)
    if case_records and len(flagged) / len(case_records) > max_quality:
        problems.append(f"case definitions: {len(flagged)}/{len(case_records)} records have "
                        f"quality issues (max allowed {max_quality:.0%})")

    for level, msg in gap_messages(_load("metadata.json")):
        logger.log(logging.ERROR if level == "error" else logging.WARNING, msg)
        _annotate(level, msg)

    if problems:
        for p in problems:
            logger.error(p)
            _annotate("error", p)
        logger.error("Coverage check FAILED — parsing likely broke; aborting before commit.")
        sys.exit(1)

    logger.info("Coverage check passed.")


if __name__ == "__main__":
    main()
