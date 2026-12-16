import os
import re
import json
import time
import logging
import unicodedata
import urllib.parse
from bs4 import BeautifulSoup
from datetime import datetime

from scraper import diff_texts
from data_parser import clean_section_text, deduplicate_chars
from cdc_common import BASE_URL, fetch, download_pdf, write_csv, write_json, setup_logging

logger = logging.getLogger(__name__)

MANUAL_LIST_URL = "https://www.cdc.gov.tw/Category/DiseaseManual/bU9xd21vK0l5S3gwb3VUTldqdVNnQT09"


def parse_manual_listing(html):
    """
    Parse one manual listing page's HTML.
    Returns (manual_links, pagination_urls):
      - manual_links: list of {'name', 'url'} disease entries on this page
      - pagination_urls: absolute URLs of other listing pages linked from here
    Kept pure (no network) so it can be unit-tested offline.
    """
    soup = BeautifulSoup(html, 'html.parser')

    links = []
    for a in soup.select('ul.infectious_disease_ul a[href]'):
        href = a['href']
        text = a.text.strip().replace('工作手冊', '').replace('.pdf', '')
        if '/File/' in href or '/Category/MPage/' in href or '/Category/ListContent/' in href:
            full_url = urllib.parse.urljoin(BASE_URL, href)
            if text:
                links.append({'name': text, 'url': full_url})

    pagination_urls = []
    for a in soup.select('.pagination a[href], nav.pagination a[href], ul.pagination a[href]'):
        href = a.get('href', '').strip()
        if href and href not in ('#',):
            pagination_urls.append(urllib.parse.urljoin(BASE_URL, href))

    return links, pagination_urls


def get_manual_links(base_url=MANUAL_LIST_URL, max_pages=30):
    """
    Fetch all disease manual links, following pagination if present.

    Crawls the listing starting at base_url, discovering further pages from the
    pagination bar (bounded by max_pages). De-duplicates by URL. If the site has
    no pagination this simply returns the single page's links, matching the
    previous behaviour.
    """
    to_visit = [base_url]
    visited = set()
    seen_urls = set()
    results = []

    while to_visit and len(visited) < max_pages:
        url = to_visit.pop(0)
        if url in visited:
            continue
        visited.add(url)

        try:
            r = fetch(url)
            r.encoding = 'utf-8'
        except Exception as e:
            logger.warning("Error fetching listing page %s: %s", url, e)
            continue

        links, pages = parse_manual_listing(r.text)
        for link in links:
            if link['url'] not in seen_urls:
                seen_urls.add(link['url'])
                results.append(link)

        for page_url in pages:
            if page_url not in visited and page_url not in to_visit:
                to_visit.append(page_url)

    return results

def get_actual_pdf_link(detail_url):
    """Fetches the detail page and extracts the actual .pdf upload link."""
    r = fetch(detail_url)
    soup = BeautifulSoup(r.text, 'html.parser')
    
    for a in soup.select('a[href]'):
        if '.pdf' in a['href'].lower() or '/File/Get/' in a['href']:
            # Prevent circular reference if it points back to itself
            full_url = urllib.parse.urljoin("https://www.cdc.gov.tw", a['href'])
            if full_url != detail_url:
                return full_url
    # If no further PDF link found, maybe the detail_url itself is a PDF delivery endpoint
    return detail_url

MANUAL_SECTIONS = [
    "疾病概述", "致病原", "流行病學", "傳染窩", "傳染方式",
    "潛伏期", "可傳染期", "感受性及抵抗力", "病例定義", "檢體採檢送驗事項", "防疫措施"
]


# Headings that mean the same as one of MANUAL_SECTIONS.
SECTION_ALIASES = {"傳染途徑": "傳染方式"}

_CN_NUM = "一二三四五六七八九十壹貳參肆伍陸柒捌玖拾"


def parse_manual_text(text):
    """
    Parses text into sections based on typical headers. Two heading styles
    are recognised:
        一、疾病概述（Disease description）      numbered list (most manuals)
        第二節 致病原 / 第三章 防疫措施           chapter/section style
    Table-of-contents lines never match because of their trailing dot leaders.
    """
    # Some manuals draw headings as fake bold (every glyph four times).
    text = deduplicate_chars(text or "", 4)

    names = MANUAL_SECTIONS + list(SECTION_ALIASES)
    header_pattern = re.compile(
        r'^\s*(?:[' + _CN_NUM + r']+\s*[、.]|第\s*[' + _CN_NUM + r']+\s*[章節]\s*、?)\s*'
        r'(' + '|'.join(names) + r')'
        r'(?:\s*[（\(][A-Za-z\s\-]+[）\)])?\s*$', re.IGNORECASE
    )
    # Any other chapter/section heading ends the section being collected, so a
    # chapter-style manual doesn't pour its remaining chapters into the last match.
    other_heading = re.compile(r'^第\s*[' + _CN_NUM + r']+\s*[章節]\s*、?\s*\S')

    sections = {k: "" for k in MANUAL_SECTIONS}
    current_section = None
    buffer = []

    def close():
        # First non-empty occurrence wins: a later sub-heading with the same
        # name (e.g. "一、流行病學" inside another chapter) must not replace it.
        if current_section and not sections[current_section]:
            sections[current_section] = "\n".join(buffer).strip()

    for line in text.split('\n'):
        # Ignore page footers/headers or pagination markers
        stripped = line.strip()
        if stripped.endswith("年修訂") or "工作手冊" in stripped and "－" in stripped:
            continue

        # PDFs sometimes encode heading glyphs as CJK compatibility characters
        # (e.g. U+F9D1 for 六); normalise for matching only, body text is kept as is.
        heading = unicodedata.normalize('NFKC', stripped)
        match = header_pattern.match(heading)
        if match:
            close()
            header_name = match.group(1)
            current_section = SECTION_ALIASES.get(header_name, header_name)
            buffer = []
            continue
        if other_heading.match(heading) and not heading.endswith(('.', '…')):
            close()
            current_section = None
            buffer = []
            continue

        if current_section:
            buffer.append(line)

    close()

    for key in sections:
        sections[key] = clean_section_text(sections[key])

    return sections

def _has_sections(record):
    """True if at least one parsed manual section has text."""
    return any((record.get(k) or "").strip() for k in MANUAL_SECTIONS)


def _keep_previous(results, old_record, name, reason):
    """
    Retain the last-known-good manual when this run could not fetch or parse
    it, so a transient CDC hiccup doesn't drop it from disease_manuals.json.
    """
    if old_record:
        logger.warning("%s: %s; keeping previous record.", name, reason)
        results.append(old_record)
        return True
    logger.warning("%s: %s; no previous record to keep.", name, reason)
    return False


def main():
    setup_logging()
    pdf_dir = "manual_pdfs"
    os.makedirs(pdf_dir, exist_ok=True)
    
    try:
        with open("disease_manuals.json", "r", encoding="utf-8") as f:
            existing_data = {d['name']: d for d in json.load(f)}
    except FileNotFoundError:
        existing_data = {}
    
    now_date_str = datetime.now().strftime("%Y-%m-%d")
    
    logger.info("Fetching manual list...")
    links = get_manual_links()
    logger.info("Found %d manual links.", len(links))
    if not links:
        # Listing page unreachable/changed: writing now would wipe the dataset.
        logger.error("No manual links found; leaving existing data untouched.")
        raise SystemExit(1)
    
    results = []
    
    for i, disease in enumerate(links):
        name = disease['name']
        list_url = disease['url']
        logger.info("[%d/%d] Processing %s...", i + 1, len(links), name)

        old_record = existing_data.get(name)
        expected_hash = old_record.get('pdf_hash') if old_record else None

        try:
            pdf_url = get_actual_pdf_link(list_url)
        except Exception as e:
            _keep_previous(results, old_record, name, f"detail page error ({e})")
            continue
        if not pdf_url:
            _keep_previous(results, old_record, name, "no PDF link")
            continue

        # A record with no parsed sections is re-parsed every run even if the
        # file is unchanged, so a parser fix reaches it despite the hash cache.
        reparse = bool(old_record) and not _has_sections(old_record)

        # Download (+ hash + text extraction) via the shared helper.
        try:
            text, pdf_path, current_hash = download_pdf(
                pdf_url, pdf_dir, name, None if reparse else expected_hash)
        except Exception as e:
            _keep_previous(results, old_record, name, f"download/extract error ({e})")
            continue

        if text is None and current_hash == expected_hash:
            logger.info("  Unchanged (hash matched); skipping extraction.")
            # Update the URL just in case
            old_record['url'] = pdf_url
            if 'last_pdf_update' not in old_record:
                old_record['last_pdf_update'] = now_date_str
            results.append(old_record)
            continue

        # Parse
        parsed_sections = parse_manual_text(text)
        if reparse and current_hash == expected_hash:
            # Same file as before: not a CDC update, so no new date and no diff.
            if _has_sections(parsed_sections):
                logger.info("  Parser now reads %s; filling in sections.", name)
                old_record.update(parsed_sections)
            old_record['url'] = pdf_url
            results.append(old_record)
            continue

        logger.info("  Update detected: %s (hash %s)", name, current_hash[:6])
        if old_record and _has_sections(old_record) and not _has_sections(parsed_sections):
            # Old pdf_hash is kept, so this is retried (and logged) every run.
            _keep_previous(results, old_record, name, "new document parsed empty")
            continue

        record = {
            'name': name,
            'url': pdf_url, # Reference direct PDF
            'pdf_hash': current_hash,
            'last_pdf_update': now_date_str,
            **parsed_sections
        }
        
        if old_record:
            for k in MANUAL_SECTIONS:
                val_old = old_record.get(k, "")
                val_new = parsed_sections.get(k, "")
                if val_old != val_new:
                    record[k + "_diff"] = diff_texts(val_old, val_new)
                    
        results.append(record)

        time.sleep(0.5)

    write_json("disease_manuals.json", results)

    write_csv("disease_manuals.csv", results)

    logger.info("Finished parsing %d manuals.", len(results))

if __name__ == "__main__":
    main()

