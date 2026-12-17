"""知识文档摄取。只读取正文，用可复现的标题、段落和长度规则确定块边界。"""

import re
from io import BytesIO, StringIO
from pathlib import PureWindowsPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from defusedxml.ElementTree import iterparse
from pypdf import PdfReader, apply_configuration

from app.core.errors import AppError

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_CHUNKS = 5_000
_CHUNK_SIZE = 1_500
_MIN_SECTION = 200
_HEADING = re.compile(
    r"(?m)^ {0,3}(?:#{1,6}[ \t]|第[0-9〇零一二三四五六七八九十百千]{1,8}[章节篇条]|"
    r"[一二三四五六七八九十百]{1,5}、)"
)


def validate_document_file(file_name: str, data: bytes) -> str:
    """即使已按哈希命中历史文档，也应先校验新上传的格式和大小。"""
    if len(data) > MAX_FILE_BYTES:
        raise AppError(413, "DOCUMENT_TOO_LARGE", "单个知识文档不能超过 50 MiB")
    if not data:
        raise AppError(422, "DOCUMENT_EMPTY", "文件为空，请上传含有正文的文档")
    ext = PureWindowsPath(file_name).suffix.lower()
    if ext not in {".txt", ".md", ".markdown", ".docx", ".pdf"}:
        raise AppError(
            422,
            "UNSUPPORTED_FILE_TYPE",
            "仅支持 TXT、MD、MARKDOWN、DOCX 和 PDF。旧版 DOC 和电子表格请先转换格式",
        )
    return ext


def _docx_text(data: bytes) -> str:
    # 只展开正文 XML。按文档顺序读取段落与表格单元格，忽略图片和外部关系。
    with ZipFile(BytesIO(data)) as doc:
        info = doc.getinfo("word/document.xml")
        if info.file_size > MAX_FILE_BYTES or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
            raise AppError(422, "DOCUMENT_UNREADABLE", "DOCX 正文解压异常或过大，请拆分后上传")
        out = StringIO()
        stack = []
        with doc.open(info) as xml:
            for event, node in iterparse(xml, events=("start", "end"), forbid_dtd=True):
                if event == "start":
                    if len(stack) >= 256:
                        raise ValueError
                    stack.append(node)
                    continue
                tag = node.tag.rpartition("}")[2]
                if tag == "t" and node.text:
                    out.write(node.text)
                elif tag in {"p", "br", "cr", "tab"}:
                    out.write("\t" if tag == "tab" else "\n")
                # 释放已处理子树，避免大表格在内存中形成整棵 DOM。
                stack.pop()
                if stack:
                    stack[-1].remove(node)
        return out.getvalue()


def _pdf_text(data: bytes) -> str:
    if not data.startswith(b"%PDF-"):
        raise ValueError
    # 同时限制压缩流展开量与解析工作量，配置仅在本次读取期间生效。
    with (
        apply_configuration(
            zlib_maximum_output_length=MAX_FILE_BYTES,
            stream_decoding_work_maximum_length=2 * MAX_FILE_BYTES,
            stream_parsing_work_maximum_count=1_000_000,
            page_tree_maximum_entries=5_000,
        ),
        PdfReader(BytesIO(data), xref_stream_maximum_entries=250_000) as pdf,
    ):
        if pdf.is_encrypted:
            raise AppError(422, "DOCUMENT_UNREADABLE", "请先解除 PDF 加密后再上传")
        pages = []
        length = 0
        for page in pdf.pages:
            text = page.extract_text().strip()
            if text:
                length += len(text)
                if length > MAX_FILE_BYTES:
                    raise AppError(422, "DOCUMENT_UNREADABLE", "PDF 展开后过大，请拆分后上传")
                pages.append(text)
        if not pages:
            raise AppError(
                422, "DOCUMENT_UNREADABLE", "PDF 没有可提取的文字，纯图片扫描件请先做 OCR"
            )
        return "\n\n".join(pages)


def _split_text(text: str) -> list[str]:
    chunks = []
    start = 0
    while start < len(text):
        # 短节尽量并入相邻段落。只扫描当前窗口，长单行直接按字数切开。
        limit = min(start + _CHUNK_SIZE, len(text) - _MIN_SECTION)
        heading = _HEADING.search(text, start + _MIN_SECTION, start + _CHUNK_SIZE)
        if heading and heading.start() <= limit:
            end = heading.start()
        elif len(text) - start <= _CHUNK_SIZE:
            end = len(text)
        else:
            end = limit
            lower = start + _CHUNK_SIZE // 2
            for separators in ("\n", "。！？；.!?", " \t"):
                boundary = max(text.rfind(c, lower, limit) for c in separators)
                if boundary != -1:
                    end = boundary + 1
                    break
        if chunk := text[start:end].strip():
            chunks.append(chunk)
            if len(chunks) > MAX_CHUNKS:
                raise AppError(
                    413, "DOCUMENT_TOO_MANY_CHUNKS", "单文档分块不能超过 5,000 个，请拆分后上传"
                )
        start = end
    return chunks


def parse_document(file_name: str, data: bytes) -> tuple[str, list[str]]:
    ext = validate_document_file(file_name, data)
    try:
        if ext == ".docx":
            text = _docx_text(data)
        elif ext == ".pdf":
            text = _pdf_text(data)
        else:
            if data.startswith((b"%PDF-", b"PK\x03\x04")):
                raise ValueError
            text = data.decode("utf-8-sig")
        if re.search(r"[\x00-\x08\x0e-\x1f\x7f]", text):
            raise ValueError
    except AppError:
        raise
    except Exception:  # noqa: BLE001 - 解析器异常可能包含原文或私有路径。
        raise AppError(
            422, "DOCUMENT_UNREADABLE", "无法解析文档，请检查文件格式，TXT 和 Markdown 请使用 UTF-8"
        ) from None
    text = text.strip().replace("\r\n", "\n").replace("\r", "\n")
    if not text:
        raise AppError(422, "DOCUMENT_EMPTY", "文档没有可提取的正文，请上传含有文字的文件")
    return text, _split_text(text)
