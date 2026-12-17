"""评分标准门槛。生成和手动保存共用，只读正文，不改写用户的规则。"""

import json
import re
import unicodedata

from app.core.errors import AppError

TOTAL_KEYS = ("total_score", "total", "max_score", "总分", "满分")
DIMENSION_KEYS = ("weights", "dimensions", "criteria", "评分维度", "维度", "权重")
WEIGHT_KEYS = ("weight", "max_score", "points", "score", "权重", "分值", "满分")


def _first(obj: dict, keys: tuple[str, ...]):
    return next((obj[k] for k in keys if k in obj), None)


def _number(value) -> float | None:
    if not isinstance(value, (int, float, str)):
        return None
    match = re.fullmatch(r"\s*(\d{1,6}(?:\.\d+)?)\s*[%％分]?\s*", str(value))
    return float(match[1]) if match else None


def _structured(content: str) -> tuple[float | None, int] | None:
    # 从每个可能的对象起点解析，兼容围栏、说明文字及外层 data 包装。
    decoder = json.JSONDecoder()
    for start in re.finditer(r'{(?=\s*")', content):
        try:
            obj, _ = decoder.raw_decode(content, start.start())
        except (ValueError, RecursionError):
            continue
        dims = _first(obj, DIMENSION_KEYS)
        if not isinstance(dims, (list, dict)) or not any(k in obj for k in TOTAL_KEYS):
            continue
        names = set()
        for key, item in dims.items() if isinstance(dims, dict) else enumerate(dims):
            if isinstance(item, dict):
                key = _first(item, ("name", "dimension", "名称", "维度")) or key
                item = _first(item, WEIGHT_KEYS)
            if (_number(item) or 0) > 0:
                names.add(str(key).strip())
        return _number(_first(obj, TOTAL_KEYS)), len(names)
    return None


_TOTAL = re.compile(r"(?:总分[值数]?|总计|合计)\s*(?:[:=为是|]\s*)?(\d+(?:\.\d+)?)")
_FULL = re.compile(r"满分\s*(?:[:=为是|]\s*)?(\d+(?:\.\d+)?)")
_SCALE = re.compile(r"(?<![\d.])(\d{1,6}(?:\.\d+)?)\s*分制")
_WEIGHT = re.compile(
    r"(?:(?:分值|评分)?权重|分值|占比|百分比|满分)\s*(?:[:=为]\s*)?(\d{1,6}(?:\.\d+)?)"
    r"|(?<![\d.-])(\d{1,6}(?:\.\d+)?)\s*[%分]"
    r"|\|\s*(\d{1,6}(?:\.\d+)?)\s*\|"
)
_INDEX = re.compile(r"^(?:\d+|[一二三四五六七八九十]+)[、.)]\s*")


def _heuristic(content: str) -> tuple[float | None, int]:
    text = unicodedata.normalize("NFKC", content).replace("*", "")
    total = _TOTAL.search(text) or _SCALE.search(text) or _FULL.search(text)
    if total:
        text = text[: total.start()] + "\n" + text[total.end() :].lstrip(" 分%,、")
    groups: dict[tuple[int, int], set[str]] = {}
    previous = None
    # 标题、汇总表、编号、普通列表按顺序取最外层一组，避免重复统计子项。
    for line in re.split(r"[\n;]|(?<=[%分)])[,、]|(?<=%) +(?=\w)", text):
        row = line.strip(" \t-+")
        if not row:
            continue
        level = len(row) - len(row.lstrip("#"))
        title = row.lstrip("#| ")
        label = _INDEX.sub("", title)
        indent = len(line) - len(line.lstrip()) if line.lstrip().startswith(("-", "+")) else 0
        if level:
            group = (0, level)
        elif row.startswith("|"):
            group = (1, 0)
        else:
            group = (2 if label != title else 3, indent)
        weight = _WEIGHT.search(label)
        if not weight:
            previous = (group, label)
            continue
        if _TOTAL.search(label) or _FULL.match(label) or not float(weight[weight.lastindex]):
            continue
        name = label[: weight.start()].strip(" \t:|(-")
        if not name and previous and weight[1]:  # 维度名称与“权重：40%”分两行
            group, name = previous
        previous = None
        if re.search(r"[^\W\d_]", name):
            groups.setdefault(group, set()).add(name)
    return _number(total[1]) if total else None, len(groups[min(groups)]) if groups else 0


def inspect_criteria(content: str) -> dict:
    structured = _structured(content)
    total, count = structured or _heuristic(content)
    return {
        "detected_total": total,
        "detected_dimensions": count,
        "method": "structured" if structured else "heuristic",
    }


def check_criteria(content: str) -> dict:
    """按 M04-FR-09 校验总分声明和带权重维度，不替用户重算或修改权重。"""
    stats = inspect_criteria(content)
    total, count = stats["detected_total"], stats["detected_dimensions"]
    if total != 100 or count < 4:
        value = "未识别" if total is None else f"{total:g}"
        raise AppError(
            422,
            "CONTENT_BELOW_THRESHOLD",
            f"评分标准需声明总分 100 分且至少包含 4 个带权重维度。当前总分 {value}，识别到 {count} 个维度。",
            stats,
        )
    return stats
