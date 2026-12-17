"""腾讯会议 MCP。工具名称和目标地址由后端固定，写操作超时后由业务层核对结果。"""

import asyncio
import json
import platform
import re
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

from app.core.errors import AppError

_URL = "https://mcp.meeting.tencent.com/mcp/wemeet-open/v1"
_SHANGHAI = timezone(timedelta(hours=8))


def _unknown() -> AppError:
    return AppError(502, "MEETING_UNKNOWN", "腾讯会议结果未确认，请在腾讯会议核对后再操作")


def _reject(status: int = 400, info=None):
    # 上游原文可能含令牌、会议密码或逐字稿，错误只使用本地提示语。
    info = info if isinstance(info, dict) else {}
    code = str(info.get("new_error_code") or info.get("error_code") or info.get("code"))
    if status in (401, 403) or code == "190200":
        raise AppError(502, "MEETING_AUTH", "腾讯会议凭据失效或权限不足")
    if code == "500246":
        raise AppError(
            429,
            "MEETING_QUOTA_EXHAUSTED",
            "腾讯会议今日调用额度已用尽（500246），每日 0 点重置。请在额度恢复后再同步。",
        )
    if code == "500245":
        raise AppError(429, "MEETING_LIMIT", "腾讯会议调用过于频繁（500245），请稍后重试")
    if status == 429:
        raise AppError(429, "MEETING_LIMIT", "腾讯会议暂时限制了请求，请稍后重试或查看 AI 功能用量")
    if status == 408 or status >= 500 or code in ("-32603", "-32000"):
        raise _unknown()
    raise AppError(502, "MEETING_REJECTED", "腾讯会议拒绝了操作，请核对会议状态、参数和权限")


async def _response(response: httpx.Response) -> dict:
    if response.status_code != 200:
        if 400 <= response.status_code < 500:
            _reject(response.status_code)
        raise _unknown()
    if "text/event-stream" not in response.headers.get("content-type", "").lower():
        await response.aread()
        return response.json()

    # SSE 可以在返回本次调用结果后继续保活，不能等待整个连接关闭。
    parts = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            parts.append(line[5:].lstrip())
        elif not line and parts:
            data = "\n".join(parts)
            parts.clear()
            if data in ("ping", "[DONE]", ""):
                continue
            item = json.loads(data)
            if isinstance(item, dict) and "id" in item:
                return item
    raise _unknown()


def _unwrap(envelope: dict, name: str) -> dict:
    if not isinstance(envelope, dict) or type(envelope.get("id")) is not int or envelope["id"] != 1:
        raise _unknown()
    if envelope.get("error"):
        _reject(info=envelope["error"])
    result = envelope.get("result")
    if not isinstance(result, dict):
        raise _unknown()
    failed = result.get("isError")
    outer = result.get("structuredContent")
    if not isinstance(outer, dict):
        parts = result.get("content") or []
        text = next(
            (x.get("text") for x in parts if isinstance(x, dict) and x.get("type") == "text"), ""
        )
        if failed and (not isinstance(text, str) or not text.strip().startswith("{")):
            _reject()
        outer = json.loads(text)
    if not isinstance(outer, dict):
        raise _unknown()
    data = outer.get("data") if isinstance(outer.get("data"), dict) else outer
    status = int(data.get("status_code", 200))
    body = data.get("body", data)
    if isinstance(body, str):
        if (failed or status >= 400) and not body.strip().startswith("{"):
            _reject(status)
        body = json.loads(body) if body.strip() else {}
    if not isinstance(body, dict):
        raise _unknown()
    for value in (outer, data, body):
        info = value.get("error_info") or value.get("error")
        if (
            info
            or value.get("success") is False
            or value.get("code") not in (None, 0, "0", 200, "200")
        ):
            _reject(status, info or value)
    if failed or status >= 400:
        _reject(status, body)
    if status not in (200, 204) or (not body and "status_code" not in data):
        raise _unknown()
    if (
        name in ("update_meeting", "cancel_meeting")
        and "status_code" not in data
        and body.get("success") is not True
        and body.get("code") not in (0, "0", 200, "200")
        and not {"meeting_id", "meeting_info_list"}.intersection(body)
    ):
        raise _unknown()
    return body


def _value(value) -> str:
    if type(value) not in (int, str):
        return ""
    text = str(value).strip()
    if re.search(r"[\x00\ud800-\udfff]", text):
        raise _unknown()
    return text


def _time(value) -> datetime | None:
    text = _value(value)
    try:
        if text.isascii() and text.isdigit():
            return datetime.fromtimestamp(int(text) / (1000 if len(text) == 13 else 1), UTC)
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=_SHANGHAI)
    except (ValueError, OverflowError, OSError):
        return None


def _slot(start: datetime, end: datetime) -> dict:
    if not start.tzinfo or not end.tzinfo or start >= end:
        raise AppError(422, "INVALID_INPUT", "会议起止时间需带时区，结束时间应晚于开始时间")
    return {
        "start_time": start.astimezone(_SHANGHAI).isoformat(timespec="seconds"),
        "end_time": end.astimezone(_SHANGHAI).isoformat(timespec="seconds"),
        "time_zone": "Asia/Shanghai",
    }


def _status(value) -> str:
    status = _value(value).upper().removeprefix("MEETING_STATE_")
    if "取消" in status or status.startswith("CANCEL"):
        return "cancelled"
    if "结束" in status or status in ("END", "ENDED", "FINISHED", "COMPLETED"):
        return "completed"
    if "进行中" in status or status in ("START", "STARTED", "ONGOING", "RUNNING"):
        return "ongoing"
    if status in ("INIT", "SCHEDULED", "NOT_STARTED", "待开始", "未开始", "已预约", "预约中"):
        return "scheduled"
    return "unknown"


def _link(url) -> str:
    if not isinstance(url, str) or not url.isprintable() or "\\" in url:
        return ""
    try:
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.netloc.lower() == "meeting.tencent.com":
            return url
    except ValueError:
        pass
    return ""


def _meeting(body: dict, expected: str = "") -> dict:
    items = body.get("meeting_info_list", [body])
    if not isinstance(items, list):
        raise _unknown()
    for item in items:
        if not isinstance(item, dict):
            continue
        mid = _value(item.get("meeting_id"))
        if mid and mid != "0" and (not expected or mid == expected):
            return {
                "meeting_id": mid,
                "meeting_code": _value(item.get("meeting_code")),
                "join_url": _link(item.get("join_url")),
                "subject": _value(item.get("subject")),
                "status": _status(item.get("status")),
                "start_at": _time(item.get("start_time")),
                "end_at": _time(item.get("end_time")),
            }
    raise _unknown()


class TencentMeeting:
    def __init__(self, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self._token = token.strip()
        self._transport = transport

    async def _call(self, name: str, **args) -> dict:
        if "meeting_id" in args and _value(args["meeting_id"]) in ("", "0"):
            raise AppError(422, "INVALID_INPUT", "缺少已绑定的腾讯会议标识")
        if not self._token or not self._token.isascii() or not self._token.isprintable():
            raise AppError(503, "MEETING_AUTH", "请先配置有效的腾讯会议凭据")
        headers = {
            "Accept": "application/json, text/event-stream",
            "X-Tencent-Meeting-Token": self._token,
            "X-Skill-Version": "v1.1.0",
        }
        args["_client_info"] = {"agent": "HR Agent", "os": platform.system(), "model": "DeepSeek"}
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        }
        try:
            async with (
                asyncio.timeout(45),
                httpx.AsyncClient(timeout=40, trust_env=False, transport=self._transport) as client,
                client.stream("POST", _URL, headers=headers, json=request) as response,
            ):
                return _unwrap(await _response(response), name)
        except (httpx.HTTPError, TimeoutError, OSError, TypeError, ValueError, RecursionError):
            raise _unknown() from None

    async def create(self, subject: str, start: datetime, end: datetime, record: bool) -> dict:
        body = await self._call(
            "schedule_meeting",
            subject=subject,
            **_slot(start, end),
            auto_in_waiting_room=True,
            auto_record_type="cloud" if record else "none",
            auto_asr=record,
        )
        return _meeting(body)

    async def get(self, meeting_id: str) -> dict:
        body = await self._call("get_meeting", meeting_id=meeting_id, is_compact=True)
        return _meeting(body, meeting_id)

    async def update(self, meeting_id: str, start: datetime, end: datetime) -> None:
        body = await self._call("update_meeting", meeting_id=meeting_id, **_slot(start, end))
        if "meeting_info_list" in body or "meeting_id" in body:
            _meeting(body, meeting_id)

    async def cancel(self, meeting_id: str) -> None:
        body = await self._call("cancel_meeting", meeting_id=meeting_id, is_compact=True)
        if "meeting_info_list" in body or "meeting_id" in body:
            result = _meeting(body, meeting_id)
            if result["status"] in {"scheduled", "ongoing"}:
                raise _unknown()

    async def transcript(self, meeting_id: str) -> str:
        found = await self._call(
            "search_records", meeting_id=meeting_id, page_size=20, is_compact=True
        )
        texts = []
        aliases = {}
        for file_id in _files(found, meeting_id):
            body = await self._call(
                "record_content", record_file_id=file_id, action="transcript", lang="default"
            )
            if _value(body.get("record_file_id", file_id)) != file_id:
                raise _unknown()
            text = _transcript(body, meeting_id, aliases)
            if not text:
                raise _not_ready()
            texts.append(text)
        if not texts:
            raise _not_ready()
        return "\n".join(texts)

    async def find(self, subject: str) -> dict | None:
        """只供创建结果未知时按唯一主题核对，绝不按模糊匹配绑定。"""
        if not subject.strip():
            return None
        matches = {}
        for name in ("get_user_meetings", "get_user_ended_meetings"):
            body = await self._call(name, page_size=50, is_compact=True)
            if body.get("more"):
                return None
            entries = body.get("meeting_info_list") or []
            if not isinstance(entries, list):
                raise _unknown()
            for entry in entries:
                if isinstance(entry, dict) and entry.get("subject") == subject:
                    info = _meeting(entry)
                    matches[info["meeting_id"]] = info
        return next(iter(matches.values())) if len(matches) == 1 else None


def _not_ready() -> AppError:
    return AppError(
        409, "TRANSCRIPT_NOT_READY", "未找到完整的云录制转写，请确认已开启录制并稍后重试"
    )


def _files(found: dict, meeting_id: str) -> list[str]:
    # 部分精简响应只有文件标识。只采信本次按会议 ID 筛选的返回，排除显式冲突。
    records = found.get("records") or found.get("record_list") or []
    if not isinstance(records, list) or _value(found.get("meeting_id", meeting_id)) != meeting_id:
        raise _unknown()
    files = []
    for row in records:
        if not isinstance(row, dict) or _value(row.get("meeting_id", meeting_id)) != meeting_id:
            continue
        file = row.get("record_file") or row
        if not isinstance(file, dict) or _value(file.get("meeting_id", meeting_id)) != meeting_id:
            continue
        key = _value(file.get("record_file_id") or row.get("record_file_id"))
        if not key or key == "0":
            # 同一场录制可能分段生成，不能只用已就绪的片段进行评价。
            raise _not_ready()
        if key not in files:
            files.append(key)
    if found.get("more") or len(files) > 20:
        raise AppError(422, "TRANSCRIPT_INCOMPLETE", "腾讯录制未能完整读取，请手动上传完整逐字稿")
    return files


def _speaker(item: dict, aliases: dict) -> str:
    speaker = item.get("speaker")
    if isinstance(speaker, dict):
        name = speaker.get("user_name") or speaker.get("nickname") or speaker.get("name")
        index = speaker.get("user_id")
    else:
        name = speaker or item.get("speaker_name")
        index = item.get("speaker_id")
    if label := _value(name):
        return label
    # 缺姓名时仍保留发言人的区别，腾讯账号标识不写入逐字稿或传给模型。
    user_id = _value(index)
    return aliases.setdefault(user_id, f"说话人{len(aliases) + 1}") if user_id else ""


def _words(item: dict) -> str:
    for key in ("text", "sentence", "content", "transcript"):
        if value := _value(item.get(key)):
            return value
    words = item.get("words")
    if not isinstance(words, list):
        return ""
    # 中文词级结果直接拼接，两个英文单词间补空格。
    parts = []
    for word in words:
        piece = _value(word.get("text")) if isinstance(word, dict) else ""
        if not piece:
            continue
        if parts:
            boundary = parts[-1][-1] + piece[0]
            if boundary.isascii() and boundary.isalnum():
                parts.append(" ")
        parts.append(piece)
    return "".join(parts)


def _lines(item: dict, aliases: dict, speaker: str = ""):
    name = _speaker(item, aliases) or speaker
    sentences = item.get("sentences")
    if isinstance(sentences, list) and sentences:
        for sentence in sentences:
            if isinstance(sentence, dict):
                yield from _lines(sentence, aliases, name)
    elif text := _words(item):
        yield f"[{name}] {text}" if name else text


def _transcript(body: dict, meeting_id: str, aliases: dict) -> str:
    for _ in range(5):
        if _value(body.get("meeting_id", meeting_id)) != meeting_id:
            raise _unknown()
        if body.get("more"):
            raise AppError(422, "TRANSCRIPT_INCOMPLETE", "云端未返回完整逐字稿，请手动上传全文")
        for key in ("paragraphs", "sentences", "sentence_list", "subtitles", "items"):
            rows = body.get(key)
            if isinstance(rows, list):
                return "\n".join(
                    line for row in rows if isinstance(row, dict) for line in _lines(row, aliases)
                )
        nested = next(
            (
                body[k]
                for k in ("minutes", "record", "data", "result", "body", "transcript")
                if isinstance(body.get(k), dict)
            ),
            None,
        )
        if nested is None:
            return _words(body)
        body = nested
    return ""
