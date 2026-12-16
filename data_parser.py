"""
data_parser.py - Functions for parsing extracted PDF text into structured data.
Can be run independently to test parsing on local PDFs.
"""
import re
import os
import json
import logging
import unicodedata

logger = logging.getLogger(__name__)
# pdfplumber is imported lazily inside main() so the pure-text parsing
# functions can be imported (and unit-tested) without the heavy PDF stack.

def deduplicate_chars(text, n=4):
    """
    Remove repeated character sequences caused by PDF extraction issues
    (fake-bold text is drawn n times, so every glyph comes out n times).
    e.g., '臨臨臨臨床床床床' -> '臨床' when n=4

    In the CDC PDFs only CJK glyphs and full-width punctuation are affected
    ('（（（（Typhoid Fever））））' -- the Latin text is a real bold font), so any
    non-ASCII run is collapsed. ASCII digits, letters and punctuation repeat
    legitimately ('100000', '......', '____'), so a run of those is only
    collapsed when it sits directly next to another collapsed run, i.e. it is
    part of the same fake-bold stretch ('第第第第1111類類類類' -> '第1類'). On its
    own it is left untouched; collapsing it used to turn '100000' into '100'.
    """
    if not text:
        return text

    # Split into runs of identical characters: [char, length, collapse?]
    runs = []
    for char in text:
        if runs and runs[-1][0] == char:
            runs[-1][1] += 1
        else:
            runs.append([char, 1, False])

    for run in runs:
        run[2] = run[1] >= n and ord(run[0]) > 127

    # Spread to neighbouring exact-multiple runs of other characters.
    changed = True
    while changed:
        changed = False
        for i, run in enumerate(runs):
            if run[2] or run[1] < n or run[1] % n:
                continue
            if (i > 0 and runs[i - 1][2]) or (i + 1 < len(runs) and runs[i + 1][2]):
                run[2] = True
                changed = True

    result = []
    for char, length, collapse in runs:
        if collapse:
            length = length // n + length % n
        result.append(char * length)
    return ''.join(result)

def normalize_text(text):
    """Normalize Unicode text to handle CJK compatibility characters."""
    # NFKC normalization converts compatibility characters to their standard forms
    text = unicodedata.normalize('NFKC', text)
    
    # Convert common half-width punctuation to full-width
    # , -> ，, : -> ：, ; -> ；, ! -> ！, ? -> ？, ( -> （, ) -> ）
    punct_map = str.maketrans({
        ',': '，',
        ':': '：',
        ';': '；',
        '!': '！',
        '?': '？',
        '(': '（',
        ')': '）'
    })
    text = text.translate(punct_map)

    # Handle quadruple-repeated chars from some PDF extractions
    text = deduplicate_chars(text, 4)
    return text

# Page-footer / boilerplate that PDF extraction sometimes leaves inside a
# parsed section. All are matched against a single (stripped) line so they
# cannot eat legitimate content that merely mentions, e.g., 疾病管制署 mid-sentence.
_FOOTER_PAGE = re.compile(
    r'^(?:\d+\s*/\s*\d+|第?\s*\d+\s*頁(?:\s*/\s*共?\s*\d+\s*頁)?|[-–—]\s*\d+\s*[-–—])$'
)
_FOOTER_DATE = re.compile(
    r'^\d{2,3}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日\s*'
    r'(?:修訂|核定|公告|訂定|制定|增訂|修正|發布)?$'
)
_FOOTER_AGENCY = re.compile(r'疾病管制署.*(?:FAX|傳真|電話|（0\d|\(0\d)')
# Some case-definition PDFs append a blank case-report form; it starts with a
# 【密件】 title line. Everything from there on is form noise, not a definition.
_FORM_BOUNDARY = re.compile(r'^\s*【密件】')


def clean_section_text(text):
    """
    Remove page-footer/boilerplate noise left inside a parsed section:
    standalone page numbers, approval/revision date stamps, the agency contact
    footer, and any embedded case-report-form block (cut at its 【密件】 boundary).

    Pure and idempotent; only whole noise lines are dropped, so legitimate text
    is never partially mangled.
    """
    if not text:
        return text
    out = []
    for line in text.split('\n'):
        if _FORM_BOUNDARY.match(line):
            break  # form block begins here -> drop it and everything after
        stripped = line.strip()
        if (_FOOTER_PAGE.match(stripped)
                or _FOOTER_DATE.match(stripped)
                or _FOOTER_AGENCY.search(stripped)):
            continue
        out.append(line)
    return '\n'.join(out).strip()


def parse_disease_content(content):
    """
    Parses the raw content string into specific sections.
    Returns a dictionary with 6 keys for disease definitions.
    """
    sections = {
        "臨床條件": "",
        "檢驗條件": "",
        "流行病學條件": "",
        "通報定義": "",
        "疾病分類": "",
        "檢體採檢送驗事項": ""
    }
    
    # Map header keywords to keys in the sections dict
    # Using a list to ensure priority if needed, but here keys are distinct
    headers_map = [
        "臨床條件",
        "檢驗條件",
        "流行病學條件",
        "通報定義",
        "疾病分類",
        "病例分類", # Alias for 疾病分類
        "檢體採檢送驗事項"
    ]

    # Normalize Unicode to handle CJK compatibility characters
    content = normalize_text(content)
    
    lines = content.split('\n')
    current_section = None
    buffer = []

    # Regex to match: numeral (一、 or 壹、 or 1.) + optional prefix (e.g. "AFP ") + Header Name + end or colon
    # The header should be at end of line or followed by colon/whitespace only
    # matches: "一、 臨床條件", "一、 AFP 臨床條件", NOT "臨床條件一、(二)..."
    header_pattern = re.compile(
        r'^\s*([一二三四五六壹貳參肆伍陸0-9])\s*[、.]\s*'  # Require numeral
        r'(?:\S+\s+)?'  # Optional prefix like "AFP "
        r'(' + '|'.join(headers_map) + r')'  # Header name
        r'\s*[:：]?\s*$'  # End of line (optionally with colon)
    )

    for line in lines:
        stripped_line = line.strip()
        match = header_pattern.match(stripped_line)
        
        if match:
             header_name = match.group(2)  # Group 2 is the header name (group 1 is the numeral)
             
             # Handle aliases
             if header_name == "病例分類":
                 header_name = "疾病分類"

             # Check if this strictly matches one of our known headers
             if header_name in sections:
                 # Save previous section
                 if current_section and current_section in sections:
                     sections[current_section] = "\n".join(buffer).strip()
                 
                 current_section = header_name
                 buffer = []
                 continue

        if current_section:
            buffer.append(line) # Keep original whitespace/indentation in buffer? user asked for simple
            
    if current_section and current_section in sections:
        sections[current_section] = "\n".join(buffer).strip()

    # Strip page-footer/boilerplate noise from every section before anything
    # downstream (incl. the case-definition parse) sees it.
    for key in sections:
        sections[key] = clean_section_text(sections[key])

    # Parse Case Definitions automatically
    # Note: parse_case_definitions is defined later in the file, but available at runtime
    case_defs = parse_case_definitions(sections.get("疾病分類", ""))
    case_defs = {k: clean_section_text(v) for k, v in case_defs.items()}
    sections.update(case_defs)

    return sections


def extract_english_name(content):
    """
    Extracts English name from the first few lines of content.
    Typically found inside parentheses: (English Name) or （English Name）
    """
    # Look at the first 300 characters or 6 lines (to avoid picking up sub-types in clinical conditions)
    head_lines = content.split("\n")[:6]
    head = "\n".join(head_lines)
    
    # Strategy 1: Pattern to find content inside parens
    # Matches ( English Name ) or （ English Name ）, possibly multi-line
    pattern = re.compile(r'[（\(]([\s\S]*?)[）\)]')
    
    matches = pattern.findall(head)
    for m in matches:
        # Filter out short things like (一) or (1)
        cleaned = m.strip().replace("\n", " ")
        cleaned = re.sub(r'\s+', ' ', cleaned) # collapse spaces
        
        # Must be longer than 2 chars
        if len(cleaned) <= 2:
            continue
            
        # Must NOT contain Chinese characters
        # Range of common CJK characters: 4E00-9FFF
        if re.search(r'[\u4e00-\u9fff]', cleaned):
            continue
            
        # Must contain at least one English letter
        if not re.search(r'[a-zA-Z]', cleaned):
            continue

        return cleaned.replace('，', ',').replace('：', ':')

    # Strategy 2: If no parenthesized name found, look for a line that is mostly English
    # usually on line 2 or 3
    for line in head_lines[:6]:
        line = line.strip()
        if not line: 
            continue
        
        # Skip if it looks like "一、" or "附件"
        if re.match(r'^[一二三四五六0-9]', line) or "附件" in line:
            continue
            
        # Check if line is purely English/Punctuation (allow some symbols)
        # Remove common punctuation allowed in names: - , space, and full-width comma
        check = re.sub(r'[A-Za-z\s\-,，]', '', line)
        if len(check) == 0 and len(line) > 3:
             return line.replace('，', ',').replace('：', ':')

    return ""

def parse_case_definitions(classification_text):
    """
    Parses '疾病分類' text to extract structured case definitions.
    Returns a dict with 'suspected_case', 'probable_case', 'confirmed_case'.
    """
    if not classification_text:
        return {}

    definitions = {
        'suspected_case': '',
        'probable_case': '',
        'confirmed_case': ''
    }
    
    # Normalize for easier matching
    text = normalize_text(classification_text)
    
    # We want to split by keywords but keep the content.
    # Keywords: 可能病例, 極可能病例, 確定病例
    # Usually preceded by (一), (二) etc.
    
    # Strategy: Find all indices of these keywords
    # Map keyword -> "suspected_case", etc.
    key_map = {
        "極可能病例": "probable_case", # Must check "極可能" before "可能" to avoid partial match if we regex naively
        "可能病例": "suspected_case",
        "確定病例": "confirmed_case"
    }
    
    # We can iterate through the lines and see if a line STARTS with one of these (ignoring numbering)
    lines = text.split('\n')
    current_key = None
    buffer = []
    
    # Pattern: ^\s*(\(.*\)|[0-9]+\.|[一二三四]+\、)?\s*(keyword)\s*[:：]?
    # Matches: "(一) 可能病例:", "1. 確定病例", "確定病例："
    pattern = re.compile(r'^\s*(?:[\(（][一二三四0-9]+[\)）]|[0-9]+\.|[一二三四]\、)?\s*(極可能病例|可能病例|確定病例)\s*[:：]?')
    
    for line in lines:
        line = line.strip()
        match = pattern.match(line)
        if match:
            # We found a new header
            found_keyword = match.group(1)
            
            # Save previous buffer
            if current_key:
                definitions[current_key] = "\n".join(buffer).strip()
            
            # Start new section
            current_key = key_map.get(found_keyword)
            # Add the rest of the line (after the header) to buffer?
            # e.g. "(一) 可能病例: some text..." -> "some text..."
            # Or keep the whole line? User probably wants the content.
            # Usually the header line implies the title, we can strip it or keep it.
            # If we want structured data PROBABLY we strip the header title "可能病例".
            
            # Let's remove the header part from the line
            # match.end() gives end of match
            content_part = line[match.end():].strip()
            buffer = [content_part] if content_part else []
            
        elif current_key:
            buffer.append(line)
            
    # Save last buffer
    if current_key:
        definitions[current_key] = "\n".join(buffer).strip()

    return definitions


def build_record(content):
    """
    Turn raw extracted PDF text into the full structured field set for a case
    definition: the parsed sections (incl. cleaned structured suspected/probable/
    confirmed_case) plus english_name.

    This is the SINGLE parse path shared by the daily scraper (scraper.main) and
    the offline reprocessor (data_parser.main), so english_name and the sections
    can never drift apart again. Pure: no network / file IO.
    """
    fields = parse_disease_content(content)  # normalises + cleans internally
    fields["english_name"] = extract_english_name(normalize_text(content))
    return fields


def main():
    """
    Independent execution: Read local PDFs and test the parser.
    Updates diseases.json if it exists.
    """
    import pdfplumber  # local import: only needed when reading PDFs directly
    from cdc_common import setup_logging
    setup_logging()

    pdf_dir = "pdfs"
    json_path = "diseases.json"

    if not os.path.exists(pdf_dir):
        logger.error("Directory %s not found.", pdf_dir)
        return

    logger.info("Testing parser on files in %s/...", pdf_dir)
    
    processed_count = 0
    updated_data = []
    
    # Load existing JSON to preserve other fields (url, source_category) if we want to save back
    existing_map = {}
    if os.path.exists(json_path):
        with open(json_path, "r", encoding="utf-8") as f:
            existing_data = json.load(f)
            for d in existing_data:
                existing_map[d['name']] = d
    
    files = [f for f in os.listdir(pdf_dir) if f.endswith(".pdf")]
    
    for filename in sorted(files):
        disease_name = filename.replace(".pdf", "").replace("_", "/")
        pdf_path = os.path.join(pdf_dir, filename)
        
        # Extract text via pdfplumber
        text = ""
        try:
            with pdfplumber.open(pdf_path) as pdf:
                for page in pdf.pages:
                    extract = page.extract_text()
                    if extract:
                        text += extract + "\n"
        except Exception as e:
            logger.warning("Error reading %s: %s", filename, e)
            continue
            
        # Parse (single shared path: sections + case defs + english_name)
        parsed = build_record(text)
        english_name = parsed["english_name"]

        # Check if parsing found anything
        filled_sections = sum(1 for v in parsed.values() if v)
        logger.info("Parsed %s: found %d/9 sections, English: %s", disease_name, filled_sections, english_name)
        
        # Update existing record - try to find by name (handle _ vs / differences)
        record = None
        for name, r in existing_map.items():
            # Match by normalizing both names
            if name.replace("/", "_") == disease_name.replace("/", "_"):
                record = r
                break
        
        if record:
            # Only update the parsed fields (incl. english_name), keep existing
            # url, source_category, etc.
            for k, v in parsed.items():
                record[k] = v
            record['content'] = normalize_text(text.strip())
            updated_data.append(record)
        else:
            # Create new record stub (no url available)
            new_record = {'name': disease_name, 'content': normalize_text(text.strip())}
            new_record.update(parsed)
            updated_data.append(new_record)
            logger.warning("No existing record found for %s", disease_name)
            
        processed_count += 1

    # Save back to JSON?? 
    # The user said "exec parser directly so I don't have to re-download".
    # This implies we should update the data source.
    if updated_data:
        # Sort by name or preserve order? Let's preserve order from existing if possible
        # Currently updated_data is sorted by filename.
        
        # Let's write to diseases.json
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(updated_data, f, ensure_ascii=False, indent=2)
        logger.info("Updated %s with parsed data from %d PDFs.", json_path, processed_count)
        
        # Also update CSV
        from cdc_common import write_csv
        cols = ["name", "url", "source_category", "pdf_path", "臨床條件", "檢驗條件", "流行病學條件", "通報定義", "疾病分類", "檢體採檢送驗事項"]
        write_csv("diseases.csv", updated_data, columns=cols)
        logger.info("Updated diseases.csv")

if __name__ == "__main__":
    main()
