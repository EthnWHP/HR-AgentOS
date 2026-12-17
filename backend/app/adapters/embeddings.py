"""百炼兼容接口与离线开发用的字符散列。两种模式永不混查或自动降级。"""

import hashlib
import math

import httpx

from app.core.config import settings
from app.core.errors import AppError

BATCH_SIZE = 10


def active_model() -> str:
    return settings.embedding_model if settings.embedding_mode == "live" else "demo"


def demo_vector(text: str) -> list[float]:
    """仅供离线联调，使用字符与相邻字符对，保证每次启动结果相同。"""
    values = [0.0] * settings.embedding_dim
    text = text.casefold()
    for i in range(len(text)):
        for token in (text[i], text[i : i + 2]):
            pos = int.from_bytes(hashlib.blake2s(token.encode(), digest_size=4).digest(), "big")
            values[pos % len(values)] += 1
    return values


def decode_batch(response: httpx.Response, size: int) -> list[list[float]]:
    try:
        entries = sorted(response.json()["data"], key=lambda row: row["index"])
        if [row["index"] for row in entries] != list(range(size)):
            raise ValueError
        result = []
        for entry in entries:
            vec = entry["embedding"]
            if not isinstance(vec, list) or len(vec) != settings.embedding_dim:
                raise ValueError
            if not all(type(n) in (float, int) and math.isfinite(n) for n in vec) or not any(vec):
                raise ValueError
            result.append(vec)
        return result
    except (KeyError, TypeError, ValueError, OverflowError):
        raise AppError(502, "EMBEDDING_INVALID", "向量返回数量、顺序或维度异常，请重试") from None


async def embed_texts(texts: list[str], model: str) -> list[list[float]]:
    if model == "demo":
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(lambda: [demo_vector(t) for t in texts])
    if model != active_model():
        raise AppError(409, "MODEL_CHANGED", "向量模型已切换，请重新上传文档")
    if not settings.embedding_api_key:
        raise AppError(503, "EMBEDDING_NOT_CONFIGURED", "请配置 EMBEDDING_API_KEY")
    vectors = []
    # 仅向配置的 HTTPS 地址发送分块或检索词，不附带文件名、账号和磁盘路径。
    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            try:
                response = await client.post(
                    settings.embedding_base_url + "/embeddings",
                    headers={"Authorization": f"Bearer {settings.embedding_api_key}"},
                    json={
                        "model": model,
                        "input": batch,
                        "dimensions": settings.embedding_dim,
                        "encoding_format": "float",
                    },
                )
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status == 429:
                    raise AppError(
                        429, "EMBEDDING_LIMIT", "向量服务限流或额度不足，请稍后重试"
                    ) from None
                if status in (401, 403):
                    raise AppError(
                        502, "EMBEDDING_AUTH", "请检查 EMBEDDING_API_KEY 和向量模型权限"
                    ) from None
                raise AppError(
                    502, "EMBEDDING_ERROR", f"向量服务请求失败（HTTP {status}）"
                ) from None
            except httpx.RequestError:
                raise AppError(502, "EMBEDDING_NETWORK", "无法连接向量服务，请稍后重试") from None
            vectors.extend(decode_batch(response, len(batch)))
    return vectors
