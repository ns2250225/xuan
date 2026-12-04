"""竞彩足球玄学比分预测：取官方在售比赛 → 排盘 → 分级断语给每场 4 个比分 → 输出分析报告。

用法（在任意目录运行，只需要 Python 3.9+，无第三方依赖）：
    python predict.py                         # 全部在售比赛，Markdown 报告输出到终端
    python predict.py --out report.md         # 同时写入文件
    python predict.py --date 2026-12-03       # 只看某个竞彩销售日
    python predict.py --league 英超 --match 周四002
    python predict.py --direction-mode guaxiang   # 纯卦象方向（默认 auto＝赔率分明随市场）
    python predict.py --format json           # 给程序或其他 agent 读取
    python predict.py --from-file saved.json  # 用浏览器另存的官方 JSON（接口被拦截时）

退出码：0 成功；2 没有符合条件的比赛；3 官方接口被拦截或不可用；4 官方接口字段结构已变。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sporttery  # noqa: E402
from model import Model  # noqa: E402
from report import render_markdown  # noqa: E402


def market_top(crs: dict[str, float], k: int) -> list[dict]:
    """官方比分固定奖金最低的 k 项（奖金越低表示官方认为越可能）。"""
    return [{"score": s, "odds": o} for s, o in sorted(crs.items(), key=lambda kv: kv[1])[:k]]


def build(args: argparse.Namespace) -> dict:
    data = sporttery.load_matches(from_file=args.from_file, ttl=args.cache_ttl, refresh=args.refresh)
    if args.dump_raw:
        Path(args.dump_raw).write_text(json.dumps(data["raw"], ensure_ascii=False, indent=1), encoding="utf-8")
    now = datetime.now(sporttery.CST)
    model = Model()
    rows, started = [], 0
    for m in data["matches"]:
        kickoff = datetime.fromisoformat(m["kickoff"])
        if kickoff <= now and not args.include_started:
            started += 1
            continue
        if args.date and m["business_date"] != args.date:
            continue
        if args.league and args.league not in (m["league"], m["league_full"]):
            continue
        if args.match and args.match not in (m["num"], m["match_id"]):
            continue
        had = m["had"]
        odds = (had["h"], had["d"], had["a"]) if had else None
        pred = model.predict(kickoff.date(), m["home"], m["away"], (m["league"], m["league_full"]),
                             args.topk, odds=odds, mode=args.direction_mode)
        rows.append({**m, "prediction": pred, "market_top": market_top(m["crs"], args.topk)})
    if args.limit:
        rows = rows[: args.limit]
    notes = list(data["notes"])
    if started:
        notes.append(f"{started} 场比赛已过开赛时间，未列入（--include-started 可保留）")
    if args.direction_mode != "auto":
        notes.append(f"断语方向模式：{args.direction_mode}（默认 auto＝赔率强弱分明随市场、势均力敌随卦象）")
    return {
        "generated_at": now.isoformat(timespec="seconds"), "source": data["source"], "fetched_at": data["fetched_at"],
        "stale": data["stale"], "notes": notes, "topk": args.topk, "matches": rows,
        "model": {"variant": model.m["variant"], "history": model.m["history"], "backtest": model.m["backtest"]},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="竞彩足球玄学比分预测（分级断语，每场 4 个比分）")
    ap.add_argument("--date", help="只看该竞彩销售日 YYYY-MM-DD")
    ap.add_argument("--league", help="只看该赛事，如 英超")
    ap.add_argument("--match", help="只看该场，如 周四002 或官方 matchId")
    ap.add_argument("--limit", type=int, help="最多输出多少场")
    ap.add_argument("--topk", type=int, default=4, choices=range(1, 6), help="每场预测几个比分（默认 4）")
    ap.add_argument("--format", choices=("md", "json"), default="md")
    ap.add_argument("--out", help="把报告写入该文件")
    ap.add_argument("--from-file", help="不联网，读取已保存的官方接口 JSON")
    ap.add_argument("--refresh", action="store_true", help="忽略缓存，重新请求官方接口")
    ap.add_argument("--cache-ttl", type=float, default=600, help="缓存有效期（秒，默认 600）")
    ap.add_argument("--include-started", action="store_true", help="保留已过开赛时间的比赛")
    ap.add_argument("--direction-mode", choices=("auto", "guaxiang", "market"), default="auto",
                    help="方向来源：auto＝赔率强弱分明随市场、势均力敌随卦象（默认）；"
                         "guaxiang＝纯卦象；market＝一律随赔率")
    ap.add_argument("--dump-raw", help="把官方接口原始响应保存到该文件")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    try:
        result = build(args)
    except sporttery.SchemaChanged as err:
        print(f"官方接口字段结构已变化，无法解析：{err}", file=sys.stderr)
        return 4
    except sporttery.SportteryError as err:
        print(f"无法取得官方比赛数据：{err}", file=sys.stderr)
        return 3
    except (OSError, ValueError) as err:
        print(f"读取数据失败：{err}", file=sys.stderr)
        return 3

    text = json.dumps(result, ensure_ascii=False, indent=2) if args.format == "json" else render_markdown(result)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if result["matches"] else 2


if __name__ == "__main__":
    sys.exit(main())
