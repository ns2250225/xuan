"""查表模型 v2：体用生克断方向，方向内的历史比分分布（联赛收缩到全局）给比分。

断语结构（古法框架 + 历史分布定比分）：
1. 体用生克断方向：主队为体。比和→平向；用生体/体克用→主胜向；体生用/用克体→客胜向。
   这是排盘参与断语的部分——不是拟合出来的，而是梅花易数「体用定吉凶」的古法。
2. 方向内定比分：方向表是**按实际赛果方向**统计的比分分布（主胜场的 1-0/2-1/2-0…、
   平局的 1-1/0-0…、客胜场的 0-1/1-2/0-2…）。断出方向后，取该联赛该方向的历史比分分布
   （按 m_league 向全局同方向分布收缩）的前 k-1 个比分；最后一手取「全局最可能且未入选」
   的比分作退守（见 references/backtest.md）。
3. 联赛不在历史库时：直接用全局方向分布 + 全局比分分布。

历史库由 scripts/fetch_history.py 采集（官方接口，lottery_lab 同源），队名即线上用的
官方中文名，因此线上排盘和历史库排盘一致，不存在旧版英文名→中文名的卦格错位。
"""
from __future__ import annotations

import csv
import gzip
import json
from datetime import date
from pathlib import Path

from xuanxue import paipan

DATA = Path(__file__).resolve().parent.parent / "data"

MAX_GOALS = 5                     # 逐比分统计到 5 球；6 球及以上归入“其他”
N_SCORES = (MAX_GOALS + 1) ** 2   # 37；最后一格是“其他”，不参与预测
OTHER = N_SCORES - 1

# 体用生克 → 方向（0 主胜向 / 1 平向 / 2 客胜向）。主队为体：比和即均势断平。
TIYONG_DIR = {0: 1, 1: 0, 2: 2, 3: 0, 4: 2}
DIR_NAMES = ["主胜向", "平向", "客胜向"]
DIR_REASONS = {
    0: "体用比和，两不相克",
    1: "用生体，客队生主队",
    2: "体生用，主队泄气于客",
    3: "体克用，主队克客得势",
    4: "用克体，主队受克",
}


def score_index(hg: int, ag: int) -> int:
    """比分 → 统计格下标；越界（6 球及以上）进“其他”。"""
    if 0 <= hg <= MAX_GOALS and 0 <= ag <= MAX_GOALS:
        return hg * (MAX_GOALS + 1) + ag
    return OTHER


def score_of(index: int) -> str:
    return f"{index // (MAX_GOALS + 1)}-{index % (MAX_GOALS + 1)}"


def load_rows(path: str | Path) -> list[dict]:
    """读 fetch_history.py 产出的 CSV（.gz 或明文）为回测/建表用的行。

    排盘用官方**简称**（与线上 normalize() 的取名顺序一致），缺简称时退回全名。
    """
    rows: list[dict] = []
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            if not r.get("result_crs") or ":" not in r["result_crs"]:
                continue
            try:
                hg, ag = (int(x) for x in r["result_crs"].split(":"))
                day = date.fromisoformat(r["match_date"])
            except (ValueError, AttributeError):
                continue
            rows.append({
                "match_id": int(r["match_id"]),
                "date": day,
                "league": (r["league_name"] or "").strip(),
                "abbr": (r["league_abbr"] or "").strip(),
                "home": (r.get("home_team_abbr") or r["home_team"] or "").strip(),
                "away": (r.get("away_team_abbr") or r["away_team"] or "").strip(),
                "hg": hg, "ag": ag,
                "odds": (float(r["had_h"]), float(r["had_d"]), float(r["had_a"]))
                if r["had_h"] and r["had_d"] and r["had_a"] else None,
            })
    return rows


def _blend(counts: list[int], prior: list[float], m: float) -> list[float]:
    """counts + m*prior 归一（先验是分布，收缩强度 m 相当于 m 场先验比赛）。"""
    n = sum(counts)
    return [(c + m * p) / (n + m) for c, p in zip(counts, prior)]


def _norm(counts: list[int]) -> list[float]:
    s = sum(counts) or 1
    return [c / s for c in counts]


def _outcome_dir(hg: int, ag: int) -> int:
    """赛果方向：0 主胜 / 1 平 / 2 客胜。"""
    return 0 if hg > ag else 1 if hg == ag else 2


def build_tables(rows: list[dict], *, m_league: float = 120, m_score: float = 300) -> dict:
    """从历史行建表：全局 + 各联赛的比分分布，以及**按实际赛果方向**分开的比分分布。

    dir_scores[d] 是「该方向赛果的比分分布」（主胜场的 1-0/2-1/2-0…、平局的 1-1/0-0…），
    预测时由体用生克选出方向，再从对应方向的实际比分分布里取比分——方向由排盘定，
    分布由真实赛果统计，两者分开。
    """
    glob = {"n": 0, "scores": [0] * N_SCORES, "dir_n": [0, 0, 0], "dir_scores": [[0] * N_SCORES for _ in range(3)]}
    leagues: dict[str, dict] = {}
    for r in rows:
        idx = score_index(r["hg"], r["ag"])
        d = _outcome_dir(r["hg"], r["ag"])
        glob["n"] += 1
        glob["scores"][idx] += 1
        glob["dir_n"][d] += 1
        glob["dir_scores"][d][idx] += 1
        name = r["league"] or "其他赛事"
        lg = leagues.setdefault(name, {"abbr": set(), "n": 0, "scores": [0] * N_SCORES,
                                       "dir_n": [0, 0, 0], "dir_scores": [[0] * N_SCORES for _ in range(3)]})
        if r["abbr"] and r["abbr"] != name:
            lg["abbr"].add(r["abbr"])
        lg["n"] += 1
        lg["scores"][idx] += 1
        lg["dir_n"][d] += 1
        lg["dir_scores"][d][idx] += 1
    tables = {
        "max_goals": MAX_GOALS, "m_league": m_league, "m_score": m_score,
        "global": glob,
        "leagues": {name: {**v, "abbr": sorted(v["abbr"])} for name, v in leagues.items()},
    }
    return tables


def predict_with_tables(tables: dict, day: date, home: str, away: str,
                        league_names: tuple[str, ...] = (), k: int = 3,
                        direction_hint: int | None = None) -> dict:
    """对一场比赛给 k 个比分。direction_hint 非 None 时以它代替体用断的方向（对照实验用）。"""
    pan = paipan(day, home, away)
    d = TIYONG_DIR[pan["feats"]["tiyong"]] if direction_hint is None else direction_hint
    if direction_hint is None:
        reason = DIR_REASONS[pan["feats"]["tiyong"]] + "，取该方向历史最常见的比分"
    else:
        reason = "方向来自官方胜平负赔率最低项（--market-hint），不是玄学断语"
    m_league, m_score = tables["m_league"], tables["m_score"]
    g, lgs = tables["global"], tables["leagues"]

    league = None
    if league_names:
        wanted = {(n or "").strip() for n in league_names if n}
        for name, v in lgs.items():
            if name in wanted or wanted.intersection(v["abbr"]):
                league = name
                break

    if league:
        lg = lgs[league]
        dir_prior = _norm(g["dir_scores"][d])
        dir_dist = _blend(lg["dir_scores"][d], dir_prior, m_league)
        full_dist = _blend(lg["scores"], _norm(g["scores"]), m_score)
        dir_n, league_n = lg["dir_n"][d], lg["n"]
    else:
        dir_dist = _norm(g["dir_scores"][d])
        full_dist = _norm(g["scores"])
        dir_n, league_n = g["dir_n"][d], 0  # 未收录赛事：没有“联赛”，全局方向历史见 dir_matches

    # 方向内前 k-1 个比分（不含“其他”格）；k≥2 时另配一手全局最稳比分作退守
    n_dir = max(k - 1, 1)
    dir_order = sorted(range(OTHER), key=lambda i: -dir_dist[i])[:n_dir]
    picked = set(dir_order)
    picks = [{"score": score_of(i), "prob": dir_dist[i], "role": "断语"} for i in dir_order]
    if k >= 2:
        anchor = min((i for i in range(OTHER) if i not in picked), key=lambda i: -full_dist[i])
        picks.append({"score": score_of(anchor), "prob": full_dist[anchor], "role": "退守"})
    picks.sort(key=lambda s: -s["prob"])
    return {
        "scores": picks[:k],
        "direction": DIR_NAMES[d],
        "reason": reason,
        "league": league, "dir_matches": dir_n, "league_matches": league_n,
        "paipan": pan["text"],
    }


class Model:
    """线上用：加载 data/model.json（v2 结构）并预测。"""

    def __init__(self, model_path: Path | None = None):
        self.m = json.loads((model_path or DATA / "model.json").read_text(encoding="utf-8"))
        if self.m.get("schema") != 2:
            raise ValueError("model.json 不是 v2 结构，请用 scripts/build_model.py 重新生成")

    def resolve_league(self, *names: str) -> str | None:
        wanted = {(n or "").strip() for n in names if n}
        for name, v in self.m["leagues"].items():
            if name in wanted or wanted.intersection(v["abbr"]):
                return name
        return None

    def predict(self, day: date, home: str, away: str,
                league_names: tuple[str, ...] = (), k: int = 3,
                direction_hint: int | None = None) -> dict:
        return predict_with_tables(self.m, day, home, away, league_names, k, direction_hint)
