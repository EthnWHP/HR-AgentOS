"""融合分数、退化场景与跨账号来源的单元测试，不连接数据库及模型。"""

from dataclasses import replace
from uuid import UUID

import pytest

from app.services.knowledge_retrieval import Candidate, _fuse, _terms


def candidate(i: int, score: float) -> Candidate:
    return Candidate(
        document_id=UUID(int=10),
        knowledge_base_id=UUID(int=20),
        owner_id=UUID(int=30),
        file_name="入职制度.md",
        chunk_index=i,
        text=f"第{i + 1}节正文",
        score=score,
    )


def test_weighted_min_max_threshold_and_key():
    semantic = [candidate(0, 0.9), candidate(1, 0.6), candidate(2, 0.3)]
    lexical = [candidate(1, 1.0), candidate(2, 0.60), candidate(0, 0.51), candidate(3, 0.5)]
    hits = _fuse(semantic, lexical)
    assert [hit.chunk_index for hit in hits] == [0, 1, 2]
    # 语义 [1, .5, 0]，词法 [1, .2, .02, 0]，严格小于 .2 的单路贡献为零。
    assert [hit.score for hit in hits] == pytest.approx([0.7, 0.65, 0.06])
    assert semantic[0].score == 0.9


def test_single_chunk_and_equal_scores_are_preserved():
    row = candidate(0, 0.8)
    (hit,) = _fuse([row], [replace(row, score=0.4)])
    assert hit.score == pytest.approx(0.68)
    # 同名文件的同序号块不能跨文档误去重。
    second = replace(row, document_id=UUID(int=40))
    tied = _fuse([], [second, row])
    assert [hit.document_id for hit in tied] == [row.document_id, second.document_id]
    assert [hit.score for hit in tied] == pytest.approx([0.24, 0.24])


def test_no_evidence_and_weak_or_invalid_similarity():
    assert _fuse([], []) == []
    assert _fuse([candidate(0, 0.19)], [candidate(0, 0.1)]) == []
    assert _fuse([candidate(0, 0.1), candidate(1, 0)], []) == []
    assert _fuse([candidate(0, float("nan"))], []) == []


def test_top_eight_are_stable():
    assert [
        c.chunk_index for c in _fuse([candidate(i, 0.5) for i in range(9, -1, -1)], [])
    ] == list(range(8))


def test_source_whitelist():
    row = candidate(3, 0.7)
    metadata = {
        "file_name": row.file_name,
        "document_id": str(row.document_id),
        "chunk_index": 3,
        "score": 0.7,
    }
    assert row.source(UUID(int=999)) == metadata
    assert row.source(row.owner_id) == {**metadata, "text": row.text}


def test_lexical_terms_handle_chinese_english_and_symbols():
    assert _terms("请问，HR 的转正流程有哪些？", ["转正流程", "hR", "审批人", "100%", "_%"]) == [
        "hr",
        "转正流程",
        "审批人",
        "100",
    ]
    assert _terms("如何", ["请问", "?", "_%"]) == []
    assert len(_terms("", [f"term{i}" for i in range(10)])) == 6
    assert len(_terms(" ".join([str(i) for i in range(10, 99)]), [])) == 12
