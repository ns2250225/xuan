"""离线测试：python -m unittest discover -s tests（在 skill 根目录运行，不访问网络）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import sporttery  # noqa: E402
from model import Model  # noqa: E402
from report import render_markdown  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "calculator_2026-12-03.json"
BLOCK_PAGE = b"<!doctype html><html lang=zh-CN><meta charset=UTF-8><title></title></html>"


def ok_body(payload: dict) -> tuple:
    return 200, "application/json;charset=UTF-8", json.dumps(payload).encode(), {}


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.payload = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_real_response(self):
        matches, notes = sporttery.parse_payload(self.payload)
        self.assertEqual(len(matches), 2)
        m = next(x for x in matches if x["num"] == "周四002")
        self.assertEqual((m["home"], m["away"], m["league"]), ("热刺", "富勒姆", "英超"))
        self.assertEqual(m["kickoff"], "2026-12-04T04:00:00+08:00")
        self.assertEqual(m["business_date"], "2026-12-03")
        self.assertEqual(m["had"], {"h": 1.62, "d": 3.6, "a": 4.1})
        self.assertEqual(m["handicap"], -1)
        self.assertEqual(m["crs"]["0-0"], 13.0)
        self.assertEqual(len(m["crs"]), 28)          # 不含“胜其他/平其他/负其他”
        self.assertEqual(notes, [])

    def test_field_variants(self):
        """赛程列表接口的形状：奖金在 oddsList、时间是 HH:MM、没有 businessDate 外层。"""
        payload = {"success": True, "errorCode": "0", "value": {"matchInfoList": [{"subMatchList": [{
            "matchId": 1, "matchNum": 3002, "matchWeek": "周三", "matchNumDate": "261202",
            "leagueAllName": "德国杯", "homeTeamAllName": "勒沃库森", "awayTeamAllName": "莱比锡红牛",
            "matchDate": "2026-12-03", "matchTime": "01:00",
            "oddsList": [{"poolCode": "HAD", "h": "2.10", "d": "3.40", "a": "2.90"},
                         {"poolCode": "HHAD", "goalLine": "+1", "h": "1.30", "d": "4.50", "a": "6.50"}]}]}]}}
        matches, notes = sporttery.parse_payload(payload)
        m = matches[0]
        self.assertEqual((m["num"], m["business_date"], m["league"]), ("周三002", "2026-12-02", "德国杯"))
        self.assertEqual((m["had"]["h"], m["handicap"], m["kickoff"]), (2.1, 1, "2026-12-03T01:00:00+08:00"))
        self.assertTrue(any("比分固定奖金" in n for n in notes))

    def test_restructured_response_is_still_found(self):
        payload = {"success": True, "errorCode": "0", "value": {"days": [{"list": [{
            "homeTeamName": "甲", "awayTeamName": "乙", "matchDate": "2026-12-05", "matchTime": "20:00:00"}]}]}}
        matches, _ = sporttery.parse_payload(payload)
        self.assertEqual((matches[0]["home"], matches[0]["away"]), ("甲", "乙"))

    def test_schema_change_is_reported(self):
        with self.assertRaises(sporttery.SchemaChanged) as ctx:
            sporttery.parse_payload({"success": True, "errorCode": "0", "value": {"matchInfoList": [{"subMatchList": [
                {"homeTeamAbbName": "甲", "awayTeamAbbName": "乙", "kickoffAt": 1796300000}]}]}})
        self.assertIn("kickoffAt", str(ctx.exception))
        with self.assertRaises(sporttery.SchemaChanged):
            sporttery.parse_payload({"success": True, "errorCode": "0", "value": {"somethingElse": 1}})

    def test_empty_and_error(self):
        self.assertEqual(sporttery.parse_payload({"success": True, "errorCode": "0", "emptyFlag": True, "value": {}})[0], [])
        with self.assertRaises(sporttery.SportteryError):
            sporttery.parse_payload({"success": False, "errorCode": "9999", "errorMessage": "系统繁忙"})


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["ZUCAI_CACHE_DIR"] = self.tmp.name
        self.payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.sleeps: list[float] = []

    def tearDown(self):
        os.environ.pop("ZUCAI_CACHE_DIR", None)
        self.tmp.cleanup()

    def run_with(self, responses, **kw):
        calls = []

        def get(url):
            calls.append(url)
            item = responses[min(len(calls) - 1, len(responses) - 1)]
            if isinstance(item, Exception):
                raise item
            return item

        try:
            return sporttery.load_matches(get=get, sleep=self.sleeps.append, **kw), calls
        except sporttery.SportteryError as err:
            return err, calls

    def test_blocked_once_then_ok(self):
        result, calls = self.run_with([(567, "text/html; charset=UTF-8", BLOCK_PAGE, {}), ok_body(self.payload)])
        self.assertEqual(len(result["matches"]), 2)
        self.assertEqual(len(calls), 2)
        self.assertTrue(any(s >= sporttery.BLOCK_COOLDOWN for s in self.sleeps))

    def test_blocked_twice_stops_without_trying_other_endpoints(self):
        result, calls = self.run_with([(567, "text/html", BLOCK_PAGE, {})])
        self.assertIsInstance(result, sporttery.Blocked)
        self.assertEqual(len(calls), 2)
        self.assertIn("--from-file", str(result))

    def test_html_with_200_counts_as_blocked(self):
        self.assertTrue(sporttery.looks_blocked(200, "application/json", BLOCK_PAGE))
        self.assertFalse(sporttery.looks_blocked(200, "application/json;charset=UTF-8", b'{"success":true}'))

    def test_rate_limited_then_ok(self):
        result, calls = self.run_with([(429, "application/json", b"{}", {"retry-after": "7"}), ok_body(self.payload)])
        self.assertEqual(len(result["matches"]), 2)
        self.assertTrue(any(7 <= s < 9 for s in self.sleeps))

    def test_endpoint_fallback_on_404_and_schema_change(self):
        result, calls = self.run_with([(404, "text/plain", b"", {}),
                                       ok_body({"success": True, "errorCode": "0", "value": {"renamed": []}}),
                                       ok_body(self.payload)])
        self.assertEqual(len(result["matches"]), 2)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len({c.split("?")[0] for c in calls}), 3)
        self.assertTrue(any("备用接口" in n for n in result["notes"]))
        self.assertTrue((Path(self.tmp.name) / "unparsed_jc-calculator.json").exists())

    def test_cache_hit_and_stale_fallback(self):
        first, calls = self.run_with([ok_body(self.payload)])
        self.assertEqual(len(calls), 1)
        again, calls = self.run_with([(567, "text/html", BLOCK_PAGE, {})])
        self.assertEqual((len(calls), again["stale"]), (0, False))            # 缓存有效期内不发请求
        stale, calls = self.run_with([(567, "text/html", BLOCK_PAGE, {})], refresh=True)
        self.assertTrue(stale["stale"])
        self.assertTrue(any("缓存" in n for n in stale["notes"]))

    def test_network_down_stops_after_retries(self):
        result, calls = self.run_with([OSError("connection refused")])
        self.assertIsInstance(result, sporttery.NetworkDown)
        self.assertEqual(len(calls), 1 + len(sporttery.BACKOFF))


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.model = Model()

    def test_direction_rule_is_deterministic(self):
        """纯卦象模式：名数 A=1→乾(金)，B=2→兑(金) 比和平向；D=4→震(木) 体克用主胜向；F=6→坎(水) 体生用客胜向。"""
        for mode in ("guaxiang", "auto"):
            self.assertEqual(self.model.predict(date(2026, 12, 5), "A", "B", mode=mode)["direction"], "平向")
            self.assertEqual(self.model.predict(date(2026, 12, 5), "A", "D", mode=mode)["direction"], "主胜向")
            self.assertEqual(self.model.predict(date(2026, 12, 5), "A", "F", mode=mode)["direction"], "客胜向")

    def test_fusion_market_when_clear_favorite(self):
        """auto 模式：赔率强弱分明（最低/次低 ≤ 0.7）时方向随市场，且理由里写明；接近时随卦象。"""
        p = self.model.predict(date(2026, 12, 5), "A", "B", odds=(1.5, 3.6, 6.0))
        self.assertEqual((p["direction"], p["direction_source"]), ("主胜向", "market"))
        self.assertIn("强弱分明", p["reason"])
        q = self.model.predict(date(2026, 12, 5), "A", "B", odds=(2.5, 2.9, 3.3))
        self.assertEqual((q["direction"], q["direction_source"]), ("平向", "guaxiang"))
        self.assertIn("接近", q["reason"])
        # mode=guaxiang 时赔率再分明也不随市场
        r = self.model.predict(date(2026, 12, 5), "A", "B", odds=(1.5, 3.6, 6.0), mode="guaxiang")
        self.assertEqual((r["direction"], r["direction_source"]), ("平向", "guaxiang"))
        # mode=market 一律随市场
        s = self.model.predict(date(2026, 12, 5), "A", "B", odds=(1.5, 3.6, 6.0), mode="market")
        self.assertEqual((s["direction"], s["direction_source"]), ("主胜向", "market"))
        # 平局赔率最低时市场断平向
        t = self.model.predict(date(2026, 12, 5), "A", "B", odds=(3.4, 2.8, 3.2), mode="market")
        self.assertEqual(t["direction"], "平向")

    def test_scores_structure(self):
        p = self.model.predict(date(2026, 12, 5), "热刺", "富勒姆", ("英超", "英格兰超级联赛"),
                               odds=(1.62, 3.6, 4.1))
        self.assertEqual(p["league"], "英格兰超级联赛")
        self.assertEqual(len(p["scores"]), 4)               # 默认 k=4
        self.assertEqual(len({s["score"] for s in p["scores"]}), 4)  # 无重复
        for s in p["scores"]:
            self.assertGreater(s["prob"], 0)
            self.assertIn(s.get("role"), ("断语", "退守"))
        self.assertGreater(p["dir_matches"], 0)
        self.assertGreater(p["league_matches"], 0)

    def test_never_constant_trio(self):
        """多样性守卫：不同卦象与赔率的比赛要给出不同的比分组合，不允许退回恒猜。"""
        from collections import Counter
        names = list("ABCDEFGHIJKL")
        odds_book = [(1.5, 3.6, 6.0), (2.5, 2.9, 3.3), (3.4, 3.1, 2.4), None, (2.1, 3.3, 3.0)]
        trios = []
        for i, h in enumerate(names):
            away = names[(i * 5 + 3) % len(names)]
            if away == h:
                continue
            day = date(2026, 1, (i % 28) + 1)
            p = self.model.predict(day, h, away, odds=odds_book[i % len(odds_book)])
            trios.append(frozenset(s["score"] for s in p["scores"]))
        modal = Counter(trios).most_common(1)[0][1]
        self.assertGreaterEqual(len(set(trios)), 3)   # 方向三分：主/平/客三套组合，不许塌成一套
        self.assertLessEqual(modal / len(trios), 0.7)

    def test_unknown_league_uses_global(self):
        q = self.model.predict(date(2026, 12, 4), "尤文图斯", "萨索洛", ("土木杯",))
        self.assertIsNone(q["league"])
        self.assertEqual(q["league_matches"], 0)
        self.assertGreater(q["dir_matches"], 0)
        # 历史库里有「意大利杯」，按联赛表走
        r = self.model.predict(date(2026, 12, 4), "尤文图斯", "萨索洛", ("意大利杯",))
        self.assertEqual(r["league"], "意大利杯")

    def test_direction_hint_overrides_everything(self):
        p2 = self.model.predict(date(2026, 12, 5), "热刺", "富勒姆", ("英超",), direction_hint=1,
                                odds=(1.5, 3.6, 6.0))
        self.assertEqual(p2["direction"], "平向")
        again = self.model.predict(date(2026, 12, 5), "热刺", "富勒姆", ("英超",), direction_hint=1,
                                   odds=(1.5, 3.6, 6.0))
        self.assertEqual([s["score"] for s in again["scores"]], [s["score"] for s in p2["scores"]])


class ReportTests(unittest.TestCase):
    def test_report_has_four_scores_per_match(self):
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        matches, notes = sporttery.parse_payload(payload)
        model = Model()
        rows = []
        for m in matches:
            had = m["had"]
            odds = (had["h"], had["d"], had["a"]) if had else None
            pred = model.predict(date.fromisoformat(m["kickoff"][:10]), m["home"], m["away"],
                                 (m["league"], m["league_full"]), 4, odds=odds)
            rows.append({**m, "prediction": pred, "market_top": []})
        text = render_markdown({"generated_at": "2026-12-03T07:00:00+08:00", "fetched_at": "2026-12-03T07:00:00+08:00",
                                "source": "x", "stale": False, "notes": notes, "topk": 4, "matches": rows,
                                "model": {"history": model.m["history"], "backtest": model.m["backtest"]}})
        self.assertEqual(text.count("- **预测比分**："), 2)
        self.assertEqual(text.count("- **断语**："), 2)
        for row in rows:
            self.assertEqual(len(row["prediction"]["scores"]), 4)
        bt = model.m["backtest"]
        self.assertIn(f"{bt['hit'] * 100:.1f}%", text)          # 命中率来自 model.json，不硬编码
        self.assertIn(str(bt["distinct_trios"]), text)          # 多样性数字
        self.assertIn("每场都猜全局最常见", text)                # 恒猜基线对照
        self.assertIn("随官方赔率热门", text)                    # 分级断语说明


class FetchRowTests(unittest.TestCase):
    def test_parse_row(self):
        from fetch_history import parse_row
        item = {"matchId": 2035587, "matchDate": "2025-11-30", "matchNumStr": "周日030",
                "leagueName": "荷兰甲级联赛", "leagueNameAbbr": "荷甲",
                "allHomeTeam": "特温特", "allAwayTeam": "阿尔克马尔",
                "homeTeam": "特温特", "awayTeam": "阿尔克马尔",
                "homeTeamId": 1, "awayTeamId": 2,
                "h": "2.02", "d": "3.65", "a": "2.78", "goalLine": "-1", "bettingSingle": 1,
                "sectionsNo1": "0:0", "sectionsNo999": "1:0", "winFlag": "H"}
        row = parse_row(item)
        self.assertEqual(row["result_crs"], "1:0")
        self.assertEqual((row["home_team_abbr"], row["home_team"]), ("特温特", "特温特"))
        self.assertEqual((row["ht_home"], row["ht_away"], row["result_had"]), (0, 0, "H"))
        self.assertEqual(row["had_h"], 2.02)

    def test_parse_row_without_score(self):
        from fetch_history import parse_row
        self.assertIsNone(parse_row({"matchId": 1, "sectionsNo999": "", "winFlag": ""}))
        self.assertIsNone(parse_row({"matchId": 1, "sectionsNo999": "取消"}))


class BacktestTests(unittest.TestCase):
    def test_evaluate_runs_offline(self):
        """小型合成数据上完整跑通回测（不联网）。"""
        import backtest
        from model import build_tables
        names = list("ABCDEFGHIJ")
        leagues = ["英格兰超级联赛", "德国甲级联赛"]
        rows = []
        mid = 0
        for d in range(60):
            day = date(2025, 1, 1) + timedelta(days=d * 7)
            for lg in leagues:
                for k in range(2):
                    mid += 1
                    h, a = names[mid % 10], names[(mid * 3 + 1) % 10]
                    hg, ag = (mid * 7) % 4, (mid * 5 + 1) % 4
                    rows.append({"match_id": mid, "date": day, "league": lg, "abbr": "",
                                 "home": h, "away": a, "hg": hg, "ag": ag, "odds": (2.0, 3.3, 3.1)})
        train = [r for r in rows if r["date"] < date(2025, 9, 1)]
        hold = [r for r in rows if r["date"] >= date(2025, 9, 1)]
        res = backtest.evaluate(train, hold, topk=4)
        self.assertGreater(res["holdout_matches"], 0)
        for name, m in res["models"].items():
            self.assertEqual(m["matches"], res["holdout_matches"])
            self.assertTrue(0 <= m["hit"] <= 1)
            self.assertGreaterEqual(m["distinct_trios"], 1)
        self.assertIn("v3 分级融合（现行）", res["models"])
        self.assertIn("恒猜全局 top4", res["models"])
        self.assertGreater(res["v3_direction"]["source_share"]["market"], 0)


if __name__ == "__main__":
    unittest.main()
