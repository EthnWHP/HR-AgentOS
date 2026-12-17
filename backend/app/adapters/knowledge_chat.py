"""百炼兼容接口。按调用场景选择独立的地址、模型和凭据。"""

import json
import logging
from collections.abc import AsyncIterator

import httpx

from app.core.config import settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)
# 生成首帧或完整的 JSON 可能需要较长时间，连接和写入仍快速超时。
MODEL_TIMEOUT = httpx.Timeout(15, read=60)


def _object(**properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


SCHEMAS = {
    "intent": _object(
        intent={"type": "string", "enum": ["kb", "general"]},
        query={"type": "string"},
        keywords={"type": "array", "items": {"type": "string"}},
    ),
    "evidence": _object(
        evidence={
            "type": "array",
            "items": _object(index={"type": "integer"}, quote={"type": "string"}),
        }
    ),
}


def request_options(system: str, data: dict, *, stream: bool, agent: bool = False) -> dict:
    if agent:
        key, model, base = settings.llm_api_key, settings.llm_model, settings.llm_base_url
        key_name = "LLM_API_KEY"
    else:
        key, model, base = (
            settings.knowledge_api_key,
            settings.knowledge_model,
            settings.knowledge_base_url,
        )
        key_name = "KNOWLEDGE_API_KEY"
    if settings.knowledge_mode != "live" or not key:
        raise AppError(503, "CHAT_NOT_CONFIGURED", f"请检查 KNOWLEDGE_MODE 并配置 {key_name}")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ],
        "stream": stream,
        "temperature": 0,
        "enable_thinking": False,
        "max_tokens": 1800 if stream else 1000,
    }
    if not stream:
        payload["response_format"] = {"type": "json_object"}
        if model == "qwen4-max":
            name = "evidence" if "candidates" in data else "intent"
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": name, "strict": True, "schema": SCHEMAS[name]},
            }
    return {
        "url": base + "/chat/completions",
        "json": payload,
        "headers": {"Authorization": f"Bearer {key}"},
    }


def model_error(exc: Exception, stage: str) -> AppError:
    # 仅记录环节与异常类型，不输出供应商响应、制度或问题正文。
    logger.warning("knowledge stage=%s error=%s", stage, type(exc).__name__)
    if isinstance(exc, httpx.HTTPStatusError):
        if exc.response.status_code == 429:
            return AppError(429, "CHAT_LIMIT", "问答服务限流或额度不足，请稍后重试")
        if exc.response.status_code in (401, 403):
            key = "LLM_API_KEY" if stage == "agent" else "KNOWLEDGE_API_KEY"
            return AppError(502, "CHAT_AUTH", f"请检查 {key} 和对应模型权限")
    if isinstance(exc, httpx.RequestError):
        return AppError(502, "CHAT_CONNECTION", "问答模型连接异常，请稍后重试")
    return AppError(502, "CHAT_INVALID", "问答服务返回异常，请稍后重试")


async def decide(system: str, data: dict) -> dict:
    options = request_options(system, data, stream=False)
    try:
        async with httpx.AsyncClient(timeout=MODEL_TIMEOUT, trust_env=False) as client:
            response = await client.post(**options)
        response.raise_for_status()
        choice = response.json()["choices"][0]
        if choice["finish_reason"] != "stop":
            raise AppError(502, "CHAT_INCOMPLETE", "模型未完成结构化判断，请重试")
        result = json.loads(choice["message"]["content"])
        if not isinstance(result, dict):
            raise TypeError
        return result
    except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError) as exc:
        raise model_error(exc, "evidence" if "candidates" in data else "intent") from None


async def stream_reply(system: str, data: dict, *, agent: bool = False) -> AsyncIterator[str]:
    """只取增量正文，不转发思考字段、供应商错误体、工具调用或不完整的结束帧。"""
    options = request_options(system, data, stream=True, agent=agent)
    stopped = False
    try:
        async with (
            httpx.AsyncClient(timeout=MODEL_TIMEOUT, trust_env=False) as client,
            client.stream("POST", **options) as response,
        ):
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    if stopped:
                        return
                    break
                item = json.loads(raw)
                if not item["choices"] and "usage" in item:
                    continue
                choice = item["choices"][0]
                delta = choice["delta"].get("content")
                if delta is not None:
                    if not isinstance(delta, str) or "\x00" in delta or stopped:
                        raise ValueError
                    if delta:
                        yield delta
                reason = choice.get("finish_reason")
                if reason:
                    if reason != "stop":
                        raise AppError(502, "CHAT_INCOMPLETE", "模型未完整生成，请缩短问题后重试")
                    stopped = True
    except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise model_error(exc, "agent" if agent else "answer") from None
    raise AppError(502, "CHAT_INTERRUPTED", "模型输出中断，请重试")
