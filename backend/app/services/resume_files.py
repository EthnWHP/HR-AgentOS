"""简历与面试材料共用文档提取逻辑。只有简历返回原件供保存和打包。"""

import re
import shutil
import subprocess
from io import BytesIO
from pathlib import PureWindowsPath
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from defusedxml.ElementTree import iterparse
from fastapi import UploadFile
from pypdf import PdfReader, apply_configuration
from starlette.concurrency import run_in_threadpool

from app.core.errors import AppError

MAX_BYTES = 10 * 1024 * 1024
MAX_CHARS = 50_000
_EXTENSIONS = {".pdf", ".doc", ".docx", ".txt", ".md", ".markdown"}
_DOC_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class _DocumentError(ValueError):
    """只传递可直接展示的转换提示，解析库异常一律隐藏。"""


class _TextTooLong(ValueError):
    pass


def _safe_name(filename: str) -> str:
    # 同时识别 Windows 和 POSIX 路径，过滤控制字符、双向覆盖符、非法文件名字符。
    name = PureWindowsPath(filename).name
    name = re.sub(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069<>:"|?*]', "_", name)
    stem, _, ext = name.strip(" .").rpartition(".")
    if not ext:
        return "resume"
    stem = stem.strip(" .").encode()[:180].decode(errors="ignore") or "resume"
    return f"{stem}.{ext[:12]}"


def _pdf_text(data: bytes) -> str:
    if not data.startswith(b"%PDF-"):
        raise ValueError
    # 解析限额只对当前请求生效，避免小型压缩流消耗过量内存。
    with (
        apply_configuration(
            zlib_maximum_output_length=MAX_BYTES,
            stream_decoding_work_maximum_length=2 * MAX_BYTES,
            stream_parsing_work_maximum_count=250_000,
            page_tree_maximum_entries=500,
        ),
        PdfReader(BytesIO(data), xref_stream_maximum_entries=100_000) as pdf,
    ):
        if pdf.is_encrypted:
            raise _DocumentError("请先解除 PDF 加密后再上传")
        pages = []
        length = 0
        for page in pdf.pages:
            text = "\n".join(line.rstrip() for line in page.extract_text().splitlines()).strip()
            pages.append(text)
            length += len(text)
            if length > MAX_CHARS:
                raise _TextTooLong
        return "\n".join(pages)


def _docx_text(data: bytes) -> str:
    # 只解压正文 XML，不访问图片、附件或外部关系。段落顺序涵盖表格单元格。
    with ZipFile(BytesIO(data)) as doc:
        info = doc.getinfo("word/document.xml")
        if info.file_size > MAX_BYTES or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
            raise ValueError
        parts = []
        with doc.open(info) as xml:
            for _, element in iterparse(xml, forbid_dtd=True):
                tag = element.tag.rpartition("}")[2]
                if tag == "t" and element.text:
                    parts.append(element.text)
                elif tag in {"p", "br", "cr", "tab"}:
                    parts.append("\t" if tag == "tab" else "\n")
                element.clear()
        return "".join(parts)


def _doc_text(data: bytes) -> str:
    if not data.startswith(_DOC_MAGIC):
        raise ValueError
    # 使用标准输入，既不落盘也不把上传文件名拼进命令。
    if tool := shutil.which("textutil"):
        cmd = [
            tool,
            "-convert",
            "txt",
            "-format",
            "doc",
            "-stdin",
            "-stdout",
            "-noload",
            "-nostore",
        ]
    elif tool := shutil.which("antiword"):
        cmd = [tool, "-m", "UTF-8.txt", "-"]
    else:
        raise _DocumentError("本机缺少 DOC 转换工具，请另存为 DOCX 再上传")
    output = subprocess.run(
        cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, check=True
    )
    return output.stdout.decode("utf-8-sig")


def _plain_text(data: bytes) -> str:
    if data.startswith((b"%PDF-", b"PK\x03\x04", _DOC_MAGIC)):
        raise ValueError
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gb18030")


async def _read_document(file: UploadFile, *, material: bool) -> tuple[str, bytes, str]:
    label, code = ("面试材料", "MATERIAL") if material else ("简历", "RESUME")
    filename = file.filename or ""
    ext = PureWindowsPath(filename).suffix.lower()
    mime = (file.content_type or "").strip().lower()
    if ext not in _EXTENSIONS or (material and mime.startswith(("audio/", "video/"))):
        formats = "仅支持 PDF、DOC、DOCX、TXT、MD、MARKDOWN"
        raise AppError(422, "UNSUPPORTED_FILE_TYPE", label + formats if material else formats)
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise AppError(413, "UPLOAD_TOO_LARGE", f"{label}文件不能超过 10 MiB")
    extract = {".pdf": _pdf_text, ".docx": _docx_text, ".doc": _doc_text}.get(ext, _plain_text)
    try:
        text = (await run_in_threadpool(extract, data)).strip()
        if not text or re.search(r"[\x00-\x08\x0e-\x1f]", text):
            raise ValueError
        if len(text) > MAX_CHARS:
            raise _TextTooLong
    except _TextTooLong:
        raise AppError(
            422, f"{code}_TOO_LONG", f"{label}正文超过 {MAX_CHARS:,} 个字符，请精简后重试"
        ) from None
    except _DocumentError as error:
        message = f"{label}无法读取，{error}" if material else str(error)
        raise AppError(422, f"{code}_UNREADABLE", message) from None
    except Exception:  # noqa: BLE001
        # 解析器的错误可能包含原文、临时路径或字节片段。
        raise AppError(
            422, f"{code}_UNREADABLE", f"未能提取{label}正文，请上传带可复制文字的文件"
        ) from None
    return _safe_name(filename), data, text


async def read_resume(file: UploadFile) -> tuple[str, bytes, str]:
    """读取一份简历，为后续下载保留原件。"""
    return await _read_document(file, material=False)


async def read_material(file: UploadFile) -> tuple[str, str]:
    """面试分析只接收清理过的文件名和提取的正文。"""
    filename, _, text = await _read_document(file, material=True)
    return filename, text


def build_zip(entries: list[tuple[UUID, str, bytes | None]]) -> bytes:
    """顺序号区分重名原件，缺件时在压缩包内列出可定位的评价标识。"""
    if not 1 <= len(entries) <= 50:
        raise AppError(422, "INVALID_EXPORT_SIZE", "每次可导出 1 至 50 份简历")
    buffer = BytesIO()
    missing = []
    with ZipFile(buffer, "w", ZIP_DEFLATED, compresslevel=1) as archive:
        for index, (record_id, filename, data) in enumerate(entries, 1):
            name = _safe_name(filename)
            if not data:
                missing.append(f"{record_id}\t{name}")
                continue
            archive.writestr(f"{index:02}_{name}", data)
        if missing:
            archive.writestr(
                "缺失附件.txt", "以下评价缺少简历原件，未能导出\n" + "\n".join(missing)
            )
    return buffer.getvalue()
