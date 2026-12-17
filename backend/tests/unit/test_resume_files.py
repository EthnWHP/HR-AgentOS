"""使用合成文件覆盖正常提取、格式错误、大小边界和导出缺失清单。"""

import asyncio
import shutil
import subprocess
from io import BytesIO
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi import UploadFile
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from starlette.datastructures import Headers

from app.core.errors import AppError
from app.services import resume_files
from app.services.resume_files import MAX_BYTES, MAX_CHARS, build_zip, read_material, read_resume


def upload(filename: str | None, data: bytes) -> UploadFile:
    return UploadFile(file=BytesIO(data), filename=filename)


@pytest.mark.parametrize(
    ("ext", "encoding"),
    [("TXT", "gb18030"), ("md", "utf-8-sig"), ("markdown", "utf-16"), ("txt", "utf-8")],
)
async def test_plain_text(ext, encoding):
    text = "李林\n数据工程师，熟悉 SQL 与 Python"
    data = text.encode(encoding)
    name = f"简历.{ext}"
    result = await read_resume(upload("../C:\\fakepath\\" + name, data))
    assert result == (name, data, text)
    assert await read_material(upload("../C:\\fakepath\\" + name, data)) == (name, text)


def docx(xml: str) -> bytes:
    data = BytesIO()
    with ZipFile(data, "w", ZIP_DEFLATED) as doc:
        doc.writestr("word/document.xml", xml)
    return data.getvalue()


async def test_docx_tables_runs_breaks_and_tabs():
    data = docx(
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>陈</w:t><w:t>晓</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>技能</w:t><w:tab/><w:t>SQL</w:t>"
        "<w:br/><w:t>Python</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>"
    )
    assert (await read_resume(upload("简历.docx", data)))[2] == "陈晓\n技能\tSQL\nPython"
    assert await read_material(upload("面试.docx", data)) == (
        "面试.docx",
        "陈晓\n技能\tSQL\nPython",
    )


@pytest.mark.skipif(not shutil.which("textutil"), reason="macOS textutil 可用时实测旧版 DOC")
async def test_legacy_word_with_local_converter():
    text = "李林\nSQL 开发工程师"
    data = await asyncio.to_thread(
        subprocess.check_output,
        [
            "textutil",
            "-stdin",
            "-stdout",
            "-convert",
            "doc",
            "-format",
            "txt",
            "-inputencoding",
            "UTF-8",
        ],
        input=text.encode(),
    )
    assert (await read_resume(upload("旧版.doc", data)))[2] == text
    assert await read_material(upload("旧版.doc", data)) == ("旧版.doc", text)


async def test_doc_no_local_converter(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _tool: None)
    with pytest.raises(AppError, match="另存为 DOCX"):
        await read_resume(upload("样例.doc", resume_files._DOC_MAGIC))


def pdf(text: str, *, encrypted=False) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
    content = DecodedStreamObject()
    content.set_data(f"BT /F1 12 Tf 32 760 Td ({text}) Tj ET".encode())
    page.replace_contents(content)
    if encrypted:
        writer.encrypt("synthetic-test")
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


async def test_pdf():
    text = "Test candidate: SQL & Python"
    data = pdf(text)
    assert await read_resume(upload("sample.pdf", data)) == ("sample.pdf", data, text)
    assert await read_material(upload("sample.pdf", data)) == ("sample.pdf", text)
    with pytest.raises(AppError, match="加密"):
        await read_resume(upload("sample.pdf", pdf(text, encrypted=True)))


@pytest.mark.parametrize("name", [None, "", "resume", "resume.txt.exe", "resume.zip"])
async def test_wrong_extension(name):
    with pytest.raises(AppError) as caught:
        await read_resume(upload(name, b"test"))
    assert (caught.value.status, caught.value.code) == (422, "UNSUPPORTED_FILE_TYPE")


@pytest.mark.parametrize(
    ("ext", "data"),
    [
        ("txt", b"\n \t"),
        ("txt", b"not\x00plain"),
        ("txt", b"%PDF-1.4"),
        ("doc", b"invalid"),
        ("docx", b"invalid"),
        ("docx", docx('<!DOCTYPE d [<!ENTITY e "invalid">]><t>&e;</t>')),
        ("docx", docx("<t>" + "a" * MAX_BYTES + "</t>")),
        ("pdf", b"invalid"),
        ("pdf", pdf("")),
    ],
    ids=["empty", "nul", "disguised", "doc", "docx", "xml", "zip-size", "pdf", "blank-page"],
)
async def test_unreadable(ext, data):
    with pytest.raises(AppError) as caught:
        await read_resume(upload("private-name." + ext, data))
    assert (caught.value.status, caught.value.code) == (422, "RESUME_UNREADABLE")
    assert "private-name" not in caught.value.message


async def test_file_size_and_text_boundaries():
    exact = b"SQL".ljust(MAX_BYTES)
    assert (await read_resume(upload("file.txt", exact)))[2] == "SQL"
    with pytest.raises(AppError) as caught:
        await read_resume(upload("file.txt", exact + b"!"))
    assert (caught.value.status, caught.value.code) == (413, "UPLOAD_TOO_LARGE")
    chars = ("字" * MAX_CHARS).encode()
    assert len((await read_resume(upload("file.txt", chars)))[2]) == MAX_CHARS
    with pytest.raises(AppError) as caught:
        await read_resume(upload("file.md", chars + b"!"))
    assert caught.value.code == "RESUME_TOO_LONG"


@pytest.mark.parametrize("mime", ["audio/mpeg", "VIDEO/MP4; codecs=avc1"])
async def test_material_rejects_media_disguised_as_text(mime):
    file = UploadFile(
        BytesIO(b"text"), filename="sample.txt", headers=Headers({"content-type": mime})
    )
    with pytest.raises(AppError, match="面试材料") as caught:
        await read_material(file)
    assert (caught.value.status, caught.value.code) == (422, "UNSUPPORTED_FILE_TYPE")


@pytest.mark.parametrize(
    ("ext", "data", "code"),
    [
        ("wav", b"text", "UNSUPPORTED_FILE_TYPE"),
        ("txt", b" \n", "MATERIAL_UNREADABLE"),
        ("docx", b"broken", "MATERIAL_UNREADABLE"),
        ("pdf", pdf("protected", encrypted=True), "MATERIAL_UNREADABLE"),
        ("txt", b"a" * (MAX_CHARS + 1), "MATERIAL_TOO_LONG"),
        ("pdf", pdf("a" * (MAX_CHARS + 1)), "MATERIAL_TOO_LONG"),
    ],
    ids=["wrong-extension", "empty", "broken-docx", "encrypted", "long-text", "long-pdf"],
)
async def test_material_errors(ext, data, code):
    with pytest.raises(AppError, match="面试材料") as caught:
        await read_material(upload("private-name." + ext, data))
    assert (caught.value.status, caught.value.code) == (422, code)
    assert "private-name" not in caught.value.message and "简历" not in caught.value.message


async def test_material_boundaries():
    text = "字" * MAX_CHARS
    data = text.encode().ljust(MAX_BYTES)
    assert await read_material(upload("../面试?.md", data)) == ("面试_.md", text)
    with pytest.raises(AppError, match="面试材料") as caught:
        await read_material(upload("面试.md", data + b"!"))
    assert (caught.value.status, caught.value.code) == (413, "UPLOAD_TOO_LARGE")


def test_export_avoids_collisions_and_lists_missing_records():
    missing = uuid4()
    result = build_zip(
        [
            (uuid4(), "../abc/简历.txt", b"first"),
            (uuid4(), "C:\\fakepath\\简历.txt", b"second"),
            (missing, "丢失\r\n.pdf", None),
        ]
    )
    with ZipFile(BytesIO(result)) as archive:
        assert archive.namelist() == ["01_简历.txt", "02_简历.txt", "缺失附件.txt"]
        assert archive.read("01_简历.txt") == b"first"
        assert archive.read("02_简历.txt") == b"second"
        report = archive.read("缺失附件.txt").decode()
        assert str(missing) in report and "丢失__.pdf" in report


def test_export_count_limits():
    item = (uuid4(), "测试.txt", b"file")
    with ZipFile(BytesIO(build_zip([item] * 50))) as archive:
        assert len(set(archive.namelist())) == 50
    for entries in [[], [item] * 51]:
        with pytest.raises(AppError, match="1 至 50"):
            build_zip(entries)
