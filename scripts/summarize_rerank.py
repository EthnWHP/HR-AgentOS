"""只读取 live_rerank_ab.py 输出，复算配对指标，无网络调用。"""

import json
import sys
from pathlib import Path
from statistics import mean, median

DEFAULT = (
    Path(__file__).resolve().parents[1] / "docs/examples/knowledge/rerank-ab.jsonl"
)


def summarize(rows):
    pairs = {(r["case"], r["on"]): r for r in rows}
    cases = sorted({r["case"] for r in rows})
    if not cases or len(pairs) != len(rows) or len(rows) != len(cases) * 2:
        raise ValueError("缺少配对结果或存在重复记录")
    for case in cases:
        off, on = pairs[case, False], pairs[case, True]
        if off["gold"] != on["gold"] or off["ranked"] != off["before"]:
            raise ValueError("标注或关闭组排序不一致")
        if sorted(on["before"]) != sorted(on["ranked"]):
            raise ValueError("重排前后候选集合不一致")
    for enabled in (False, True):
        group = [pairs[i, enabled] for i in cases]
        positive = [r for r in group if r["gold"]]
        print("开启" if enabled else "关闭", len(group), "次")
        for name in ("before", "ranked"):
            rr = []
            for r in positive:
                rank = next((j for j, d in enumerate(r[name], 1) if d in r["gold"]), 0)
                rr.append(1 / rank if rank else 0)
            top3 = sum(set(r["gold"]) <= set(r[name][:3]) for r in positive)
            print(
                name,
                "Top1",
                rr.count(1),
                "/",
                len(rr),
                "MRR",
                round(mean(rr), 4),
                "前三包含全部依据",
                top3,
            )
        print(
            "引用集合完全一致", sum(set(r["sources"]) == set(r["gold"]) for r in group)
        )
        for key in ("ms", "rerank_ms"):
            values = [r[key] for r in group]
            print(key, "均值", mean(values), "中位数", median(values))
        tokens = {
            k: sum(r.get(k, 0) for r in group)
            for k in ("input", "output", "cached", "embedding", "rerank")
        }
        print("tokens", tokens)
        cost = (
            10 * tokens["input"]
            + 30 * tokens["output"]
            + 0.5 * (tokens["embedding"] + tokens["rerank"])
        )
        if cost != sum(r["micro_yuan"] for r in group):
            raise ValueError("用量与标准价估算不一致")
        print(
            "标准价合计/元",
            cost / 1e6,
            "每问/元",
            cost / len(group) / 1e6,
            "其中重排每问/元",
            tokens["rerank"] * 0.5 / len(group) / 1e6,
        )


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    summarize(
        [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    )
