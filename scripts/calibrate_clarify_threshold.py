"""澄清阈值标定：把 LOW_TOPIC_SIMILARITY 从经验值变成量出来的值。

## 要解决的问题

`caliber_conflicts_with()` 用「本次问句 vs 沉淀条目」的语义相似度判断是否跑题：
低于 LOW_TOPIC_SIMILARITY(0.35) → 判跑题 → 冲突 → 反问。
0.35 是拍的。实测已暴露边界：
- 「净收入怎么算」vs「含退款」= 0.383，压在 0.35 之上 → 判**不冲突**（疑似判错）

## 标定方法

不追求学术严谨，追求「够用且可解释」：
1. 造两组**有标注**的句对（同口径 vs 不同口径），标注依据是**口径语义**而非字面
2. 用真实 embedding 算 cosine，看两组分布是否可分
3. 报出：两组的分位数、重叠区、以及候选阈值下的**误判率**
4. 阈值选「误判总数最小」的那个，并**明示它偏向哪一边**

## 关键设计：比较对象是「问题」不是「答案」

真实调用是 `caliber_conflicts_with(query, answer, question)`，
内部比的是 `query` vs `" ".join([question, answer])` —— 即**原问题+答案**。
所以标定也按这个口径造：**句对 = (本次问句, 原问题+沉淀答案)**。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.agents.data_analyst import clarify_memory as cm  # noqa: E402

# --------------------------------------------------------------------------- #
# 标注集
# --------------------------------------------------------------------------- #
# same = 同一个口径（不该反问）；diff = 不同口径（应该反问）
# 每条形如 (本次问句, 原问题, 沉淀答案)
SAME_CALIBER = [
    # —— 同口径，换说法（最容易被误判的一档，重点样本）——
    ("各区域营收是多少", "区域营收怎么算", "按区域汇总营收"),
    ("营收按区域拆一下", "区域营收怎么算", "按区域汇总营收"),
    ("分区域的收入情况", "区域营收怎么算", "按区域汇总营收"),
    ("华东华南营收对比", "区域营收怎么算", "按区域汇总营收"),
    ("区域营收趋势", "区域营收怎么算", "按区域汇总营收"),
    ("区域营收结构", "区域营收怎么算", "按区域汇总营收"),
    ("含退款的营收", "营收含不含退款", "含退款"),
    ("GMV 含退款吗", "营收含不含退款", "含退款"),
    ("我们说的营收是含退款的吗", "营收含不含退款", "含退款"),
    ("营收口径确认一下", "营收含不含退款", "含退款"),
    ("各渠道订单量", "渠道订单数怎么算", "按渠道统计订单笔数"),
    ("渠道订单数趋势", "渠道订单数怎么算", "按渠道统计订单笔数"),
    ("分渠道订单量对比", "渠道订单数怎么算", "按渠道统计订单笔数"),
    ("各区域客户数", "区域客户数怎么算", "按区域统计客户数"),
    ("区域客户数", "区域客户数怎么算", "按区域统计客户数"),
]

DIFF_CALIBER = [
    # —— 明确不同口径（应该反问）——
    ("不含退款的营收", "营收含不含退款", "含退款"),
    ("剔除退款后的营收", "营收含不含退款", "含退款"),
    ("净收入怎么算", "营收含不含退款", "含退款"),
    ("不含税的营收", "营收含不含退款", "含退款"),
    ("营收结构按品类拆", "营收含不含退款", "含退款"),
    # —— 跑题（完全不同话题）——
    ("公司三年战略是什么", "营收含不含退款", "含退款"),
    ("团队人员怎么扩张", "区域营收怎么算", "按区域汇总营收"),
    ("预算怎么编", "区域营收怎么算", "按区域汇总营收"),
    ("实验早停规则", "区域营收怎么算", "按区域汇总营收"),
    ("服务器成本多少", "渠道订单数怎么算", "按渠道统计订单笔数"),
    ("办公场地租金", "各区域营收怎么算", "按区域汇总营收"),
]


def _sim(a: str, b: str):
    return cm._embedding_similarity(a, b)


def main() -> int:
    t0 = time.time()
    print("加载嵌入模型…")
    warm = _sim("预热", "预热")
    print(f"模型就绪（{warm is not None}），耗时 {time.time() - t0:.1f}s\n")

    if warm is None:
        print("嵌入模型不可用，无法标定。")
        return 1

    same_sims, diff_sims = [], []
    print("=== 同口径句对（应判「不冲突」）===")
    for q, orig, ans in SAME_CALIBER:
        s = _sim(q, f"{orig} {ans}")
        same_sims.append(s)
        flag = ""
        if s < cm.LOW_TOPIC_SIMILARITY:
            flag = "  ← 当前阈值下会误判为冲突（多问一次）"
        print(f"  {s:.3f}  {q}{flag}")

    print("\n=== 不同口径句对（应判「冲突」）===")
    for q, orig, ans in DIFF_CALIBER:
        s = _sim(q, f"{orig} {ans}")
        diff_sims.append(s)
        flag = ""
        if s >= cm.LOW_TOPIC_SIMILARITY:
            flag = "  ← 当前阈值下会漏判（套错口径）"
        print(f"  {s:.3f}  {q}{flag}")

    def pct(vals, p):
        vs = sorted(vals)
        i = min(len(vs) - 1, max(0, int(round(p * (len(vs) - 1)))))
        return vs[i]

    print("\n=== 分布 ===")
    print(f"同口径 n={len(same_sims)}  min={min(same_sims):.3f} "
          f"P10={pct(same_sims,.1):.3f} P25={pct(same_sims,.25):.3f} "
          f"中位={pct(same_sims,.5):.3f} max={max(same_sims):.3f}")
    print(f"异口径 n={len(diff_sims)}  min={min(diff_sims):.3f} "
          f"P10={pct(diff_sims,.1):.3f} P25={pct(diff_sims,.25):.3f} "
          f"中位={pct(diff_sims,.5):.3f} max={max(diff_sims):.3f}")

    # 候选阈值扫描
    print("\n=== 候选阈值（误判数 = 同口径被判冲突 + 异口径被判不冲突）===")
    best = None
    for th in [round(x, 2) for x in [i / 100 for i in range(20, 81, 5)]]:
        fp = sum(1 for s in same_sims if s < th)      # 多问一次
        fn = sum(1 for s in diff_sims if s >= th)     # 套错口径
        tot = fp + fn
        mark = ""
        if best is None or tot < best[1]:
            best = (th, tot)
            mark = "  ★"
        print(f"  th={th:.2f}  多问={fp}  套错={fn}  合计={tot}{mark}")

    print(f"\n当前阈值 {cm.LOW_TOPIC_SIMILARITY}；"
          f"本标定集上最优 th={best[0]}（合计误判 {best[1]}）")

    out = {
        "threshold_now": cm.LOW_TOPIC_SIMILARITY,
        "threshold_best": best[0],
        "same_n": len(same_sims),
        "diff_n": len(diff_sims),
        "same_min": round(min(same_sims), 3),
        "diff_max": round(max(diff_sims), 3),
        "same_median": round(pct(same_sims, .5), 3),
        "diff_median": round(pct(diff_sims, .5), 3),
    }
    p = Path(__file__).resolve().parent / "calibration-threshold.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果写入 {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
