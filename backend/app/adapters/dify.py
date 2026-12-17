"""仅处理本专页用到的 Dify chat-messages 协议，不推断业务字段。"""

import json
import re
from collections.abc import AsyncGenerator, AsyncIterator
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.core.errors import AppError


def _failure(message: str = "生成服务响应异常，请重试") -> AppError:
    return AppError(502, "GENERATION_FAILED", message)


def _answer(data: dict) -> str:
    if not isinstance(data, dict) or data.get("event") == "error":
        raise _failure()
    inner = data.get("data")
    answer = data.get("answer", inner.get("answer") if isinstance(inner, dict) else None)
    if not isinstance(answer, str):
        raise _failure()
    return answer


async def _deltas(response: httpx.Response) -> AsyncIterator[str]:
    # Dify 每个 data 行是一份 JSON。aiter_lines 处理跨网络包的 UTF-8 与 CRLF。
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if raw == "[DONE]":
            return
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise _failure()
        event = data.get("event")
        if event == "message_end":
            return
        inner = data.get("data")
        if event == "error" or (
            event == "workflow_finished"
            and isinstance(inner, dict)
            and inner.get("status") in ("failed", "stopped")
        ):
            raise _failure("生成服务执行失败，请重试")
        if event in {"message", "agent_message", None}:
            yield _answer(data)
    # HTTP 正常 EOF 也可能是上游提前断开，不能把之前的半段文字判作成功。
    raise AppError(502, "STREAM_INTERRUPTED", "生成连接中断，未收到完整正文")


async def _visible_text(chunks: AsyncIterator[str]) -> AsyncIterator[str]:
    """JD 与标准仅展示正文。起始思考标签可能跨多个事件，不能先发再删。"""
    opening, closing = "<think>", "</think>"
    pending = ""
    hidden = False
    async for chunk in chunks:
        pending += chunk
        while True:
            if hidden:
                end = pending.lower().find(closing)
                if end < 0:
                    # 丢弃思考内容，仅保留可能是结束标签开头的几个字符。
                    pending = pending[-(len(closing) - 1) :]
                    break
                pending = pending[end + len(closing) :]
                hidden = False
            pending = pending.lstrip()
            if not pending.lower().startswith(opening):
                break
            pending = pending[len(opening) :]
            hidden = True
        if hidden or opening.startswith(pending.lower()):
            continue
        # 首段正文已确定，后续分片原样传输，保留正文中的标签示例。
        yield pending
        async for part in chunks:
            yield part
        return
    if hidden or pending:
        raise _failure("生成服务返回了未闭合的思考标签，请重新生成")


class DifyClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.transport = transport

    async def generate(
        self, branch: int, query: str, *, stream: bool = True, inputs: dict[str, str] | None = None
    ) -> AsyncGenerator[str, None]:
        # 类型 5、6 用于生成试卷和阅卷，类型 7 用于面试分析。
        if type(branch) is not int or branch not in (1, 2, 3, 4, 5, 6, 7):
            raise AppError(422, "TYPE_INVALID", "不支持该生成任务")
        expected = {3: {"jianli", "jobName"}, 4: {"jianli", "jd"}}.get(branch, set())
        if branch == 5 and inputs:
            expected = {"fileContent"}
        if set(inputs or {}) != expected:
            raise AppError(422, "INPUT_INVALID", "生成任务缺少必要资料或包含未声明的字段")
        if not settings.dify_base_url or not settings.dify_api_key:
            raise _failure("请配置 DIFY_BASE_URL 和 DIFY_API_KEY")
        payload = {
            "inputs": {"type": branch, **(inputs or {})},
            "query": query,
            "response_mode": "streaming" if stream else "blocking",
            "user": settings.dify_user,
            "conversation_id": "",
        }
        url = settings.dify_base_url.rstrip("/") + "/chat-messages"
        headers = {"Authorization": f"Bearer {settings.dify_api_key}"}
        timeout = settings.dify_timeout_stream if stream else settings.dify_timeout_block
        try:
            # 本地 Dify 不通过系统代理转发岗位正文和服务凭据。
            local = urlsplit(url).hostname in {"localhost", "127.0.0.1", "::1"}
            async with (
                httpx.AsyncClient(
                    timeout=timeout, transport=self.transport, trust_env=not local
                ) as client,
                client.stream("POST", url, headers=headers, json=payload) as response,
            ):
                response.raise_for_status()
                if stream:
                    async for delta in _visible_text(_deltas(response)):
                        yield delta
                else:
                    answer = _answer(json.loads(await response.aread()))
                    if branch in (5, 6):
                        # 本机 DeepSeek 插件把独立的推理段放在 answer 前面。
                        # 业务校验只看完整正文，保留代码围栏、解释文字等格式错误。
                        answer = re.sub(
                            r"^\s*<think>.*?</think>",
                            "",
                            answer,
                            count=1,
                            flags=re.IGNORECASE | re.DOTALL,
                        )
                    yield answer
        except httpx.TimeoutException:
            raise _failure("生成服务超时，请重试") from None
        except (httpx.ReadError, httpx.RemoteProtocolError):
            raise AppError(502, "STREAM_INTERRUPTED", "生成连接中断，未收到完整正文") from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, RecursionError):
            # 上游错误正文、请求参数、URL 均不向界面或日志透传。
            raise _failure() from None
