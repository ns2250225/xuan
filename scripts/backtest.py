"""竞彩比分预测回测：用 fetch_history.py 采集的官方历史赛果（lottery_lab 同源数据）。

评估「每场 k 个比分、命中任意一个算命中」，并测量多样性（不再恒猜常见比分）：

    python scripts/backtest.py                            # 默认 data/jc_history.csv.gz，留出 2025-07-01 之后
    python scripts/backtest.py --holdout-from 2026-06-01  # 换留出窗口（防过拟合的第二验证窗）
    python scripts/backtest.py --db lottery.db            # 直接回测 lottery_lab 的 jc_matches 库

对照方案：v3 分级融合（现行，赔率强弱分明时随市场）、v2 纯卦象方向、全市场方向、
恒猜全局 top-k、联赛最常见 k 比分、古法直断。

留出期的比赛不参与建表；建表只用在留出开始前已完赛的比赛。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model import (  # noqa: E402
    N_SCORES, OTHER, TIYONG_DIR, build_tables, load_rows, predict_with_tables, score_index, score_of,
)
from xuanxue import GUFA_TOP3, paipan  # noqa: E402


# ---- 数据载入 ---------------------------------------------------------------------

def rows_from_db(db_path: str) -> list[dict]:
    """读 lottery_lab 的 jc_matches：比分从 result_crs 还原；胜/平/负其他（-1 开头）与无赛果跳过。"""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    out: list[dict] = []
    for r in conn.execute(
        "SELECT match_id, match_date, league_name, home_team, away_team, result_crs, had_h, had_d, had_a FROM jc_matches"
    ):
        crs = (r["result_crs"] or "").strip()
        try:
            hg, ag = (int(x) for x in crs.split(":"))
            day = date.fromisoformat(r["match_date"])
        except ValueError:
            continue
        try:
            odds = (float(r["had_h"]), float(r["had_d"]), float(r["had_a"]))
        except (TypeError, ValueError):
            odds = None
        out.append({
            "match_id": r["match_id"], "date": day,
            "league": (r["league_name"] or "").strip(), "abbr": "",
            "home": r["home_team"] or "", "away": r["away_team"] or "",
            "hg": hg, "ag": ag, "odds": odds,
        })
    conn.close()
    return out


# ---- 对照方案 ---------------------------------------------------------------------

def predict_league_top3(t: dict, league_names: tuple[str, ...], k: int = 4) -> list[str]:
    league = next((n for n in league_names if n in t["leagues"]), None)
    lg = t["leagues"].get(league) if league else None
    dist = lg["scores"] if lg else t["global"]["scores"]
    return [score_of(i) for i in sorted(range(OTHER), key=lambda i: -dist[i])[:k]]


def predict_gufa(r: dict) -> list[str]:
    pan = paipan(r["date"], r["home"], r["away"])
    return [f"{h}-{a}" for h, a in GUFA_TOP3[pan["feats"]["tiyong"]]]


# ---- 指标 ------------------------------------------------------------------------

def metrics(trios: list[list[str]], rows: list[dict], topk: int) -> dict:
    hits = sum(1 for r, t in zip(rows, trios)
               if f"{r['hg']}-{r['ag']}" in t[:topk])
    bag = Counter(frozenset(t[:topk]) for t in trios)
    n = len(trios) or 1
    return {
        "matches": len(trios),
        "hit": round(hits / n, 4),
        "distinct_trios": len(bag),
        "modal_share": round(bag.most_common(1)[0][1] / n, 4),
    }


# ---- 评估入口 --------------------------------------------------------------------

def evaluate(train: list[dict], hold: list[dict], topk: int = 4) -> dict:
    tables = build_tables(train)
    names_of = [(r["league"],) for r in hold]
    glob_top = [score_of(i) for i in sorted(range(OTHER), key=lambda i: -tables["global"]["scores"][i])[:topk]]

    v3 = [predict_with_tables(tables, r["date"], r["home"], r["away"], nm, topk, odds=r["odds"])
          for r, nm in zip(hold, names_of)]
    pure = [predict_with_tables(tables, r["date"], r["home"], r["away"], nm, topk,
                                direction_hint=TIYONG_DIR[paipan(r["date"], r["home"], r["away"])["feats"]["tiyong"]])
            for r, nm in zip(hold, names_of)]

    runs: dict[str, list] = {
        "v3 分级融合（现行）": [[s["score"] for s in p["scores"]] for p in v3],
        "v2 纯卦象方向": [[s["score"] for s in p["scores"]] for p in pure],
        "全市场方向": [[s["score"] for s in predict_with_tables(
            tables, r["date"], r["home"], r["away"], nm, topk, odds=r["odds"], mode="market")["scores"]]
            for r, nm in zip(hold, names_of)],
        f"恒猜全局 top{topk}": [glob_top for _ in hold],
        "联赛最常见 k 比分": [predict_league_top3(tables, nm, topk) for nm in names_of],
        "古法直断（体用生克定三比分）": [predict_gufa(r) for r in hold],
    }

    out = {"holdout_matches": len(hold), "topk": topk, "models": {}}
    for name, trios in runs.items():
        out["models"][name] = metrics(trios, hold, topk)

    # v3 的方向来源与混淆：市场断语占多少、断语方向 vs 实际方向
    src = Counter(p["direction_source"] for p in v3)
    confusion = [[0] * 3 for _ in range(3)]
    hit_by_src = {"market": [0, 0], "guaxiang": [0, 0]}
    for r, nm, p, trio in zip(hold, names_of, v3, runs["v3 分级融合（现行）"]):
        pd = {"主胜向": 0, "平向": 1, "客胜向": 2}[p["direction"]]
        ad = 0 if r["hg"] > r["ag"] else 1 if r["hg"] == r["ag"] else 2
        confusion[pd][ad] += 1
        if f"{r['hg']}-{r['ag']}" in trio[:topk]:
            bucket = hit_by_src[p["direction_source"]]
            bucket[0] += 1
        hit_by_src[p["direction_source"]][1] += 1
    n = len(hold) or 1
    out["v3_direction"] = {
        "pred_distribution": [round(x / n, 4) for x in
                              (sum(row) for row in zip(*confusion))],
        "source_share": {k: round(v / n, 4) for k, v in src.items()},
        "confusion_pred_x_actual": confusion,
        "hit_by_source": {k: {"n": v[1], "hit": round(v[0] / v[1], 4) if v[1] else None}
                          for k, v in hit_by_src.items()},
    }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="竞彩比分预测回测")
    ap.add_argument("--data", default="data/jc_history.csv.gz", help="fetch_history.py 的输出文件")
    ap.add_argument("--db", help="改用 lottery_lab 的 SQLite（jc_matches 表）")
    ap.add_argument("--holdout-from", default="2025-07-01", help="该日期及之后的比赛作留出集")
    ap.add_argument("--topk", type=int, default=4)
    ap.add_argument("--json", help="把结果同时写成 JSON")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    rows = rows_from_db(args.db) if args.db else load_rows(args.data)
    cut = date.fromisoformat(args.holdout_from)
    train = [r for r in rows if r["date"] < cut]
    hold = [r for r in rows if r["date"] >= cut]
    print(f"数据：{len(rows)} 场；建表 {len(train)} 场（< {cut}），留出 {len(hold)} 场（≥ {cut}）", file=sys.stderr)

    res = evaluate(train, hold, args.topk)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if args.json:
        Path(args.json).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
