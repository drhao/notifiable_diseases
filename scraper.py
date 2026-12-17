"""
scraper.py - Main script to fetch and parse Taiwan CDC notifiable disease definitions.
"""
import json
import re
import time
import difflib
import html
import logging

from pdf_fetcher import fetch_disease_links, get_actual_pdf_url, download_and_extract_pdf
from sampling_tables import TABLES_VERSION, extract_sampling_tables
from data_parser import PARSER_VERSION, build_record, clean_section_text
from cdc_common import write_csv, write_json, setup_logging

logger = logging.getLogger(__name__)


def _keep_previous(results, record, old_disease):
    """
    On a fetch/extract failure, retain the last-known-good record so a transient
    CDC hiccup doesn't silently drop the disease from diseases.json for that run.
    Returns True if a previous record was kept.
    """
    if old_disease:
        results.append(old_disease)
        record['issues'].append("kept previous record")
        return True
    return False

CORE_SECTIONS = ["臨床條件", "檢驗條件", "流行病學條件", "通報定義", "疾病分類"]


def _has_core(record):
    """True if at least one core section of a record has text."""
    return any((record.get(k) or "").strip() for k in CORE_SECTIONS)


def parse_collapsed(old_record, new_fields):
    """
    True when a re-parse would replace a record that had content with one that
    has none -- e.g. the PDF was re-issued as a scan (no text layer) or with a
    layout the parser no longer recognises. The caller keeps the old record
    instead of overwriting good data with blanks.
    """
    return bool(old_record) and _has_core(old_record) and not _has_core(new_fields)


def summarise_run(status_records, results):
    """
    Names that need a human: `failed` could not be fetched/parsed this run,
    `missing` are listed by CDC but have no record in the dataset at all (the
    silent gap a kept-previous record can't cover).
    """
    present = {r.get("name") for r in results}
    failed = [r["name"] for r in status_records if r["status"] != "Success"]
    return {"failed": failed, "missing": [n for n in failed if n not in present]}


def diff_texts(old_text, new_text):
    # The text comes from PDFs (untrusted) and is rendered via innerHTML in the
    # dashboards, so every text segment is HTML-escaped here. Only the diff
    # wrapper tags below are real markup.
    if not old_text:
        return html.escape(new_text or "")
    if not new_text:
        return ""

    # Compare with all whitespace removed: PDF extraction moves line breaks and
    # spaces around freely, and those are not changes to the definition. The
    # output keeps new_text's own whitespace.
    old_pos = [i for i, c in enumerate(old_text) if not c.isspace()]
    new_pos = [i for i, c in enumerate(new_text) if not c.isspace()]
    matcher = difflib.SequenceMatcher(
        None, [old_text[i] for i in old_pos], [new_text[i] for i in new_pos])

    def old_segment(i1, i2):
        return html.escape(old_text[old_pos[i1]:old_pos[i2 - 1] + 1])

    def new_segment(j1, j2):
        """(changed text, the whitespace that follows it)"""
        end = new_pos[j2 - 1] + 1
        after = new_pos[j2] if j2 < len(new_pos) else len(new_text)
        return html.escape(new_text[new_pos[j1]:end]), new_text[end:after]

    result = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ('replace', 'delete'):
            result.append(f'<del style="color: #9ca3af;">{old_segment(i1, i2)}</del>')
        if tag == 'equal':
            result.extend(new_segment(j1, j2))
        elif tag in ('insert', 'replace'):
            text, space = new_segment(j1, j2)
            result.append(f'<b style="color: #ea580c; background: #ffedd5;">{text}</b>{space}')
    return "".join(result)


DIFF_FIELDS = ["臨床條件", "檢驗條件", "流行病學條件", "通報定義", "疾病分類", "檢體採檢送驗事項",
               "suspected_case", "probable_case", "confirmed_case"]
# Stored before update tracking existed; it never was a real update date.
PLACEHOLDER_DATE = "2023-01-01"


def same_text(a, b):
    """True if two texts differ in whitespace only."""
    return "".join((a or "").split()) == "".join((b or "").split())


def changed_fields(old_record, new_record):
    """The fields whose wording (not just layout) differs between two parses."""
    return [k for k in DIFF_FIELDS if not same_text(old_record.get(k), new_record.get(k))]


def _text_before(diff_html):
    """Recover the old text from diff_texts() output."""
    without_new = re.sub(r'<b style="[^"]*">.*?</b>', '', diff_html, flags=re.S)
    return html.unescape(re.sub(r'</?del[^>]*>', '', without_new))


def upgrade_record(record):
    """
    Bring a stored record up to the current parser without its PDF.

    The PDF-hash cache skips parsing for unchanged files, so a parser fix would
    otherwise never reach them. Every record keeps its raw `content`, which is
    re-parsed here once per PARSER_VERSION. This is not a CDC update, so
    last_pdf_update stays; stored diffs are rebuilt, and dropped if all they
    showed was layout or page furniture. Pure apart from mutating `record`.
    """
    if record.get("parser_version") == PARSER_VERSION or not record.get("content"):
        return False
    fields = build_record(record["content"], record.get("name"))
    if parse_collapsed(record, fields):
        logger.warning("Re-parse of %s came out empty; keeping the stored parse.", record.get("name"))
        return False

    for k in ("case_classification", "classification_note"):
        record.pop(k, None)
    record.update(fields)
    if record.get("last_pdf_update") == PLACEHOLDER_DATE:
        record["last_pdf_update"] = None

    for k in DIFF_FIELDS:
        diff = record.pop(k + "_diff", None)
        if not diff:
            continue
        before = clean_section_text(_text_before(diff), bare_page_numbers=k != "檢體採檢送驗事項")
        # With several subtypes the old flat field held only the last one, so
        # its diff can't be lined up with the new text (疾病分類_diff can).
        if k.endswith("_case") and len(record.get("case_classification", [])) > 1:
            continue
        if not same_text(before, record.get(k)):
            record[k + "_diff"] = diff_texts(before, record.get(k, ""))
    return True


def refresh_sampling_tables(record, path):
    """
    (Re-)extract the structured sampling tables unless the record already has
    those of the current TABLES_VERSION. They need the document's geometry, so
    unlike upgrade_record this cannot work from `content`. Never fatal: on an
    error the record is left as it was and retried on the next run.
    """
    if record.get("tables_version") == TABLES_VERSION:
        return False
    try:
        record["sampling_tables"] = extract_sampling_tables(path)
    except Exception as e:
        logger.warning("Could not read the sampling tables of %s: %s", record.get("name"), e)
        return False
    record["tables_version"] = TABLES_VERSION
    return True


def main():
    setup_logging()
    try:
        with open("diseases.json", "r", encoding="utf-8") as f:
            existing_data = {d['name']: d for d in json.load(f)}
    except FileNotFoundError:
        existing_data = {}

    links = fetch_disease_links()
    if not links:
        # Listing page unreachable/changed: writing now would wipe the dataset.
        logger.error("No disease links found; leaving existing data untouched.")
        raise SystemExit(1)
    # Filter out confidential AIDS case report – it should not be parsed into case definitions
    links = [d for d in links if "後天免疫缺乏症候群（AIDS）個案報告單" not in d.get('name', '')]
    logger.info("Filtered out confidential entries, remaining %d links.", len(links))
    
    upgraded = [d['name'] for d in existing_data.values() if upgrade_record(d)]
    if upgraded:
        logger.info("Re-parsed %d stored records with parser version %d.", len(upgraded), PARSER_VERSION)

    results = []
    status_records = []
    updated_diseases = []
    
    from datetime import datetime
    now_date_str = datetime.now().strftime("%Y-%m-%d")
    
    for i, disease in enumerate(links):
        logger.info("[%d/%d] Processing %s (%s)...", i + 1, len(links), disease['name'], disease.get('source_category', 'N/A'))
        
        record = {'name': disease['name'], 'category': disease.get('source_category', 'N/A'), 'status': 'Fail', 'issues': [], 'updated_now': False}

        old_disease = existing_data.get(disease['name'])
        actual_pdf_url = get_actual_pdf_url(disease['url'])

        if not actual_pdf_url:
            logger.warning("Failed to get PDF URL for %s", disease['name'])
            record['issues'].append("No PDF Link")
            _keep_previous(results, record, old_disease)
            status_records.append(record)
            continue

        disease['actual_pdf_url'] = actual_pdf_url

        # Check cache via Hash
        expected_hash = old_disease.get('pdf_hash') if old_disease else None
        
        content, pdf_path, current_hash = download_and_extract_pdf(actual_pdf_url, disease['name'], expected_hash)
        
        if not content and current_hash and current_hash == expected_hash:
            # Hash matched perfectly, no need to parse or update
            logger.info("  Unchanged (hash matched); skipping extraction.")
            old_disease['source_category'] = disease.get('source_category', old_disease.get('source_category'))
            # Update the URL just in case CDC changed the URL but kept the same precise file byte-for-byte
            old_disease['actual_pdf_url'] = actual_pdf_url
            if 'last_pdf_update' not in old_disease:
                old_disease['last_pdf_update'] = now_date_str
            refresh_sampling_tables(old_disease, pdf_path)
            results.append(old_disease)
            record['status'] = 'Success'
            status_records.append(record)
            continue
            
        if content is None and current_hash is None:
            logger.warning("Failed to extract content for %s", disease['name'])
            record['issues'].append("Download/Extract Failed")
            _keep_previous(results, record, old_disease)
            status_records.append(record)
            continue
            
        # If we reach here, the Hash is different, it's either new or honestly updated
        logger.info("  Update detected: %s (hash %s)", disease['name'], current_hash[:6])
        
        disease['pdf_hash'] = current_hash
        disease['last_pdf_update'] = now_date_str

        disease['content'] = content
        disease['pdf_path'] = pdf_path
        structured_fields = build_record(content, disease["name"])  # sections + case defs + names/dates
        if parse_collapsed(old_disease, structured_fields):
            # Keep the old pdf_hash too, so this is retried (and reported) every run.
            logger.warning("New document for %s parsed empty; keeping previous record.", disease['name'])
            record['issues'].append("Parsed Empty")
            _keep_previous(results, record, old_disease)
            status_records.append(record)
            continue
        disease.update(structured_fields)
        refresh_sampling_tables(disease, pdf_path)
        
        if old_disease:
            changed = changed_fields(old_disease, disease)
            if changed:
                updated_diseases.append(disease['name'])
                record['updated_now'] = True
                for k in changed:
                    disease[k + "_diff"] = diff_texts(old_disease.get(k, ""), disease.get(k, ""))
            else:
                # Re-issued file, same wording: not an update worth announcing.
                logger.info("  Only layout/metadata changed; keeping the previous update date.")
                disease['last_pdf_update'] = old_disease.get('last_pdf_update')
                for k in DIFF_FIELDS:
                    if old_disease.get(k + "_diff"):
                        disease[k + "_diff"] = old_disease[k + "_diff"]
        
        results.append(disease)
        
        record['status'] = 'Success'
        for k in CORE_SECTIONS:
            val = disease.get(k)
            if not val or not val.strip():
                 record['issues'].append(f"Missing {k}")
        
        status_records.append(record)
        
        time.sleep(0.5)

    write_json("diseases.json", results)
    
    cols = ["name", "url", "source_category", "pdf_path", "臨床條件", "檢驗條件", "流行病學條件", "通報定義", "疾病分類", "檢體採檢送驗事項"]
    write_csv("diseases.csv", results, columns=cols)
    logger.info("Saved diseases.json and diseases.csv")

    # Save metadata with timestamp
    from datetime import datetime
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    metadata = {"last_updated": now_str, **summarise_run(status_records, results)}
    write_json("metadata.json", metadata, indent=None)
    for name in metadata["missing"]:
        logger.error("%s is listed by CDC but has no record in diseases.json.", name)

    # Generate Status Report
    generate_report(status_records, len(links), now_str, updated_diseases)

    logger.info("Done.")


def generate_report(records, total_links, timestamp, updated_diseases=None):
    """Generates status_report.md"""
    if updated_diseases is None:
        updated_diseases = []
        
    success_count = sum(1 for r in records if r['status'] == 'Success')
    fail_count = total_links - success_count
    
    lines = []
    lines.append(f"# Scraper Status Report")
    lines.append(f"**Execution Time:** {timestamp}")
    lines.append(f"")
    
    lines.append(f"## 📢 Latest PDF Updates")
    if updated_diseases:
        lines.append(f"The following disease definitions were updated in this run:  ")
        for ud in updated_diseases:
            lines.append(f"- **{ud}**")
    else:
        lines.append(f"*No updates detected in this run.*")
    lines.append(f"")
    
    lines.append(f"## Summary")
    lines.append(f"- **Total Diseases Found:** {total_links}")
    lines.append(f"- **Successfully Fetched & Parsed:** {success_count}")
    lines.append(f"- **Failed:** {fail_count}")
    lines.append(f"")
    
    lines.append(f"## Detailed Status")
    lines.append(f"| Disease | Status | Category | Issues |")
    lines.append(f"| --- | --- | --- | --- |")
    
    for r in records:
        status_icon = "✅" if r['status'] == 'Success' else "❌"
        issues_str = ", ".join(r['issues']) if r['issues'] else "-"
        
        if r.get('updated_now'):
            status_icon += " 💡 Updated"
            
        # Make issues red if critical
        if r['status'] == 'Fail':
            issues_str = f"**{issues_str}**"
        elif r['issues']:
             # Missing sections in success case
             status_icon = "⚠️"
             issues_str = f"Missing: {issues_str}"
             
        name = r['name'].replace("|", " ")
        cat = r['category'].replace("|", " ")
        
        lines.append(f"| {name} | {status_icon} {r['status']} | {cat} | {issues_str} |")
        
    report_content = "\n".join(lines)
    
    with open("status_report.md", "w", encoding="utf-8") as f:
        f.write(report_content)
        
    logger.info("Generated status_report.md with %d records.", len(records))


if __name__ == "__main__":
    main()
