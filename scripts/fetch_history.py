"""竞彩足球历史赛果采集：官方 getUniformMatchResultV1 → 回测用数据文件。

数据与 lottery_lab（https://github.com/ahui-ABC/lottery_lab）同源：jc_matches 表
里的字段（match_id / match_date / 队名用官方中文全名 / result_crs 等）这里都有，
另加 home_goals / away_goals / ht_* / league_abbr 便于比分回测。它采集一整天需要
逐场请求 getFixedBonusV1，本脚本只走按日期翻页的列表接口（每页 100 场），请求量
小两个数量级；限速复用 sporttery.py 的跨进程节流。

用法：
    python scripts/fetch_history.py                       # 2021-01-01 至昨天，写 data/jc_history.csv.gz
    python scripts/fetch_history.py --from 2025-07-01     # 只取一段
    python scripts/fetch_history.py --db lottery.db       # 同时写入 lottery_lab 兼容的 jc_matches 表
    python scripts/fetch_history.py --csv data/foo.csv    # 明文 CSV（不压缩）

输出列（首行表头）：
    match_id, match_date, match_num, league_id, league_name, league_abbr,
    home_team, away_team, home_team_id, away_team_id,
    had_h, had_d, had_a, goal_line, betting_single,
    result_had, result_crs, ht_home, ht_away
只有 sectionsNo999（全场比分）完整、可解析的行才写入；取消/未完赛的自然被过滤。
"""
from __future__ import annotations

import argparse
import csv
import gzip
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sporttery  # noqa: E402

RESULT_URL = sporttery.BASE + "/uniform/football/getUniformMatchResultV1.qry"
PAGE_SIZE = 100                     # 官方上限实测就是 100
DEFAULT_FROM = "2021-01-01"         # 与 lottery_lab 的 DEFAULT_FROM 一致

COLUMNS = [
    "match_id", "match_date", "match_num", "league_id", "league_name", "league_abbr",
    "home_team", "away_team", "home_team_abbr", "away_team_abbr",
    "home_team_id", "away_team_id",
    "had_h", "had_d", "had_a", "goal_line", "betting_single",
    "result_had", "result_crs", "ht_home", "ht_away",
]

# lottery_lab 的 db/schema.sql 里 jc_matches 的建表语句（原样），供 --db 使用
JC_MATCHES_DDL = """CREATE TABLE IF NOT EXISTS jc_matches (
  match_id INTEGER PRIMARY KEY,
  match_date TEXT NOT NULL,
  match_num TEXT,
  league_id INTEGER,
  league_name TEXT,
  home_team TEXT, away_team TEXT,
  home_team_id INTEGER, away_team_id INTEGER,
  had_h REAL, had_d REAL, had_a REAL,
  goal_line TEXT,
  result_had TEXT, result_hhad TEXT, result_crs TEXT,
  result_ttg TEXT, result_hafu TEXT,
  captured_at TEXT)"""


def parse_row(item: dict) -> dict | None:
    """官方一场比赛 → CSV 行；全场比分缺失或非法时返回 None。"""
    ft = (item.get("sectionsNo999") or "").strip()
    parts = ft.split(":")
    if len(parts) != 2:
        return None
    try:
        hg, ag = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    ht_raw = (item.get("sectionsNo1") or "").strip().split(":")
    ht_h = ht_a = ""
    if len(ht_raw) == 2:
        try:
            ht_h, ht_a = int(ht_raw[0]), int(ht_raw[1])
        except ValueError:
            ht_h = ht_a = ""
    odds = sporttery._num(item.get("h")), sporttery._num(item.get("d")), sporttery._num(item.get("a"))
    return {
        "match_id": int(item["matchId"]),
        "match_date": (item.get("matchDate") or "").strip(),
        "match_num": (item.get("matchNumStr") or item.get("matchNum") or "").strip(),
        "league_id": item.get("leagueId") or "",
        "league_name": (item.get("leagueName") or "").strip(),
        "league_abbr": (item.get("leagueNameAbbr") or "").strip(),
        "home_team": (item.get("allHomeTeam") or item.get("homeTeam") or "").strip(),
        "away_team": (item.get("allAwayTeam") or item.get("awayTeam") or "").strip(),
        "home_team_abbr": (item.get("homeTeam") or "").strip(),
        "away_team_abbr": (item.get("awayTeam") or "").strip(),
        "home_team_id": item.get("homeTeamId") or "",
        "away_team_id": item.get("awayTeamId") or "",
        "had_h": odds[0] if odds[0] else "",
        "had_d": odds[1] if odds[1] else "",
        "had_a": odds[2] if odds[2] else "",
        "goal_line": (item.get("goalLine") or "").strip(),
        "betting_single": item.get("bettingSingle") or "",
        "result_had": (item.get("winFlag") or "").strip() or ("H" if hg > ag else "D" if hg == ag else "A"),
        "result_crs": ft,
        "ht_home": ht_h,
        "ht_away": ht_a,
    }


def _month_end(month: str) -> str:
    y, m = map(int, month.split("-"))
    last = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    return last.isoformat()


def fetch_month(cdir: Path, month: str, *, get=sporttery.http_get, sleep=sporttery.time.sleep) -> list[dict]:
    """抓一个月（matchBeginDate/EndDate=整月）的全部页。"""
    rows: list[dict] = []
    page = 1
    while True:
        url = (f"{RESULT_URL}?matchBeginDate={month}-01&matchEndDate={_month_end(month)}"
               f"&leagueId=&pageSize={PAGE_SIZE}&pageNo={page}&isFix=0&matchPage=1&pcOrWap=1")
        value = sporttery.fetch_endpoint(url, cdir, get=get, sleep=sleep).get("value") or {}
        items = value.get("matchResult") or []
        rows += [r for r in (parse_row(i) for i in items) if r]
        pages = int(value.get("pages") or 1)
        if page >= pages or not items:
            return rows
        page += 1


def month_range(start: date, end: date) -> list[str]:
    out = []
    cur = date(start.year, start.month, 1)
    while cur <= end:
        out.append(f"{cur.year:04d}-{cur.month:02d}")
        cur = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)
    return out


def init_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(JC_MATCHES_DDL)
    conn.commit()
    return conn


def upsert_db(conn: sqlite3.Connection, rows: list[dict], captured_at: str) -> None:
    conn.executemany(
        """INSERT INTO jc_matches(match_id, match_date, match_num, league_id, league_name,
               home_team, away_team, home_team_id, away_team_id,
               had_h, had_d, had_a, goal_line, result_had, result_crs, captured_at)
           VALUES(:match_id, :match_date, :match_num, :league_id, :league_name,
               :home_team, :away_team, :home_team_id, :away_team_id,
               :had_h, :had_d, :had_a, :goal_line, :result_had, :result_crs, :captured_at)
           ON CONFLICT(match_id) DO UPDATE SET
               match_date=excluded.match_date, match_num=excluded.match_num,
               league_id=excluded.league_id, league_name=excluded.league_name,
               home_team=excluded.home_team, away_team=excluded.away_team,
               home_team_id=excluded.home_team_id, away_team_id=excluded.away_team_id,
               had_h=excluded.had_h, had_d=excluded.had_d, had_a=excluded.had_a,
               goal_line=excluded.goal_line, result_had=excluded.result_had,
               result_crs=excluded.result_crs, captured_at=excluded.captured_at""",
        [{**r,
          "had_h": r["had_h"] or None, "had_d": r["had_d"] or None, "had_a": r["had_a"] or None,
          "league_id": r["league_id"] or None,
          "home_team_id": r["home_team_id"] or None, "away_team_id": r["away_team_id"] or None,
          "captured_at": captured_at} for r in rows],
    )
    conn.commit()


def main() -> int:
    ap = argparse.ArgumentParser(description="采集竞彩足球历史赛果（官方接口，限速）")
    ap.add_argument("--from", dest="start", default=DEFAULT_FROM, help="起始日 YYYY-MM-DD（默认 2021-01-01）")
    ap.add_argument("--to", dest="end", help="结束日 YYYY-MM-DD（默认昨天）")
    ap.add_argument("--out", default="data/jc_history.csv.gz", help="输出文件（.gz 后缀自动 gzip）")
    ap.add_argument("--db", help="同时写入该 SQLite 的 jc_matches 表（lottery_lab 兼容）")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    end = date.fromisoformat(args.end) if args.end else date.today() - timedelta(days=1)
    start = date.fromisoformat(args.start)
    if start > end:
        print(f"起始日 {start} 晚于结束日 {end}", file=sys.stderr)
        return 2

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if out_path.suffix == ".gz" else open
    cdir = sporttery.cache_dir()
    conn = init_db(args.db) if args.db else None
    captured_at = sporttery.datetime.now().isoformat(timespec="seconds")

    total = 0
    months = month_range(start, end)
    with opener(out_path, "wt", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        for month in months:
            rows = fetch_month(cdir, month)
            writer.writerows(rows)
            fh.flush()
            total += len(rows)
            print(f"{month}: {len(rows)} 场（累计 {total}）", file=sys.stderr)
            if conn and rows:
                upsert_db(conn, rows, captured_at)
    if conn:
        conn.close()
    print(f"完成：{total} 场 → {out_path}" + (f"，库 {args.db}" if args.db else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
