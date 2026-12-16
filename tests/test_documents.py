"""Tests for document sniffing, .docx extraction and atomic JSON writes."""
import io
import json
import os
import zipfile

import pytest

import cdc_common
from cdc_common import extract_docx_text, sniff_document_kind, write_json

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_docx(body_xml):
    """Build minimal .docx bytes around the given <w:body> inner XML."""
    doc = f'<?xml version="1.0"?><w:document xmlns:w="{W}"><w:body>{body_xml}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


def p(*runs):
    return "<w:p>" + "".join(f"<w:r>{r}</w:r>" for r in runs) + "</w:p>"


def t(text):
    return f"<w:t>{text}</w:t>"


DOCX = make_docx(
    p(t("流行性斑疹傷寒"))
    + p(t("（Epidemic "), t("Typhus Fever）"))          # split runs join without a gap
    + p(t("一、"), "<w:tab/>", t("臨床條件"))            # tab -> space
    + p(t("猝發性，頭痛"), "<w:br/>", t("畏寒"))          # explicit line break kept
    + "<w:tbl><w:tr><w:tc>" + p(t("採檢項目")) + "</w:tc><w:tc>" + p(t("全血")) + "</w:tc></w:tr></w:tbl>"
)


def test_sniff_document_kind():
    assert sniff_document_kind(b"%PDF-1.7\n...") == "pdf"
    assert sniff_document_kind(b"\n  %PDF-1.4") == "pdf"      # leading whitespace tolerated
    assert sniff_document_kind(DOCX) == "docx"
    assert sniff_document_kind(b"<!DOCTYPE html><html>") is None
    assert sniff_document_kind(b"") is None
    assert sniff_document_kind(None) is None


def test_sniff_rejects_zip_that_is_not_docx():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "x")
    assert sniff_document_kind(buf.getvalue()) is None
    assert sniff_document_kind(b"PK\x03\x04 truncated garbage") is None


def test_extract_docx_text():
    assert extract_docx_text(DOCX) == (
        "流行性斑疹傷寒\n（Epidemic Typhus Fever）\n一、 臨床條件\n猝發性，頭痛\n畏寒\n採檢項目\n全血"
    )


def test_docx_text_feeds_the_case_definition_parser():
    from data_parser import build_record
    rec = build_record(extract_docx_text(DOCX))
    assert rec["臨床條件"].startswith("猝發性，頭痛")
    assert rec["english_name"] == "Epidemic Typhus Fever"


def test_download_pdf_handles_docx_and_rejects_html(tmp_path, monkeypatch):
    class Res:
        def __init__(self, content):
            self.content = content

    monkeypatch.setattr(cdc_common, "fetch", lambda url, timeout=None: Res(DOCX))
    text, path, digest = cdc_common.download_pdf("https://x/doc", str(tmp_path), "流行性斑疹傷寒")
    assert path.endswith("流行性斑疹傷寒.docx") and os.path.exists(path)
    assert "臨床條件" in text and len(digest) == 64
    # unchanged hash -> extraction skipped
    assert cdc_common.download_pdf("https://x/doc", str(tmp_path), "n", digest)[0] is None

    monkeypatch.setattr(cdc_common, "fetch", lambda url, timeout=None: Res(b"<html>error</html>"))
    with pytest.raises(ValueError):
        cdc_common.download_pdf("https://x/doc", str(tmp_path), "n")


def test_get_actual_pdf_url_accepts_direct_download(monkeypatch):
    import pdf_fetcher

    class Res:
        content = DOCX

    monkeypatch.setattr(pdf_fetcher, "fetch", lambda url: Res())
    assert pdf_fetcher.get_actual_pdf_url("https://www.cdc.gov.tw/File/Get/abc") == \
        "https://www.cdc.gov.tw/File/Get/abc"


def test_write_json_is_atomic(tmp_path):
    target = tmp_path / "data.json"
    write_json(str(target), [{"name": "登革熱"}])
    assert json.loads(target.read_text(encoding="utf-8")) == [{"name": "登革熱"}]
    assert "登革熱" in target.read_text(encoding="utf-8")        # not \u-escaped

    # A failing dump must leave the previous file intact and no temp file behind.
    with pytest.raises(TypeError):
        write_json(str(target), [{"bad": object()}])
    assert json.loads(target.read_text(encoding="utf-8")) == [{"name": "登革熱"}]
    assert os.listdir(tmp_path) == ["data.json"]
