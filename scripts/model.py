"""查表模型：排盘得到主队卦格，按卦格的历史比分分布（向联赛、全局分布收缩）给出前 k 个比分。"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from xuanxue import paipan

DATA = Path(__file__).resolve().parent.parent / "data"


class Model:
    def __init__(self, model_path: Path | None = None, alias_path: Path | None = None):
        self.m = json.loads((model_path or DATA / "model.json").read_text(encoding="utf-8"))
        aliases = json.loads((alias_path or DATA / "league_aliases.json").read_text(encoding="utf-8"))
        self.league_of = {a: name for name, names in aliases.items() if not name.startswith("_") for a in [name, *names]}
        v = self.m["variant"]
        self.feats, self.shrink, self.prior_k, self.maxg = v["feats"], v["m"], v["prior_k"], v["max_goals"]
        self.n_scores = (self.maxg + 1) ** 2          # 最后一类“其他比分”不参与预测
        g = self.m["global"]
        self.g = [(c + 1.0) / (sum(g) + len(g)) for c in g]

    def resolve_league(self, *names: str) -> str | None:
        for n in names:
            hit = self.league_of.get((n or "").strip())
            if hit in self.m["leagues"]:
                return hit
        return None

    def predict(self, day: date, home: str, away: str, league_names: tuple[str, ...] = (), k: int = 3) -> dict:
        pan = paipan(day, home, away)
        cell = "|".join(str(pan["feats"][f]) for f in self.feats)
        league = self.resolve_league(*league_names)
        if league:
            lc = self.m["leagues"][league]
            n_l = sum(lc)
            prior = [(c + self.prior_k * g) / (n_l + self.prior_k) for c, g in zip(lc, self.g)]
            counts = self.m["cells"].get(f"{league}|{cell}")
        else:
            n_l, prior = 0, self.g
            counts = self.m["cells_all_leagues"].get(cell)
        counts = counts or [0] * len(self.g)
        n_c = sum(counts)
        prob = [(c + self.shrink * p) / (n_c + self.shrink) for c, p in zip(counts, prior)]
        order = sorted(range(self.n_scores), key=lambda i: -prob[i])[:k]
        return {
            "scores": [{"score": f"{i // (self.maxg + 1)}-{i % (self.maxg + 1)}", "prob": prob[i]} for i in order],
            "league": league, "cell_matches": n_c, "league_matches": n_l, "paipan": pan["text"],
        }
