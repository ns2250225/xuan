"""离线测试：python -m unittest discover -s tests（在 skill 根目录运行，不访问网络）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import date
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

    def test_matches_backtest_model(self):
        """与 model/predict.py 对同一场比赛（英文队名、全部历史）的输出一致。"""
        p = self.model.predict(date(2026, 12, 5), "Arsenal", "Chelsea", ("Premier League",))
        self.assertEqual([s["score"] for s in p["scores"]], ["2-0", "2-1", "1-1"])
        self.assertEqual([round(s["prob"] * 100, 1) for s in p["scores"]], [10.0, 9.6, 9.5])
        self.assertEqual((p["cell_matches"], p["league_matches"]), (230, 3847))

    def test_official_names_and_unlisted_league(self):
        p = self.model.predict(date(2026, 12, 4), "热刺", "富勒姆", ("英超", "英格兰超级联赛"))
        self.assertEqual(p["league"], "Premier League")
        self.assertEqual(len({s["score"] for s in p["scores"]}), 3)
        q = self.model.predict(date(2026, 12, 4), "国际米兰", "博洛尼亚", ("意大利杯",))
        self.assertIsNone(q["league"])
        self.assertGreater(q["cell_matches"], 0)
        self.assertEqual(q["league_matches"], 0)


class ReportTests(unittest.TestCase):
    def test_report_has_three_scores_per_match(self):
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        matches, notes = sporttery.parse_payload(payload)
        model = Model()
        rows = []
        for m in matches:
            pred = model.predict(date.fromisoformat(m["kickoff"][:10]), m["home"], m["away"], (m["league"],), 3)
            rows.append({**m, "prediction": pred, "market_top": []})
        text = render_markdown({"generated_at": "2026-12-03T07:00:00+08:00", "fetched_at": "2026-12-03T07:00:00+08:00",
                                "source": "x", "stale": False, "notes": notes, "topk": 3, "matches": rows,
                                "model": {"history": model.m["history"], "backtest": model.m["backtest"]}})
        self.assertEqual(text.count("- **预测比分**："), 2)
        for row in rows:
            self.assertEqual(len(row["prediction"]["scores"]), 3)
        self.assertIn("28.1%", text)


if __name__ == "__main__":
    unittest.main()
