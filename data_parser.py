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
    text = re.sub(r'(https?)：//', r'\1://', text)  # keep URLs usable

    # Handle quadruple-repeated chars from some PDF extractions
    text = deduplicate_chars(text, 4)
    return text

# Page-footer / boilerplate that PDF extraction sometimes leaves inside a
# parsed section. All are matched against a single (stripped) line so they
# cannot eat legitimate content that merely mentions, e.g., 疾病管制署 mid-sentence.
_FOOTER_PAGE = re.compile(
    r'^(?:\d+\s*/\s*\d+|第?\s*\d+\s*頁(?:\s*/\s*共?\s*\d+\s*頁)?|[-–—]\s*\d+\s*[-–—])$'
)
# Revision stamp on a line of its own: '114年11月修訂', '2019年10月',
# '2026年10月29日', '修訂日期：113 年 8 月 5 日',
# '2024年11月12日修訂，2025年1月1日實施'.
_FOOTER_DATE = re.compile(
    r'^(?:修訂日期\s*[:：]\s*)?'
    r'(?P<year>\d{2,4})\s*年\s*(?P<month>\d{1,2})\s*月(?:\s*(?P<day>\d{1,2})\s*日)?\s*'
    r'(?:修訂|核定|公告|訂定|制定|增訂|修正|發布)?'
    r'(?:\s*[，,]\s*\d{2,4}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?\s*(?:起)?(?:實施|生效))?$'
)
# '李斯特菌症（Listeriosis）病例定義-1'
_FOOTER_TITLE = re.compile(r'^.{1,60}病例定義\s*[-–—]\s*\d{1,3}$')
# A page number alone on its line. Only safe in the prose sections: inside a
# flattened 採檢 table a lone number can be a real cell value.
_BARE_PAGE = re.compile(r'^\d{1,3}$')
_FOOTER_AGENCY = re.compile(r'疾病管制署.*(?:FAX|傳真|電話|（0\d|\(0\d)')
# Some case-definition PDFs append a blank case-report form; it starts with a
# 【密件】 title line. Everything from there on is form noise, not a definition.
_FORM_BOUNDARY = re.compile(r'^\s*【密件】')


def is_noise_line(line, bare_page_numbers=False):
    """True if a whole line is page furniture rather than document content."""
    stripped = line.strip()
    return bool(_FOOTER_PAGE.match(stripped)
                or _FOOTER_DATE.match(stripped)
                or _FOOTER_TITLE.match(stripped)
                or _FOOTER_AGENCY.search(stripped)
                or (bare_page_numbers and _BARE_PAGE.match(stripped)))


def clean_section_text(text, bare_page_numbers=False):
    """
    Remove page-footer/boilerplate noise left inside a parsed section:
    standalone page numbers, approval/revision date stamps, the agency contact
    footer, and any embedded case-report-form block (cut at its 【密件】 boundary).
    bare_page_numbers also drops lines that are just '1', '2', ... (prose only).

    Pure and idempotent; only whole noise lines are dropped, so legitimate text
    is never partially mangled.
    """
    if not text:
        return text
    out = []
    for line in text.split('\n'):
        if _FORM_BOUNDARY.match(line):
            break  # form block begins here -> drop it and everything after
        if is_noise_line(line, bare_page_numbers):
            continue
        out.append(line)
    return '\n'.join(out).strip()


# --- Re-joining lines that the PDF layout broke mid-sentence ----------------

_CJK = r'\u3000-\u303f\u4e00-\u9fff\uff00-\uffef'
# A line starting with one of these opens a new item...
_ITEM_START = re.compile(
    r'^(?:[（(][一二三四五六七八九十0-9]{1,3}[）)]|\d{1,2}\s*[.、](?!\d)|[一二三四五六七八九十]{1,3}\s*、'
    r'|[A-Za-z][.、)）]\s*[\u4e00-\u9fff]|[※*＊●•◆■□]|[-–]\s|備?註\s*\d*\s*[：:]|NA\b|【)')
# ...unless it is a wrapped cross-reference: "第\n（一）項", "、\n（二）、（四）", "陽性\n※1。"
_WRAPPED_REFERENCE = re.compile(r'^(?:[（(][一二三四五六七八九十0-9]{1,3}[）)](?:\s*[項、，。]|[之或及與])|※\s*\d+\s*。)')
_CRITERIA_INTRO = re.compile(r'^(?:同時)?(?:具有|具備|符合)(?:以下|下列)')
_LABEL_START = re.compile(r'^[\u4e00-\u9fff]{2,8}：')


def _visual_width(line):
    """CJK characters print twice as wide as Latin ones."""
    return sum(2 if re.match('[' + _CJK + ']', ch) else 1 for ch in line)


def _continues(prev, line, width):
    """True if `line` is the rest of the sentence that `prev` started."""
    if prev.endswith(('第', '、')):
        return True
    if _WRAPPED_REFERENCE.match(line) and not prev.endswith(('。', '；', '：', '？', '！')):
        return True
    if (_ITEM_START.match(line) or prev.endswith(('。', '：', '？', '！')) or prev == 'NA'
            or re.match(r'^【.*】$', prev)):
        return False
    header = _CASE_HEADER.match(prev)
    if header and header.end() == len(prev):       # "（一） 可能病例" without a colon
        return False
    if prev.count('（') > prev.count('）'):         # still inside a parenthesis
        return True
    if _CRITERIA_INTRO.match(line) and not prev.endswith(('且', '並', '及', '與', '或', '，')):
        return False
    # A short line followed by "警示徵象：..." ended early on purpose.
    return not (_visual_width(prev) < width * 0.85 and _LABEL_START.match(line))


def tidy_spacing(text):
    """Undo justified letter-spacing: '素 免 疫 分 析 法 （ EIA ）' -> '素免疫分析法（EIA）'."""
    def squeeze(match):
        return re.sub(r'(?<=[' + _CJK + r']) (?=\S)|(?<=\S) (?=[' + _CJK + r'])', '', match.group(0))
    return re.sub(r'(?:[' + _CJK + r'] ){3,}(?:[A-Za-z0-9/-]+ (?:[' + _CJK + r'] ?)+)*[' + _CJK + r']?', squeeze, text)


def join_wrapped_lines(text):
    """
    Undo the hard line breaks a PDF puts in the middle of sentences, keeping
    real ones (list items, headings, paragraphs ending in 。). Only whitespace
    is ever added or removed. Pure and idempotent.
    """
    lines = [tidy_spacing(l.strip()) for l in (text or "").split('\n')]
    width = max(map(_visual_width, lines), default=0)
    out = []
    prev = ""     # last source line (its own width decides, not the joined one)
    for line in lines:
        if out and prev and line and _continues(prev, line, width):
            ascii_seam = (re.match(r'[A-Za-z0-9(]', line) and re.search(r'[A-Za-z0-9.,;)]$', out[-1])
                          and '://' not in out[-1].split()[-1])
            out[-1] += (' ' if ascii_seam else '') + line
        else:
            out.append(line)
        prev = line
    return '\n'.join(out).strip()


def extract_revision_date(content):
    """
    The newest revision date printed in the document, as 'YYYY-MM-DD' or
    'YYYY-MM' (many documents print no day), or None if it prints none. ROC
    years are converted. Only stamps on a line of their own count, so a date
    mentioned in a criterion is never mistaken for one.
    """
    dates = []
    for line in normalize_text(content or "").split('\n'):
        if _FORM_BOUNDARY.match(line):
            break
        m = _FOOTER_DATE.match(line.strip())
        if not m:
            continue
        year, month = int(m.group('year')), int(m.group('month'))
        year += 1911 if year < 1000 else 0
        if not (1990 <= year <= 2100 and 1 <= month <= 12):
            continue
        date = f"{year:04d}-{month:02d}"
        if m.group('day'):
            date += f"-{int(m.group('day')):02d}"
        dates.append(date)
    return max(dates) if dates else None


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
    # Heading with its whole content on the same line: "三、流行病學條件：NA".
    # Chinese numerals only, so a numbered list item is never taken for one.
    inline_header = re.compile(
        r'^\s*([一二三四五六壹貳參肆伍陸])\s*[、.]\s*(?:\S+\s+)?'
        r'(' + '|'.join(headers_map) + r')\s*[:：]\s*(\S.*)$'
    )
    # Unnumbered title of an appended sampling table:
    # "水痘併發症檢體採檢與檢驗方法", "「球黴菌症」檢體採檢及運送規定".
    sampling_title = re.compile(r'^\S{0,20}檢體採檢[及與]\S{2,8}$')

    for line in lines:
        stripped_line = line.strip()
        match = header_pattern.match(stripped_line) or inline_header.match(stripped_line)

        if (current_section and current_section != "檢體採檢送驗事項"
                and sampling_title.match(stripped_line)):
            sections[current_section] = "\n".join(buffer).strip()
            current_section = "檢體採檢送驗事項"
            buffer = [line]
            continue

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
                 buffer = [match.group(3)] if match.re is inline_header else []
                 continue

        if current_section:
            buffer.append(line) # Keep original whitespace/indentation in buffer? user asked for simple
            
    if current_section and current_section in sections:
        sections[current_section] = "\n".join(buffer).strip()

    # Strip page-footer/boilerplate noise from every section before anything
    # downstream (incl. the case-definition parse) sees it.
    for key in sections:
        sections[key] = clean_section_text(
            sections[key], bare_page_numbers=key != "檢體採檢送驗事項")

    # Structured classification: the full list, plus the flat fields.
    note, classes = parse_case_classification(sections["疾病分類"])
    # Join wrapped lines last: everything above works on the original lines.
    for key in sections:
        # A flattened sampling table has no sentences to repair.
        if key != "檢體採檢送驗事項" or not re.search(r'採檢\s*(?:項目|目的)', sections[key]):
            sections[key] = join_wrapped_lines(sections[key])
    note = join_wrapped_lines(note)
    for entry in classes:
        for key in CASE_KEYS.values():
            entry[key] = join_wrapped_lines(entry[key])
    if classes:
        sections.update(flatten_classification(classes))
        sections["case_classification"] = classes
    if note:
        sections["classification_note"] = note

    return sections


def extract_english_name(content):
    """
    Extracts English name from the first few lines of content.
    Typically found inside parentheses: (English Name) or （English Name）
    """
    # Only the title block: stop at the first numbered section, so a symptom such
    # as （Paroxysmal cough） or （≧38°C） can't be taken for the disease name.
    head_lines = []
    for line in content.split("\n")[:6]:
        if re.match(r'^\s*[一壹1]\s*[、.]', line):
            break
        head_lines.append(line)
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

CASE_KEYS = {
    "可能病例": "suspected_case",
    "極可能病例": "probable_case",
    "確定病例": "confirmed_case",
}
_NUMBERING = r'(?:[\(（][一二三四五六七八九十0-9]+[\)）]|[0-9]+\s*\.|[一二三四五六七八九十]+\s*、)'
# "（一） 可能病例：", "1. 確定病例", "確定病例：", and with the subtype in front:
# "（一） AFP 確定病例：". The subtype form needs both numbering and a colon.
_CASE_HEADER = re.compile(
    r'^\s*' + _NUMBERING + r'?\s*(?P<key>極可能病例|可能病例|確定病例)\s*[:：]?')
_PREFIXED_CASE_HEADER = re.compile(
    r'^\s*' + _NUMBERING + r'\s*(?P<subtype>[^\s，。：:（）()符]{1,12}?)\s*'
    r'(?P<key>極可能病例|可能病例|確定病例)\s*[:：]')
_SUBTYPE_HEADER = re.compile(r'^\s*' + _NUMBERING + r'\s*(?P<subtype>[^。；]{2,60}?)\s*[:：]?\s*$')


def count_case_headers(classification_text):
    """How many 可能/極可能/確定病例 headings the text contains (for QA)."""
    return sum(1 for line in normalize_text(classification_text or "").split('\n')
               if _CASE_HEADER.match(line) or _PREFIXED_CASE_HEADER.match(line))


def parse_case_classification(classification_text):
    """
    Parse '疾病分類' into (note, classes).

    classes is a list with one entry per subtype, in document order:
        {"subtype": "食因型肉毒桿菌中毒", "suspected_case": "",
         "probable_case": "...", "confirmed_case": "..."}
    Most diseases have a single entry with subtype "". A subtype heading is a
    short numbered line directly followed by a case heading ("（二） 漢他病毒肺
    症候群" / "1. 可能病例：NA").

    note is any text before the first heading (e.g. 由防疫醫師審查判定).
    """
    lines = [l.strip() for l in normalize_text(classification_text or "").split('\n')]
    following = [""] * len(lines)      # next non-blank line
    upcoming = ""
    for i in range(len(lines) - 1, -1, -1):
        following[i] = upcoming
        upcoming = lines[i] or upcoming

    note, classes, buffer = [], [], []
    current = key = None

    def start(subtype):
        entry = {"subtype": subtype, "suspected_case": "", "probable_case": "", "confirmed_case": ""}
        classes.append(entry)
        return entry

    def close():
        if current is not None and key:
            current[key] = "\n".join(buffer).strip()

    for i, line in enumerate(lines):
        header = _CASE_HEADER.match(line)
        prefixed = None if header else _PREFIXED_CASE_HEADER.match(line)
        if header or prefixed:
            close()
            new_key = CASE_KEYS[(header or prefixed).group("key")]
            if prefixed:
                if current is None or current["subtype"] != prefixed.group("subtype"):
                    current = start(prefixed.group("subtype"))
            elif current is None or current[new_key]:
                # A repeated heading always opens a new entry: never overwrite.
                current = start("")
            key = new_key
            rest = line[(header or prefixed).end():].strip()
            buffer = [rest] if rest else []
            continue

        subtype = _SUBTYPE_HEADER.match(line)
        if (subtype and _CASE_HEADER.match(following[i])
                and not re.search(r'符合|具有|條件|排除', line)):
            close()
            current, key, buffer = start(subtype.group("subtype")), None, []
            continue

        if key:
            buffer.append(line)
        elif current is None:
            note.append(line)
    close()

    return "\n".join(note).strip() if classes else "", classes


def flatten_classification(classes):
    """
    The flat suspected/probable/confirmed_case strings. With several subtypes,
    each part is labelled 【subtype】 so no subtype is lost or misattributed.
    """
    flat = {}
    for key in CASE_KEYS.values():
        if len(classes) == 1 and not classes[0]["subtype"]:
            flat[key] = classes[0][key]
        else:
            flat[key] = "\n".join(
                f"【{c['subtype'] or '未標示分型'}】\n{c[key]}" for c in classes if c[key])
    return flat


def parse_case_definitions(classification_text):
    """
    Parses '疾病分類' text to extract structured case definitions.
    Returns a dict with 'suspected_case', 'probable_case', 'confirmed_case'.
    """
    if not classification_text:
        return {}
    return flatten_classification(parse_case_classification(classification_text)[1])


# Documents that print no English name at all. Keyed by the CDC listing name.
ENGLISH_NAME_FALLBACK = {
    "新型A型流感": "Novel Influenza A Virus Infections",
    "球黴菌症": "Coccidioidomycosis",
}

# Bump whenever parsing output changes: scraper.py then re-parses every stored
# record from its saved `content`, even though the PDF hash is unchanged.
PARSER_VERSION = 3


def build_record(content, name=None):
    """
    Turn raw extracted PDF text into the full structured field set for a case
    definition: the parsed sections, the structured classification, english_name
    and revision_date.

    This is the SINGLE parse path shared by the daily scraper (scraper.main) and
    the offline reprocessor (data_parser.main), so english_name and the sections
    can never drift apart again. Pure: no network / file IO.
    """
    fields = parse_disease_content(content)  # normalises + cleans internally
    fields["english_name"] = (extract_english_name(normalize_text(content))
                              or ENGLISH_NAME_FALLBACK.get(name, ""))
    fields["revision_date"] = extract_revision_date(content)
    fields["parser_version"] = PARSER_VERSION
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
        parsed = build_record(text, disease_name)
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
