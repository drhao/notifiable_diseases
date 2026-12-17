"""
Structured extraction of the 檢體採檢送驗事項 (specimen sampling) tables.

The plain text of a table is unreadable (cells from different columns end up on
one line), so this reads the table geometry from the document itself and returns

    [{"columns": ["採檢項目", "檢體種類", ...], "rows": [["麻疹", "血清", ...], ...]}]

Every row is complete: a merged cell is repeated in each row it covers, and a
table that runs over a page break comes back as one table. Column names are the
document's own wording (the CDC uses several templates).
"""
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

from data_parser import _CJK, _ITEM_START, join_wrapped_lines

# Bump when the extraction below changes: stored records are then re-extracted
# from their (otherwise unchanged) documents on the next run.
TABLES_VERSION = 1

_EDGE_TOLERANCE = 1.0   # points
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class _Cell:
    """A cell; one object is shared by every row/column it spans."""

    def __init__(self, text=""):
        # NFC turns look-alike compatibility ideographs (U+F9D0) into the real 類
        self.text = unicodedata.normalize("NFC", text)


def _squash(text):
    return re.sub(r'\s', '', text)


def is_sampling_header(texts):
    """True for the header row of a sampling table (not, say, a report form)."""
    names = {_squash(t) for t in texts}
    return (bool(names & {'採檢項目', '採驗項目', '檢體種類', '採檢種類'})
            and sum(n.startswith(('採檢', '採驗', '檢體', '檢驗', '送驗', '運送')) for n in names) >= 3)


# Line breaks that separate two values although no punctuation says so:
# "病原體檢測 / 抗體檢測", "病毒株（30日） / 陽性血清（30日）", "恢復期 / 發病14-40日"
_VALUE_BREAK = re.compile(r'(?<=檢測)\n(?=病原體|抗體|抗原)|(?<=日[）)])\n(?![\s；，、。])|(?<=[急恢]性期)\n(?=立即|發病)'
                          r'|(?<=恢復期)\n(?=發病)')


def clean_cell(text):
    """Unwrap one cell's text; list items and separate values keep their own lines."""
    text = re.sub(r'檢\s*\n\s*測', '檢測', text)
    text = '\n'.join(join_wrapped_lines(part) for part in _VALUE_BREAK.split(text))
    # Narrow justified columns: spaces between CJK characters are never content
    text = re.sub(rf'(?<=[{_CJK}])[^\S\n]+(?=[{_CJK}])|[^\S\n]+(?=[；，。、])', '', text)
    # A superscript degree sign is extracted as the letter o: "2-8 oC"
    return re.sub(r'(?<=\d)\s*[oº]\s*C(?![a-z])', '°C', text)


def _column_name(text):
    """One spelling for "應保存種類 / 應保存時間", which half the documents bracket."""
    name = _squash(text).replace('（', '(').replace('）', ')')
    return '應保存種類(應保存時間)' if re.fullmatch(r'應?保存種類\(?應?保存時間\)?', name) else name


def stitch(grids):
    """
    Turn raw grids (one per table per page, rows of _Cell) into finished tables.
    A grid without its own header continues the previous one.
    """
    tables = []
    for grid in grids:
        if not grid:
            continue
        header = [_column_name(c.text) for c in grid[0]]
        if is_sampling_header(header):
            body = grid[1:]
            if not tables or tables[-1]["columns"] != header:
                tables.append({"columns": header, "rows": []})
        elif tables and len(header) == len(tables[-1]["columns"]):
            body = grid
        else:
            continue
        rows = tables[-1]["rows"]
        rows += _continue_rows(rows[-1], body) if rows and body else body
    return [{"columns": t["columns"], "rows": [[clean_cell(c.text) for c in r] for r in t["rows"]]}
            for t in tables if t["rows"]]


def _continue_rows(previous, body):
    """
    Rows after a page break. Cells cut by the break continue the cell above:
    an empty one is a merged cell running on, and a lone filled cell (or a 注意事項
    that goes on mid-sentence) is the rest of the text above.
    """
    first = body[0]
    filled = [c for c in first if c.text]
    last = len(first) - 1
    replaced = {}
    for i, (before, cell) in enumerate(zip(previous, first)):
        mid_sentence = (i == last and before.text and not before.text.endswith(('。', '；'))
                        and not _ITEM_START.match(cell.text))
        if cell.text and (len(filled) == 1 or mid_sentence):
            before.text += '\n' + cell.text
        elif cell.text:
            continue
        replaced[id(cell)] = before
    rows = body[1:] if len(filled) <= 1 else body
    return [[replaced.get(id(c), c) for c in row] for row in rows]


# --- PDF --------------------------------------------------------------------

def _without_underlines(page):
    """
    Drop underlines, which pdfplumber would take for table rules: a real rule
    meets a vertical rule at both ends, an underline does not.
    """
    verticals = {round(e["x0"], 1) for e in page.edges if e["orientation"] == "v" and e["height"] > 5}

    def meets_vertical(x):
        return any(abs(x - v) <= _EDGE_TOLERANCE for v in verticals)

    def keep(obj):
        if obj["object_type"] not in ("rect", "line") or obj["width"] <= 3 or obj["height"] > 2:
            return True
        return meets_vertical(obj["x0"]) and meets_vertical(obj["x1"])

    return page.filter(keep)


def _cluster(values, gap=3):
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > gap:
            out.append(v)
    return out


def _pdf_grid(page, table):
    xs = _cluster(c[0] for c in table.cells)
    ys = _cluster(c[1] for c in table.cells)
    grid = [[None] * len(xs) for _ in ys]
    for x0, top, x1, bottom in table.cells:
        def inside(obj):
            # By centre point, so text touching a border is never read twice
            return (obj["object_type"] == "char" and x0 <= (obj["x0"] + obj["x1"]) / 2 < x1
                    and top <= (obj["top"] + obj["bottom"]) / 2 < bottom)
        cell = _Cell((page.filter(inside).extract_text() or "").strip())
        for i, y in enumerate(ys):
            for j, x in enumerate(xs):
                if x0 - 2 <= x < x1 - 3 and top - 2 <= y < bottom - 3:
                    grid[i][j] = cell
    return [[c or _Cell() for c in row] for row in grid]


def extract_from_pdf(pdf_path):
    import pdfplumber  # local import: keeps the heavy PDF stack out of import time
    grids = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            page = _without_underlines(page)
            grids += [_pdf_grid(page, t) for t in page.find_tables()]
    return stitch(grids)


# --- DOCX -------------------------------------------------------------------

def extract_from_docx(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    grids = []
    for tbl in root.iter(_W + "tbl"):
        grid = []
        for tr in tbl.findall(_W + "tr"):
            row = []
            for tc in tr.findall(_W + "tc"):
                span = tc.find(f"{_W}tcPr/{_W}gridSpan")
                merge = tc.find(f"{_W}tcPr/{_W}vMerge")
                text = "\n".join("".join(t.text or "" for t in p.iter(_W + "t")) for p in tc.iter(_W + "p"))
                cell = _Cell(text.strip())
                if merge is not None and merge.get(_W + "val") != "restart" and grid and len(row) < len(grid[-1]):
                    cell = grid[-1][len(row)]
                row += [cell] * int(span.get(_W + "val") if span is not None else 1)
            grid.append(row)
        grids.append(grid)
    return stitch(grids)


def extract_sampling_tables(path):
    """Sampling tables of a downloaded definition document ([] if it has none)."""
    return extract_from_docx(path) if path.lower().endswith(".docx") else extract_from_pdf(path)
