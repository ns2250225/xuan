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
    return "、".join(s["score"] + ("（退守）" if s.get("role") == "退守" else "") for s in pred["scores"])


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
    if k == bt.get("topk"):
        const = bt.get("baselines", {}).get("恒猜 1-1/1-0/2-1")
        lines = [
            f"- 本模型在 {bt['holdout_from']} 之后 {bt['holdout_matches']} 场留出比赛上的"
            f"三比分命中率约为 **{_pct(bt['hit'])}**"
            + (f"，“每场都猜 1-1/1-0/2-1”是 {_pct(const)}" if const is not None else "") + "；",
            f"- 多样性：留出期共给出 {bt['distinct_trios']} 种不同的三比分组合，最高频的组合占 "
            f"{bt['modal_share']:.0%}——断语方向不同，比分就不同，不再是旧版“每场都给同样三个比分”。",
        ]
        out += lines
        out.append("- 体用生克只是把比赛分成三个方向、再配各方向的历史常见比分，回测没有显示预测能力，请把断语当作娱乐。")
    else:
        out.append(f"- 回测只验证过每场 {bt['topk']} 个比分的用法；本次每场 {k} 个比分，命中率未单独回测。")
    out.append("- 比分指 90 分钟含补时的赛果，不含加时和点球。理性购彩，量力而行。")

    if not ms:
        out += ["", "## 比赛", "", "当前没有符合条件的在售比赛。"]
        return "\n".join(out)

    n_dirs = len({m["prediction"]["direction"] for m in ms})
    n_trios = len({frozenset(s["score"] for s in m["prediction"]["scores"]) for m in ms})
    out += ["", "## 汇总", "", f"本期 {len(ms)} 场共 {n_dirs} 种断语方向、{n_trios} 种比分组合。",
            "", f"| 编号 | 赛事 | 开赛 | 主队 vs 客队 | 断语 | 预测比分（{k} 个） | 官方比分奖金最低三项 |",
            "|---|---|---|---|---|---|---|"]
    for m in ms:
        market = "、".join(x["score"] for x in m["market_top"]) or "—"
        out.append(f"| {m['num']} | {m['league']} | {_kick(m['kickoff'])} | {m['home']} vs {m['away']} | "
                   f"{m['prediction']['direction']} | **{_scores(m['prediction'])}** | {market} |")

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
            f"- **断语**：{p['direction']}——{p['reason'].split('，')[0]}",
            "- **预测比分**：" + "，".join(f"{s['score']}（{_pct(s['prob'])}）" for s in p["scores"]),
        ]
        if p["league"]:
            out.append(f"- 依据：{p['league']}同方向历史 {p['dir_matches']} 场的比分分布"
                       f"（联赛共 {p['league_matches']} 场）；末位为全局最稳比分作退守")
        else:
            out.append(f"- 依据：赛事“{m['league']}”不在历史库，用全局同方向历史 {p['dir_matches']} 场的比分分布")
        if m["market_top"]:
            out.append("- 官方比分奖金最低三项（市场参考，未回测）：" + "，".join(f"{x['score']}（{x['odds']:.2f}）" for x in m["market_top"]))

    out += [
        "",
        "## 方法与局限",
        "",
        "- 断语：主队为体，与客队（用）的体用生克定方向——比和断平，用生体/体克用断主胜，体生用/用克体断客胜；"
        "比分取同联赛同方向的历史最常见比分（向全局收缩），另配一手全局最稳比分作退守。",
        f"- 历史库：{hist['matches']} 场（{hist['first']} 至 {hist['last']}），覆盖 {len(hist['leagues'])} 项赛事，"
        "队名为官方中文名，与线上排盘同源（采集脚本 scripts/fetch_history.py，lottery_lab 同源数据）。",
        f"- 回测：{bt['holdout_from']} 之后 {bt['holdout_matches']} 场留出比赛，命中率 {_pct(bt['hit'])}，"
        f"{bt['distinct_trios']} 种比分组合；基线与细节见 references/backtest.md。",
        "- 体用生克断方向在回测中没有可测量的预测能力；本技能是玄学娱乐，不构成购彩建议。",
        "- 官方比分奖金最低三项只是把官方数据原样排序，供对照，不是本模型的输出。",
    ]
    return "\n".join(out)
