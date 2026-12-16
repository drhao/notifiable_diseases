"""
cdc_common.py - Shared helpers for the Taiwan CDC scrapers.

Centralises the bits that were previously duplicated across pdf_fetcher.py and
manual_scraper.py: a configured requests Session (consistent User-Agent +
automatic retry/backoff) and the download -> sha256 -> pdfplumber-extract
pipeline used to cache PDFs and detect updates.
"""
import io
import os
import re
import csv
import json
import logging
import hashlib
import zipfile
import tempfile
import xml.etree.ElementTree as ET

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_URL = "https://www.cdc.gov.tw"

# A real-ish User-Agent: the CDC site serves empty pages to some default
# clients, so every request must send one consistently.
USER_AGENT = (
    "Mozilla/5.0 (compatible; NotifiableDiseasesBot/1.0; "
    "+https://github.com/drhao/notifiable_diseases)"
)

DEFAULT_TIMEOUT = 20

_session = None


def setup_logging(level=None):
    """
    Configure root logging for the CLI entry points. Level comes from the
    argument, else the LOG_LEVEL env var, else INFO. Safe to call more than
    once (basicConfig is a no-op after the first handler is attached).
    """
    level = (level or os.environ.get("LOG_LEVEL", "INFO")).upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def get_session():
    """Return a process-wide Session with retry/backoff and a default UA."""
    global _session
    if _session is None:
        s = requests.Session()
        s.headers.update({"User-Agent": USER_AGENT})
        retry = Retry(
            total=4,
            backoff_factor=1,  # waits 0s, 2s, 4s, 8s between attempts
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset(["GET", "HEAD"]),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        _session = s
    return _session


def fetch(url, timeout=DEFAULT_TIMEOUT):
    """GET a URL through the shared session. Raises on HTTP error."""
    res = get_session().get(url, timeout=timeout)
    res.raise_for_status()
    return res


def write_csv(path, records, columns=None):
    """
    Write a list of dict records to a UTF-8-SIG (Excel-friendly) CSV.

    If columns is given, only those that actually appear in the data are
    written, in that order; otherwise the union of keys (first-seen order) is
    used. Replaces the previous pandas dependency for these small exports.
    """
    records = records or []
    if columns is not None:
        present = set().union(*(r.keys() for r in records)) if records else set()
        fieldnames = [c for c in columns if c in present]
    else:
        fieldnames = []
        seen = set()
        for r in records:
            for k in r:
                if k not in seen:
                    seen.add(k)
                    fieldnames.append(k)

    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for r in records:
            writer.writerow(r)


def write_json(path, obj, **dump_kwargs):
    """
    Write JSON atomically: dump to a temp file in the same directory, then
    os.replace() it over the target. A crash mid-write can no longer leave a
    truncated diseases.json behind.
    """
    dump_kwargs.setdefault("ensure_ascii", False)
    dump_kwargs.setdefault("indent", 2)
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, **dump_kwargs)
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def safe_filename(name):
    """Turn a disease name into a filesystem-safe filename stem."""
    return re.sub(r'[<>:"/\\|?*]', '_', name)


def extract_pdf_text(pdf_path):
    """Extract all text from a local PDF via pdfplumber."""
    import pdfplumber  # local import: keeps the heavy PDF stack out of import time

    text = ""
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"
    return text.strip()


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def sniff_document_kind(data):
    """
    Identify a downloaded document from its magic bytes: 'pdf', 'docx' or None.
    CDC serves a few definitions as Word files, and both kinds come back as
    application/octet-stream, so the content is the only reliable signal.
    """
    head = (data or b"")[:1024].lstrip()
    if head.startswith(b"%PDF"):
        return "pdf"
    if (data or b"")[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" in z.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            return None
    return None


def extract_docx_text(data):
    """
    Extract plain text from .docx bytes: one line per paragraph (table cells
    are paragraphs too), tabs as spaces, explicit line breaks kept. Pure, and
    stdlib-only so Word support needs no extra dependency.
    """
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    lines = []
    for paragraph in root.iter(_W + "p"):
        parts = []
        for el in paragraph.iter():
            if el.tag == _W + "t":
                parts.append(el.text or "")
            elif el.tag == _W + "tab":
                parts.append(" ")
            elif el.tag in (_W + "br", _W + "cr"):
                parts.append("\n")
        lines.append("".join(parts))
    return "\n".join(lines).strip()


def download_pdf(url, dest_dir, name, expected_hash=None, timeout=DEFAULT_TIMEOUT):
    """
    Download a document (PDF, or occasionally .docx), save it under
    dest_dir/<safe_name>.<ext> and return (text_content, local_path, sha256_hash).
    Raises ValueError if the response is neither (e.g. an HTML error page).

    If expected_hash is given and matches the freshly downloaded bytes, the
    text extraction is skipped and (None, local_path, hash) is returned so the
    caller can treat it as "unchanged".
    """
    os.makedirs(dest_dir, exist_ok=True)

    res = fetch(url, timeout=timeout)
    pdf_bytes = res.content
    current_hash = hashlib.sha256(pdf_bytes).hexdigest()

    kind = sniff_document_kind(pdf_bytes)
    if kind is None:
        raise ValueError(f"{url} is neither a PDF nor a .docx")

    pdf_path = os.path.join(dest_dir, f"{safe_filename(name)}.{kind}")
    with open(pdf_path, "wb") as f:
        f.write(pdf_bytes)

    if expected_hash and current_hash == expected_hash:
        return None, pdf_path, current_hash

    if kind == "docx":
        return extract_docx_text(pdf_bytes), pdf_path, current_hash
    return extract_pdf_text(pdf_path), pdf_path, current_hash
