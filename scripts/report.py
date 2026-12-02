"""把预测结果渲染成 Markdown 分析报告。"""
from __future__ import annotations

from datetime import datetime

WEEK = "一二三四五六日"


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _kick(iso: str) -> str:
    t = datetime.fromisoformat(iso)
    return f"{t:%m-%d} 周{WEEK[t.weekday()]} {t:%H:%M}"


def _spf(o: dict | None) -> str:
    return f"{o['h']:.2f} / {o['d']:.2f} / {o['a']:.2f}" if o else "未开售"


def _scores(pred: dict) -> str:
    return "、".join(s["score"] for s in pred["scores"])


def render_markdown(r: dict) -> str:
    bt, hist, k = r["model"]["backtest"], r["model"]["history"], r["topk"]
    ms = r["matches"]
    out = [
        "# 竞彩足球玄学比分分析报告",
        "",
        f"- 生成时间：{r['generated_at'][:19].replace('T', ' ')}（北京时间）",
        f"- 数据来源：中国体育彩票竞彩网官方接口，取数时间 {r['fetched_at'][:19].replace('T', ' ')}"
        + ("（**缓存数据，固定奖金可能已变化**）" if r["stale"] else ""),
        f"- 比赛场数：{len(ms)}，每场预测 {k} 个比分",
    ]
    for note in r["notes"]:
        out.append(f"- 注意：{note}")
    out += ["", "## 先看这个", ""]
    if k == bt["topk"]:
        base_name, base = next(iter(bt["baselines_holdout"].items()))
        out += [
            f"- 本模型按现在的用法（官方中文队名起卦）在 {bt['holdout_from']} 之后 {bt['holdout_matches']} 场留出比赛上的"
            f"三比分命中率约为 **{_pct(bt['holdout_hit_deployed'])}**；",
            f"- 对照：“{base_name}”的命中率是 {_pct(base)}。排盘没有带来可测量的提升，请把断语当作娱乐。",
        ]
    else:
        out.append(f"- 回测只验证过每场 {bt['topk']} 个比分的用法；本次每场 {k} 个比分，命中率未单独回测。")
    out.append("- 比分指 90 分钟含补时的赛果，不含加时和点球。理性购彩，量力而行。")

    if not ms:
        out += ["", "## 比赛", "", "当前没有符合条件的在售比赛。"]
        return "\n".join(out)

    out += ["", "## 汇总", "", f"| 编号 | 赛事 | 开赛 | 主队 vs 客队 | 预测比分（{k} 个） | 官方比分奖金最低三项 |", "|---|---|---|---|---|---|"]
    for m in ms:
        market = "、".join(x["score"] for x in m["market_top"]) or "—"
        out.append(f"| {m['num']} | {m['league']} | {_kick(m['kickoff'])} | {m['home']} vs {m['away']} | "
                   f"**{_scores(m['prediction'])}** | {market} |")

    out += ["", "## 逐场分析"]
    for m in ms:
        p, pan = m["prediction"], m["prediction"]["paipan"]
        rank = " ".join(x for x in (m["home_rank"], m["away_rank"]) if x)
        out += [
            "",
            f"### {m['num']} {m['league']}：{m['home']} vs {m['away']}",
            "",
            f"- 开赛：{_kick(m['kickoff'])}（北京时间）" + (f"；排名 {rank}" if rank else ""),
            f"- 官方固定奖金（胜/平/负）：{_spf(m['had'])}"
            + (f"；让球（{m['handicap']:+d}）：{_spf(m['hhad'])}" if m["handicap"] is not None else "")
            + (f"；更新于 {m['odds_updated']}" if m["odds_updated"] else ""),
            f"- 排盘：{pan['日柱']}，{pan['月令']}，{pan['月相']}，{pan['七曜']}",
            f"- 主队 {m['home']}：{pan['主队']}",
            f"- 客队 {m['away']}：{pan['客队']}",
            f"- 卦象：{pan['本卦']}；变卦{pan['变卦']}；体用{pan['体用']}",
            "- **预测比分**：" + "，".join(f"{s['score']}（{_pct(s['prob'])}）" for s in p["scores"]),
        ]
        if p["league"] and not p["cell_matches"]:
            out.append(f"- 依据：该卦格在本联赛没有历史比赛，断语等同于本联赛最常见的比分（联赛历史 {p['league_matches']} 场）")
        elif p["league"]:
            out.append(f"- 依据：同联赛同卦格历史 {p['cell_matches']} 场，该联赛历史 {p['league_matches']} 场")
        else:
            out.append(f"- 依据：赛事“{m['league']}”不在历史库，改用跨联赛同卦格历史 {p['cell_matches']} 场和全局比分分布")
        if m["market_top"]:
            out.append("- 官方比分奖金最低三项（市场参考，未回测）：" + "，".join(f"{x['score']}（{x['odds']:.2f}）" for x in m["market_top"]))

    out += [
        "",
        "## 方法与局限",
        "",
        f"- 起卦：主队名数取上卦、客队名数取下卦（梅花易数）；断语用主队卦五行与洛书数所在卦格的历史比分分布，"
        f"向联赛分布和全局分布收缩后取概率最高的 {k} 个比分。",
        f"- 历史库：{hist['matches']} 场（{hist['first']} 至 {hist['last']}），覆盖 {len(hist['leagues'])} 项赛事。",
        f"- 回测：流派在 {bt['selection_period'][0]} 至 {bt['selection_period'][1]} 的滚动命中率上从 {bt['variants_searched']} 个候选中选出，"
        f"留出集命中率 {_pct(bt['holdout_hit'])}（队名数与历史一致时）/ {_pct(bt['holdout_hit_deployed'])}（线上用法）。",
        "- 官方比分奖金最低三项只是把官方数据原样排序，供对照，不是本模型的输出。",
    ]
    return "\n".join(out)
