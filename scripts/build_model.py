"""重建 data/model.json（v3）：从官方历史赛果建全局/联赛比分表与分方向比分表。

数据是 scripts/fetch_history.py 采集的官方接口赛果（与 lottery_lab 项目同源），
队名为线上同款官方中文名。流程：

    python scripts/build_model.py                          # 全量建表 + 留出回测写入 model.json
    python scripts/build_model.py --holdout-from 2026-06-01
    python scripts/build_model.py --data data/jc_history.csv.gz --dry-run

线上表永远用全量数据；--holdout-from 只决定回测摘要用哪个验证窗（默认 2026-06-01，
与选型窗 2025-07-01 分开，防过拟合——见 references/backtest.md）。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest  # noqa: E402
from model import DATA, FUSION_RATIO, load_rows  # noqa: E402

DATA_SOURCE = "官方接口 getUniformMatchResultV1（scripts/fetch_history.py 采集，lottery_lab https://github.com/ahui-ABC/lottery_lab 同源）"
TOPK = 4


def main() -> int:
    ap = argparse.ArgumentParser(description="重建 data/model.json（v3 分级融合模型）")
    ap.add_argument("--data", default="data/jc_history.csv.gz", help="fetch_history.py 的输出文件")
    ap.add_argument("--holdout-from", default="2026-06-01",
                    help="回测验证窗起点（不影响的线上表，表永远用全量数据）")
    ap.add_argument("--out", default=str(DATA / "model.json"))
    ap.add_argument("--dry-run", action="store_true", help="只打印摘要，不写 model.json")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    rows = load_rows(args.data)
    if not rows:
        print("没有可用的历史数据，请先运行 scripts/fetch_history.py", file=sys.stderr)
        return 2
    cut = date.fromisoformat(args.holdout_from)
    train = [r for r in rows if r["date"] < cut]
    hold = [r for r in rows if r["date"] >= cut]

    print(f"建表：全量 {len(rows)} 场；回测：建表 {len(train)}（< {cut}） / 验证 {len(hold)}（≥ {cut}），topk={TOPK}",
          file=sys.stderr)
    eval_res = backtest.evaluate(train, hold, topk=TOPK) if hold else None
    key = "v3 分级融合（现行）"

    full = backtest.build_tables(rows)
    league_hist = {name: v["n"] for name, v in full["leagues"].items()}
    doc = {
        "schema": 2,
        "m_league": full["m_league"], "m_score": full["m_score"],
        "fusion_ratio": FUSION_RATIO,
        "variant": {
            "name": "graded-fusion",
            "max_goals": full["max_goals"],
            "rule": "分级断语：赔率最低/次低 ≤ fusion_ratio（强弱分明）时方向随市场热门，"
                    "赔率接近或未开售时随体用生克（比和→平，用生体/体克用→主胜，体生用/用克体→客胜）；"
                    "方向内取该方向实际赛果的联赛历史比分分布（收缩）前 k-1 个比分 + 全局最稳比分作退守",
        },
        "history": {
            "matches": len(rows),
            "first": min(r["date"] for r in rows).isoformat(),
            "last": max(r["date"] for r in rows).isoformat(),
            "source": DATA_SOURCE,
            "leagues": dict(sorted(league_hist.items(), key=lambda kv: -kv[1])),
        },
        "backtest": {
            "topk": TOPK,
            "holdout_from": args.holdout_from,
            "holdout_matches": eval_res["holdout_matches"] if eval_res else 0,
            "hit": eval_res["models"][key]["hit"] if eval_res else None,
            "distinct_trios": eval_res["models"][key]["distinct_trios"] if eval_res else None,
            "modal_share": eval_res["models"][key]["modal_share"] if eval_res else None,
            "source_share": eval_res["v3_direction"]["source_share"] if eval_res else {},
            "baselines": {k: v["hit"] for k, v in eval_res["models"].items()} if eval_res else {},
        },
        "global": full["global"],
        "leagues": full["leagues"],
    }
    if args.dry_run:
        print(json.dumps({k: doc[k] for k in ("history", "backtest")}, ensure_ascii=False, indent=1))
        return 0
    Path(args.out).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    print(f"已写入 {args.out}（{len(rows)} 场，{len(league_hist)} 项赛事）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
