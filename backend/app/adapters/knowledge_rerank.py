"""仅将问题和已授权的候选正文发往百炼，按输入索引返回各块得分。"""

import math

import httpx

from app.core.config import settings


async def score_documents(query: str, documents: list[str]) -> list[float]:
    if settings.knowledge_mode != "live" or not settings.rerank_api_key:
        raise ValueError("请检查 KNOWLEDGE_MODE 并配置 RERANK_API_KEY")
    async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
        response = await client.post(
            settings.rerank_base_url,
            headers={"Authorization": f"Bearer {settings.rerank_api_key}"},
            json={
                "model": settings.rerank_model,
                "input": {"query": query, "documents": documents},
                "parameters": {"top_n": len(documents)},
            },
        )
    response.raise_for_status()
    rows = response.json()["output"]["results"]
    if not isinstance(rows, list) or len(rows) != len(documents):
        raise ValueError("重排结果不完整")
    scores = {}
    for row in rows:
        index, score = row["index"], row["relevance_score"]
        if type(index) is not int or not 0 <= index < len(documents) or index in scores:
            raise ValueError("重排索引异常")
        if type(score) not in (float, int) or not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("重排分数异常")
        scores[index] = float(score)
    return [scores[i] for i in range(len(documents))]
