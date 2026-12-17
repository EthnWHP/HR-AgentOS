"""面试评价 v1.1。按有效问答计算分项，并在证据充足时折算百分制。"""

from copy import deepcopy
from datetime import UTC, datetime

from app.core.errors import AppError

RULE_VERSION = "v1.1"
VERDICT = {"切题": 1, "部分切题": 0.5, "答非所问": 0, "回避": 0, "未作答": 0}
SUBSTANCE = {"none": 0, "claim": 1, "action": 2, "data": 4}
FOLLOWUP = {"none": 0, "surface": 2, "deep": 4}
WEIGHTS = {"问答一致性": 35, "事实信息量": 35, "逻辑条理性": 15, "表达组织能力": 15}
MODEL_DIMENSIONS = ("逻辑条理性", "表达组织能力")
RECOMMENDATIONS = ("推荐", "待定", "不推荐")
MIN_SAMPLES = 3


def _weighted_score(dimensions: list[dict]) -> float:
    # 只按有证据的维度重新分配权重，面试官追问统计不计入候选人成绩。
    scored = [row for row in dimensions if row["status"] == "scored"]
    weighted = sum(WEIGHTS[row["name"]] * row["score"] for row in scored)
    return round(25 * weighted / sum(WEIGHTS[row["name"]] for row in scored), 1)


def _normalize_pair(pair: dict) -> dict:
    # 缺失或非法标签不能默认成某个分档，也不能改变原文与轮号。
    pair = pair.copy()
    for field, options in (("verdict", VERDICT), ("substance", SUBSTANCE), ("followup", FOLLOWUP)):
        raw = pair.get(field)
        value = raw.strip().lower() if isinstance(raw, str) else ""
        pair[field] = value if value in options else ""
    if pair["verdict"] == "未作答":
        # 空回答已在问答一致性中扣分，不再参与事实层级平均值。
        pair["substance"] = ""
    return pair


def _execution(pairs: list[dict]) -> dict:
    labels = [pair["followup"] for pair in pairs if pair["followup"]]
    followups = len(labels) - labels.count("none")
    deep = labels.count("deep")
    mean = None
    level = "未知"
    note = f"可判断追问深度的问答不足 {MIN_SAMPLES} 组。"
    if len(labels) >= MIN_SAMPLES:
        mean = sum(FOLLOWUP[label] for label in labels) / len(labels)
        level = "充分" if mean >= 3 else "一般" if mean >= 1.5 else "偏浅"
        note = f"在 {len(labels)} 组可判断的问答中，面试官深入追问了 {deep} 组。"
    return {
        "question_count": len(pairs),
        "followup_count": followups,
        "deep_count": deep,
        "followup_rate": round(followups / len(pairs), 2) if labels else None,
        "depth_score": round(mean, 1) if mean is not None else None,
        "depth_level": level,
        "sufficient": mean is not None,
        "note": note,
    }


def _dimension(name: str, score: int | None, reason: str, evidence: str | None = None) -> dict:
    return {
        "name": name,
        "score": score if score is not None else 0,
        "max": 4,
        "status": "scored" if score is not None else "insufficient",
        "reason": reason,
        "evidence": evidence,
        "derived": name not in MODEL_DIMENSIONS,
        "manual": False,
        "ai_score": None,
    }


def _dimensions(pairs: list[dict], report: dict) -> list[dict]:
    verdicts = [VERDICT[pair["verdict"]] for pair in pairs if pair["verdict"]]
    facts = [SUBSTANCE[pair["substance"]] for pair in pairs if pair["substance"]]
    consistency = information = None
    basis = f"有效回应判定不足 {MIN_SAMPLES} 组。"
    fact_basis = f"剔除未作答后，有效事实层级不足 {MIN_SAMPLES} 组。"
    if len(verdicts) >= MIN_SAMPLES:
        ratio = sum(verdicts) / len(verdicts)
        consistency = sum(ratio >= threshold for threshold in (0.1, 0.4, 0.7, 0.9))
        basis = f"{len(verdicts)} 组问答，部分切题按半组计算，正面回应占比 {ratio:.1%}。"
    if len(facts) >= MIN_SAMPLES:
        average = sum(facts) / len(facts)
        # 分子非负，2.5 取 3，避免 Python round 默认取偶数。
        information = int(average + 0.5)
        fact_basis = f"剔除未作答后，{len(facts)} 组回答的事实层级均值为 {average:.2f}。"

    rows = [
        _dimension("问答一致性", consistency, basis),
        _dimension("事实信息量", information, fact_basis),
    ]
    # 即便模型附带了总分或其他维度，也只接受下列两个量表分。
    model_rows = report.get("dimensions", [])
    if not isinstance(model_rows, list) or not all(isinstance(row, dict) for row in model_rows):
        raise AppError(502, "ANALYSIS_INVALID", "面试评价未提供有效的维度列表，请重新分析")
    for name in MODEL_DIMENSIONS:
        matches = [item for item in model_rows if item.get("name") == name]
        item = matches[0] if matches else {}
        score = item.get("score") if item.get("status", "scored") == "scored" else None
        if len(matches) > 1 or (
            score is not None and (type(score) is not int or not 0 <= score <= 4)
        ):
            raise AppError(502, "ANALYSIS_INVALID", "面试评价的维度或分数无效，请重新分析")
        reason = item.get("reason") or ("缺少可评分的证据。" if score is None else "")
        rows.append(_dimension(name, score, reason, item.get("evidence")))
    return rows


def build_evaluation(
    qa_pairs: list[dict],
    report: dict,
    transcript_len: int,
    *,
    mode: str = "live",
    notes: list[str] | None = None,
) -> dict:
    pairs = [_normalize_pair(pair) for pair in qa_pairs]
    dimensions = _dimensions(pairs, report)
    missing = sum(
        1
        for pair in pairs
        if not pair["verdict"] or (pair["verdict"] != "未作答" and not pair["substance"])
    )
    reasons = []
    if transcript_len < 800:
        reasons.append("逐字稿不足 800 字，无法可靠评价。")
    if sum(row["status"] == "scored" for row in dimensions) < 3:
        reasons.append("可判断的维度不足 3 项。")
    if pairs and missing / len(pairs) >= 0.2:
        reasons.append(f"{missing}/{len(pairs)} 组问答缺少判定标签，请核对逐字稿。")

    recommendation = report.get("recommendation")
    confidence = report.get("confidence")
    return {
        "rule_version": RULE_VERSION,
        "prompt_version": report.get("prompt_version", "interview-v1"),
        "mode": mode,
        "dimensions": dimensions,
        "qa_pairs": pairs,
        "execution": _execution(pairs),
        "total_score": None if reasons else _weighted_score(dimensions),
        "score_basis": "、".join(f"{name} {weight}%" for name, weight in WEIGHTS.items())
        + "。仅按可评分维度折算百分制。",
        "insufficient": bool(reasons),
        "notes": [*reasons, *(notes or [])],
        "summary": report.get("summary", ""),
        "strengths": report.get("strengths", []),
        "risks": report.get("risks", []),
        "risk_signals": report.get("risk_signals", []),
        "confidence": "低" if reasons or confidence not in ("高", "中", "低") else confidence,
        "recommendation": "待定"
        if reasons or recommendation not in RECOMMENDATIONS
        else recommendation,
        "manual_override": None,
    }


def apply_manual_scores(
    evaluation: dict,
    updates: list[dict],
    note: str,
    operator: str = "",
    recommendation: str | None = None,
) -> dict:
    """返回新对象供 SQLAlchemy 识别 JSON 变更，原报告与首次模型分均不变。"""
    if not evaluation or evaluation.get("insufficient") or evaluation.get("total_score") is None:
        raise AppError(409, "INSUFFICIENT_EVIDENCE", "暂无可复核的完整评价，请补充材料后重新分析")
    if not isinstance(note, str) or not 1 <= len(note.strip()) <= 500 or "\x00" in note:
        raise AppError(422, "INVALID_INPUT", "请填写 1 至 500 字的修订原因")
    if recommendation is not None and recommendation not in RECOMMENDATIONS:
        raise AppError(422, "INVALID_INPUT", "请选择有效的综合建议")

    result = deepcopy(evaluation)
    by_name = {row["name"]: row for row in result["dimensions"]}
    seen = set()
    changes = []
    for update in updates:
        name, score = update.get("name"), update.get("score")
        if not isinstance(name, str) or name not in by_name or name in seen:
            raise AppError(422, "INVALID_INPUT", "评分维度无效或重复")
        if type(score) is not int or not 0 <= score <= 4:
            raise AppError(422, "INVALID_INPUT", "维度分数须为 0 至 4 的整数")
        seen.add(name)
        row = by_name[name]
        if row["status"] == "scored" and row["score"] == score:
            continue
        if not row["manual"]:
            row["ai_score"] = row["score"] if row["status"] == "scored" else None
        changes.append(
            {
                "name": name,
                "ai_score": row["ai_score"],
                "before_score": row["score"],
                "before_status": row["status"],
                "manual_score": score,
            }
        )
        row.update(score=score, status="scored", manual=True)

    decision = None
    if recommendation and recommendation != result["recommendation"]:
        decision = {"from": result["recommendation"], "to": recommendation}
        result["recommendation"] = recommendation
    if not changes and not decision:
        return result

    previous = result.get("manual_override") or {}
    history = previous.get("history", [])
    total = _weighted_score(result["dimensions"])
    history.append(
        {
            "at": datetime.now(UTC).isoformat(),
            "operator": str(operator or "人工"),
            "note": note.strip(),
            "changes": changes,
            "recommendation": decision,
            "total_before": result["total_score"],
            "total_after": total,
        }
    )
    result["manual_override"] = {
        "count": len(history),
        "original_total_score": previous.get("original_total_score", result["total_score"]),
        "history": history,
    }
    result["total_score"] = total
    return result
