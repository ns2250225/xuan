"""竞彩比分预测回测：用 fetch_history.py 采集的官方历史赛果（lottery_lab 同源数据）。

评估「每场 3 个比分、命中任意一个算命中」，并重点测量多样性（不再恒猜 1-1/1-0/2-1）：

    python scripts/backtest.py                            # 默认 data/jc_history.csv.gz，留出 2025-07-01 之后
    python scripts/backtest.py --holdout-from 2026-01-01  # 换留出窗口
    python scripts/backtest.py --db lottery.db            # 直接回测 lottery_lab 的 jc_matches 库

对照方案：本模型 v2（体用生克断方向）、v2 只用全局方向分布、v1（旧版卦格查表）、
恒猜 1-1/1-0/2-1、联赛最常见 3 比分、古法直断、市场方向（官方胜平负赔率定方向，
非玄学，仅作参照）。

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
    N_SCORES, OTHER, build_tables, load_rows, predict_with_tables, score_index, score_of,
)
from xuanxue import GUFA_TOP3, paipan  # noqa: E402

CONSTANT_TRIO = ["1-1", "1-0", "2-1"]


def _norm_dist(counts: list[int]) -> list[float]:
    s = sum(counts) or 1
    return [c / s for c in counts]


def _blend(counts: list[int], prior: list[float], m: float) -> list[float]:
    n = sum(counts)
    return [(c + m * p) / (n + m) for c, p in zip(counts, prior)]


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

def build_v1_tables(rows: list[dict]) -> dict:
    """旧版 v1 模型的表：主队卦格（卦五行|洛书数）× 联赛的比分计数。"""
    g = [0] * N_SCORES
    league_counts: dict[str, list[int]] = {}
    cells: dict[str, list[int]] = {}
    cells_all: dict[str, list[int]] = {}
    for r in rows:
        pan = paipan(r["date"], r["home"], r["away"])
        cell = f"{pan['feats']['home_wx']}|{pan['feats']['home_luoshu']}"
        idx = score_index(r["hg"], r["ag"])
        g[idx] += 1
        name = r["league"] or "其他赛事"
        league_counts.setdefault(name, [0] * N_SCORES)[idx] += 1
        cells.setdefault(f"{name}|{cell}", [0] * N_SCORES)[idx] += 1
        cells_all.setdefault(cell, [0] * N_SCORES)[idx] += 1
    return {"global": g, "leagues": league_counts, "cells": cells, "cells_all": cells_all}


def predict_v1(t: dict, r: dict, league_names: tuple[str, ...], k: int = 3) -> list[str]:
    pan = paipan(r["date"], r["home"], r["away"])
    cell = f"{pan['feats']['home_wx']}|{pan['feats']['home_luoshu']}"
    league = next((n for n in league_names if n in t["leagues"]), None)
    if league:
        prior = _blend(t["leagues"][league], _norm_dist(t["global"]), 30.0)
        counts = t["cells"].get(f"{league}|{cell}") or [0] * N_SCORES
    else:
        prior = _norm_dist(t["global"])
        counts = t["cells_all"].get(cell) or [0] * N_SCORES
    prob = _blend(counts, prior, 300.0)
    return [score_of(i) for i in sorted(range(OTHER), key=lambda i: -prob[i])[:k]]


def predict_league_top3(t: dict, league_names: tuple[str, ...], k: int = 3) -> list[str]:
    league = next((n for n in league_names if n in t["leagues"]), None)
    lg = t["leagues"].get(league) if league else None
    dist = lg["scores"] if lg else t["global"]["scores"]
    return [score_of(i) for i in sorted(range(OTHER), key=lambda i: -dist[i])[:k]]


def predict_gufa(r: dict) -> list[str]:
    pan = paipan(r["date"], r["home"], r["away"])
    return [f"{h}-{a}" for h, a in GUFA_TOP3[pan["feats"]["tiyong"]]]


def market_hint(r: dict) -> int | None:
    """官方胜平负赔率最低项对应的方向（0 主胜向 / 1 平向 / 2 客胜向）。"""
    if not r.get("odds"):
        return None
    h, d, a = r["odds"]
    return min(range(3), key=lambda i: (h, d, a)[i])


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

def evaluate(train: list[dict], hold: list[dict], topk: int = 3) -> dict:
    tables = build_tables(train)
    v1 = build_v1_tables(train)
    names_of = [(r["league"],) for r in hold]

    runs: dict[str, list] = {}
    runs["v2 断语方向模型（现行）"] = [
        [s["score"] for s in predict_with_tables(tables, r["date"], r["home"], r["away"], nm, topk)["scores"]]
        for r, nm in zip(hold, names_of)
    ]
    runs["v2 只用全局方向分布"] = [
        [s["score"] for s in predict_with_tables(tables, r["date"], r["home"], r["away"], (), topk)["scores"]]
        for r in hold
    ]
    runs["v1 卦格查表（旧版）"] = [predict_v1(v1, r, nm, topk) for r, nm in zip(hold, names_of)]
    runs["恒猜 1-1/1-0/2-1"] = [CONSTANT_TRIO for _ in hold]
    runs["联赛最常见 3 比分"] = [predict_league_top3(tables, nm, topk) for nm in names_of]
    runs["古法直断（体用生克定三比分）"] = [predict_gufa(r) for r in hold]

    out = {"holdout_matches": len(hold), "topk": topk, "models": {}}
    for name, trios in runs.items():
        out["models"][name] = metrics(trios, hold, topk)

    # 市场方向参照：只对比分方向赔率齐全的比赛
    with_odds = [i for i, r in enumerate(hold) if market_hint(r) is not None]
    m_trios = []
    for i in with_odds:
        r = hold[i]
        m_trios.append([s["score"] for s in predict_with_tables(
            tables, r["date"], r["home"], r["away"], names_of[i], topk,
            direction_hint=market_hint(r))["scores"]])
    out["models"]["市场方向 + 历史方向内分布（非玄学参照）"] = metrics(m_trios, [hold[i] for i in with_odds], topk)
    out["market_odds_subset"] = len(with_odds)

    # v2 的方向混淆：断语方向 vs 实际方向（主胜/平/客胜）
    confusion = [[0] * 3 for _ in range(3)]
    hit_by_pred = [0] * 3
    n_by_pred = [0] * 3
    for r, nm, trio in zip(hold, names_of, runs["v2 断语方向模型（现行）"]):
        pred = predict_with_tables(tables, r["date"], r["home"], r["away"], nm, topk)
        pd = {"主胜向": 0, "平向": 1, "客胜向": 2}[pred["direction"]]
        ad = 0 if r["hg"] > r["ag"] else 1 if r["hg"] == r["ag"] else 2
        confusion[pd][ad] += 1
        n_by_pred[pd] += 1
        if f"{r['hg']}-{r['ag']}" in trio[:topk]:
            hit_by_pred[pd] += 1
    out["v2_direction"] = {
        "pred_distribution": [round(x / len(hold), 4) for x in n_by_pred],
        "confusion_pred_x_actual": confusion,
        "hit_by_pred_direction": [
            {"pred": "主胜向", "n": n_by_pred[0], "hit": round(hit_by_pred[0] / n_by_pred[0], 4)},
            {"pred": "平向", "n": n_by_pred[1], "hit": round(hit_by_pred[1] / n_by_pred[1], 4)},
            {"pred": "客胜向", "n": n_by_pred[2], "hit": round(hit_by_pred[2] / n_by_pred[2], 4)},
        ],
    }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="竞彩比分预测回测")
    ap.add_argument("--data", default="data/jc_history.csv.gz", help="fetch_history.py 的输出文件")
    ap.add_argument("--db", help="改用 lottery_lab 的 SQLite（jc_matches 表）")
    ap.add_argument("--holdout-from", default="2025-07-01", help="该日期及之后的比赛作留出集")
    ap.add_argument("--topk", type=int, default=3)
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
