"""只用内存合成的知识库文件，覆盖格式、顺序和上传边界。"""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.core.errors import AppError
from app.services import knowledge_text
from app.services.knowledge_text import MAX_CHUNKS, MAX_FILE_BYTES, parse_document


def docx(xml: str) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as doc:
        doc.writestr("word/document.xml", xml)
    return buffer.getvalue()


def pdf(*texts: str, encrypted=False) -> bytes:
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(612, 792)
        stream = DecodedStreamObject()
        if text:
            font = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
            stream.set_data(f"BT /F1 12 Tf 32 760 Td ({text}) Tj ET".encode())
        else:
            stream.set_data(b"BI /W 1 /H 1 /CS /RGB /BPC 8 ID \x00\x00\x00 EI")
        page.replace_contents(stream)
    if encrypted:
        writer.encrypt("synthetic-password")
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("ext", ["TXT", "Md", "markdown"])
def test_utf8_with_bom_and_mixed_newlines(ext):
    data = "  制度\r\n入职\r离职  ".encode("utf-8-sig")
    text = "制度\n入职\n离职"
    assert parse_document("制度." + ext, data) == (text, [text])


def test_docx_body_runs_tables_and_breaks():
    data = docx(
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>入职</w:t><w:t>流程</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>签字</w:t><w:tab/><w:t>领卡</w:t>"
        "<w:br/><w:t>培训</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>"
    )
    text = "入职流程\n签字\t领卡\n培训"
    assert parse_document("入职.docx", data) == (text, [text])


def test_docx_rejects_inflation(monkeypatch):
    monkeypatch.setattr(knowledge_text, "MAX_FILE_BYTES", 65536)
    data = docx("<t>" + "a" * 65536 + "</t>")
    with pytest.raises(AppError, match="解压"):
        parse_document("test.docx", data)


def test_pdf_text_only_in_page_order():
    text = "Page one\n\nPage three"
    assert parse_document("a.pdf", pdf("Page one", "", "Page three")) == (text, [text])


@pytest.mark.parametrize(
    ("ext", "data", "message"),
    [
        ("txt", b"", "文件为空"),
        ("md", b"  \t\n", "正文"),
        ("doc", b"private", "旧版 DOC"),
        ("xlsx", b"private", "电子表格"),
        ("txt", b"private\x00", "UTF-8"),
        ("txt", b"private\xff", "UTF-8"),
        ("txt", b"%PDF-private", "格式"),
        ("txt", docx("<t>private</t>"), "格式"),
        ("docx", b"private", "格式"),
        ("docx", docx("<document/>"), "正文"),
        ("docx", docx('<!DOCTYPE d [<!ENTITY e "private">]><t>&e;</t>'), "格式"),
        ("docx", docx("<t>" * 257 + "private" + "</t>" * 257), "格式"),
        ("pdf", b"private", "格式"),
        ("pdf", pdf(""), "扫描件"),
        ("pdf", pdf("private", encrypted=True), "加密"),
    ],
    ids=[
        "empty",
        "blank",
        "legacy",
        "spreadsheet",
        "nul",
        "unicode",
        "fake-pdf",
        "fake-docx",
        "bad-docx",
        "empty-docx",
        "doctype",
        "xml-depth",
        "bad-pdf",
        "scan",
        "encrypted",
    ],
)
def test_invalid_content_never_echoes_file_or_bytes(ext, data, message):
    with pytest.raises(AppError, match=message) as caught:
        parse_document("private." + ext, data)
    assert caught.value.status == 422
    assert "private" not in caught.value.message


def test_stable_headings_merged_short_sections():
    sections = [
        "# 员工手册\n## 入职\n" + "甲" * 250,
        "第二章 请假\n" + "乙" * 200,
        "三、离职\n" + "丙" * 250 + "\n## 附录\n完成",
    ]
    text = "\n".join(sections)
    for _ in range(2):
        assert parse_document("制度.md", text.encode()) == (text, sections)


def test_long_line_after_short_paragraph_and_sentence_boundaries():
    text = "入职流程\n" + "甲" * 899 + "。" + "乙" * 4000
    _, chunks = parse_document("流程.txt", text.encode())
    assert chunks[0].endswith("。")
    assert "".join(chunks) == text
    assert all(200 <= len(chunk) <= 1500 for chunk in chunks)


def test_paragraph_before_sentence_and_empty_windows():
    text = "甲" * 800 + "\n" + "乙" * 400 + "。" + "丙" * 500 + " " * 3400 + "丁"
    _, chunks = parse_document("材料.txt", text.encode())
    assert chunks == ["甲" * 800, "乙" * 400 + "。" + "丙" * 500, "丁"]


@pytest.mark.parametrize("mib", [49, 50])
def test_large_upload_with_small_body(mib):
    assert MAX_FILE_BYTES == 50 * 1024 * 1024
    data = b"HR".ljust(mib * 1024 * 1024)
    assert parse_document("sample.txt", data) == ("HR", ["HR"])


def test_oversized_upload():
    with pytest.raises(AppError) as caught:
        parse_document("sample.txt", b"x" * (51 * 1024 * 1024))
    assert (caught.value.status, caught.value.code) == (413, "DOCUMENT_TOO_LARGE")


def test_exact_chunk_limit_and_one_extra_character():
    assert MAX_CHUNKS == 5_000
    data = b"x" * (1_500 * MAX_CHUNKS)
    _, chunks = parse_document("sample.txt", data)
    assert len(chunks) == 5_000
    assert all(len(chunk) == 1_500 for chunk in chunks)
    with pytest.raises(AppError) as caught:
        parse_document("sample.txt", data + b"x")
    assert (caught.value.status, caught.value.code) == (413, "DOCUMENT_TOO_MANY_CHUNKS")
