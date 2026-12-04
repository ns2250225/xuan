"""中国体育彩票竞彩足球官方公开接口客户端（只用标准库）。

解决三类问题：
1. 访问限制：进程间限速、磁盘缓存、带抖动的指数退避重试、遵守 Retry-After。
2. WAF 拦截：官方 CDN 对非浏览器请求头返回 HTTP 567 + HTML 拦截页。这里发送普通浏览器请求头，
   并能识别拦截页；被拦截时冷却后只再试一次，仍被拦截就停下并给出处理办法。
   不轮换 IP、不伪造令牌、不破解验证页。
3. 字段变化：多个官方接口互为备份，字段按候选名容错解析；解析不出来时报告实际看到的字段名。
"""
from __future__ import annotations

import gzip
import json
import os
import random
import re
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

BASE = "https://webapi.sporttery.cn/gateway"
# 按顺序尝试；前两个带胜平负/让球/比分固定奖金，第三个是赛程列表（没有比分奖金）
ENDPOINTS = [
    ("uniform-calculator", BASE + "/uniform/football/getMatchCalculatorV1.qry", {"channel": "c", "poolCode": "hhad,had,crs"}),
    ("jc-calculator", BASE + "/jc/football/getMatchCalculatorV1.qry", {"poolCode": "hhad,had,crs", "channel": "c"}),
    ("uniform-matchlist", BASE + "/uniform/football/getMatchListV1.qry", {"clientCode": "3001"}),
]
DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
BLOCK_STATUS = {403, 567}
TRANSIENT_STATUS = {408, 425, 429, 500, 502, 503, 504}
OK_CODES = {None, "", "0", 0, "0000", "S0000"}
CST = timezone(timedelta(hours=8))

MIN_INTERVAL = 1.5          # 两次请求的最小间隔（秒），跨进程生效
BACKOFF = (2.0, 5.0, 12.0)  # 临时性错误的重试等待
BLOCK_COOLDOWN = 8.0        # 被拦截后冷却多久再试一次
TIMEOUT = 20


class SportteryError(RuntimeError):
    """官方数据源相关错误的基类。"""


class Blocked(SportteryError):
    """被 WAF / 访问策略拦截。"""


class Unavailable(SportteryError):
    """网络错误、超时或服务端临时故障，重试后仍失败。"""


class NetworkDown(Unavailable):
    """连不上官方主机（DNS、连接或超时），换接口也没有意义。"""


class SchemaChanged(SportteryError):
    """接口返回了数据，但结构或字段名已变，无法解析出比赛。"""


# ---------------------------------------------------------------- 缓存与限速

def cache_dir() -> Path:
    for cand in (os.environ.get("ZUCAI_CACHE_DIR"), Path.home() / ".cache" / "zucai-score-predict",
                 Path(tempfile.gettempdir()) / "zucai-score-predict"):
        if not cand:
            continue
        path = Path(cand)
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".write-test"
            probe.write_text("", encoding="utf-8")
            probe.unlink()
            return path
        except OSError:
            continue
    raise SportteryError("找不到可写的缓存目录，请设置环境变量 ZUCAI_CACHE_DIR")


def _throttle(cdir: Path, sleep=time.sleep) -> None:
    stamp = cdir / "last_request"
    try:
        wait = MIN_INTERVAL - (time.time() - float(stamp.read_text(encoding="utf-8")))
        if 0 < wait <= MIN_INTERVAL:
            sleep(wait)
    except (OSError, ValueError):
        pass
    try:
        stamp.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


def _read_cache(cdir: Path) -> dict | None:
    try:
        return json.loads((cdir / "matches.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_cache(cdir: Path, record: dict) -> None:
    tmp = cdir / "matches.json.tmp"
    tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    tmp.replace(cdir / "matches.json")


# ---------------------------------------------------------------- HTTP

def looks_blocked(status: int, content_type: str, body: bytes) -> bool:
    head = body.lstrip()[:200].lower()
    return status in BLOCK_STATUS or "html" in (content_type or "").lower() or head.startswith((b"<!doctype", b"<html"))


def _ssl_contexts() -> tuple[Any, Any]:
    """默认 SSL 上下文，以及 certifi 可用时的备用上下文（python.org 版 Python 常缺系统根证书）。"""
    default = ssl.create_default_context()
    try:
        import certifi
        fallback = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        fallback = None
    return default, fallback


_SSL_DEFAULT, _SSL_FALLBACK = _ssl_contexts()


def http_get(url: str) -> tuple[int, str, bytes, dict]:
    """发一次请求，返回 (状态码, Content-Type, 正文, 响应头)。HTTP 错误码不抛异常。"""
    headers = {
        "User-Agent": os.environ.get("ZUCAI_USER_AGENT") or DEFAULT_UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "gzip",
        "Referer": "https://www.sporttery.cn/",
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=_SSL_DEFAULT) as resp:
            status, hdrs, body = resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as err:
        status, hdrs, body = err.code, err.headers, err.read()
    except urllib.error.URLError as err:
        # 证书校验失败（python.org 版 Python 常缺系统根证书）时用 certifi 重试一次；其他网络错误照常上抛
        if _SSL_FALLBACK is None or not isinstance(getattr(err, "reason", None), ssl.SSLCertVerificationError):
            raise
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=_SSL_FALLBACK) as resp:
                status, hdrs, body = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as err2:
            status, hdrs, body = err2.code, err2.headers, err2.read()
    if (hdrs.get("Content-Encoding") or "").lower() == "gzip" or body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except OSError:
            pass
    return status, hdrs.get("Content-Type") or "", body, {k.lower(): v for k, v in hdrs.items()}


def _retry_after(hdrs: dict, default: float) -> float:
    try:
        return min(max(float(hdrs.get("retry-after", "")), default), 60.0)
    except ValueError:
        return default


def fetch_endpoint(url: str, cdir: Path, *, get=http_get, sleep=time.sleep) -> dict:
    """请求一个接口并返回 JSON。被拦截抛 Blocked，重试后仍失败抛 Unavailable，接口不存在抛 LookupError。"""
    blocked_once = False
    attempt = 0
    while True:
        _throttle(cdir, sleep)
        try:
            status, ctype, body, hdrs = get(url)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as err:
            if attempt >= len(BACKOFF):
                raise NetworkDown(f"网络错误：{err}") from err
            sleep(BACKOFF[attempt] + random.uniform(0, 1))
            attempt += 1
            continue
        if status == 404:
            raise LookupError("接口不存在（HTTP 404）")
        if looks_blocked(status, ctype, body):
            if blocked_once:
                raise Blocked(f"官方接口返回拦截页（HTTP {status}，{ctype or '无 Content-Type'}）")
            blocked_once = True
            sleep(_retry_after(hdrs, BLOCK_COOLDOWN) + random.uniform(0, 2))
            continue
        if status in TRANSIENT_STATUS or status >= 500:
            if attempt >= len(BACKOFF):
                raise Unavailable(f"官方接口持续返回 HTTP {status}")
            sleep(_retry_after(hdrs, BACKOFF[attempt]) + random.uniform(0, 1))
            attempt += 1
            continue
        if status != 200:
            raise Unavailable(f"官方接口返回 HTTP {status}")
        try:
            payload = json.loads(body.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as err:
            raise SchemaChanged(f"返回内容不是 JSON：{body[:80]!r}") from err
        if not isinstance(payload, dict):
            raise SchemaChanged(f"JSON 顶层不是对象而是 {type(payload).__name__}")
        return payload


# ---------------------------------------------------------------- 字段容错解析

def pick(d: dict, *keys: str) -> Any:
    """按候选字段名取第一个非空值。"""
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def _num(v: Any) -> float | None:
    try:
        x = float(str(v).strip())
        return x if x > 0 else None
    except (TypeError, ValueError):
        return None


def _is_match(d: Any) -> bool:
    return isinstance(d, dict) and any(k in d for k in ("homeTeamAbbName", "homeTeamAllName", "homeTeamName", "homeTeam")) \
        and any(k in d for k in ("awayTeamAbbName", "awayTeamAllName", "awayTeamName", "awayTeam"))


def find_raw_matches(payload: dict) -> list[dict]:
    """已知路径 value.matchInfoList[].subMatchList[]；找不到就在整个 JSON 里搜含主客队字段的对象。"""
    value = payload.get("value") if isinstance(payload.get("value"), dict) else payload
    found: list[dict] = []
    for group in value.get("matchInfoList") or []:
        if isinstance(group, dict):
            subs = group.get("subMatchList") or group.get("matchList") or []
            inherit = {k: group[k] for k in ("businessDate",) if group.get(k)}
            found += [{**inherit, **m} for m in subs if _is_match(m)]
    if found:
        return found

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 8:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict):
            if _is_match(node):
                found.append(node)
            else:
                for item in node.values():
                    walk(item, depth + 1)

    walk(payload)
    return found


def _pool(raw: dict, code: str) -> dict:
    """固定奖金可能在 raw[code]（对象），也可能在 raw['oddsList'] 里按 poolCode 区分。"""
    direct = raw.get(code)
    if isinstance(direct, dict) and direct:
        return direct
    for item in raw.get("oddsList") or []:
        if isinstance(item, dict) and str(item.get("poolCode", "")).lower() == code:
            return item
    return {}


_CRS_KEY = re.compile(r"^s?(\d{1,2})s(\d{1,2})$")


def _parse_crs(pool: dict) -> dict[str, float]:
    out = {}
    for key, v in pool.items():
        m = _CRS_KEY.match(key)
        odds = _num(v)
        if m and odds:
            out[f"{int(m.group(1))}-{int(m.group(2))}"] = odds
    return out


def _parse_kickoff(raw: dict) -> datetime | None:
    d = pick(raw, "matchDate", "matchDay", "businessDate")
    t = pick(raw, "matchTime", "kickoffTime") or "00:00"
    try:
        day = date.fromisoformat(str(d)[:10])
        hh, mm = (int(x) for x in str(t).split(":")[:2])
        return datetime(day.year, day.month, day.day, hh, mm, tzinfo=CST)
    except (TypeError, ValueError):
        return None


def _business_date(raw: dict) -> str | None:
    v = pick(raw, "businessDate")
    if v:
        return str(v)[:10]
    v = pick(raw, "matchNumDate")
    if v and re.fullmatch(r"\d{6}", str(v)):
        s = str(v)
        return f"20{s[:2]}-{s[2:4]}-{s[4:]}"
    return None


def normalize(raw: dict) -> dict | None:
    home = pick(raw, "homeTeamAbbName", "homeTeamAllName", "homeTeamName", "homeTeam")
    away = pick(raw, "awayTeamAbbName", "awayTeamAllName", "awayTeamName", "awayTeam")
    kickoff = _parse_kickoff(raw)
    if not (isinstance(home, str) and isinstance(away, str) and kickoff):
        return None
    had, hhad, crs = _pool(raw, "had"), _pool(raw, "hhad"), _pool(raw, "crs")

    def spf(pool: dict) -> dict | None:
        h, d, a = _num(pool.get("h")), _num(pool.get("d")), _num(pool.get("a"))
        return {"h": h, "d": d, "a": a} if h and d and a else None

    line = pick(hhad, "goalLine", "goalLineValue", "fixedOddsgoalLine")
    try:
        handicap = int(float(str(line).replace("+", ""))) if line is not None else None
    except ValueError:
        handicap = None
    num = pick(raw, "matchNumStr")
    if not num and pick(raw, "matchWeek") and pick(raw, "matchNum"):
        num = f"{raw['matchWeek']}{str(raw['matchNum'])[-3:]}"
    return {
        "match_id": str(pick(raw, "matchId", "id") or ""),
        "num": str(num or pick(raw, "matchNum") or ""),
        "business_date": _business_date(raw) or kickoff.date().isoformat(),
        "league": str(pick(raw, "leagueAbbName", "leagueAllName", "leagueName") or ""),
        "league_full": str(pick(raw, "leagueAllName", "leagueAbbName", "leagueName") or ""),
        "home": home.strip(), "away": away.strip(),
        "home_full": str(pick(raw, "homeTeamAllName", "homeTeamAbbName") or home).strip(),
        "away_full": str(pick(raw, "awayTeamAllName", "awayTeamAbbName") or away).strip(),
        "home_rank": str(pick(raw, "homeRank") or ""), "away_rank": str(pick(raw, "awayRank") or ""),
        "kickoff": kickoff.isoformat(),
        "status": str(pick(raw, "matchStatus", "matchStatusName") or ""),
        "had": spf(had), "hhad": spf(hhad), "handicap": handicap,
        "crs": _parse_crs(crs),
        "odds_updated": " ".join(str(x) for x in (pick(had, "updateDate") or pick(hhad, "updateDate"),
                                                  pick(had, "updateTime") or pick(hhad, "updateTime")) if x),
    }


def parse_payload(payload: dict) -> tuple[list[dict], list[str]]:
    """返回 (标准化比赛列表, 提示信息)。结构变到解析不出比赛时抛 SchemaChanged。"""
    if payload.get("success") is False or payload.get("errorCode") not in OK_CODES:
        raise SportteryError(f"官方接口返回错误：{payload.get('errorCode')} {payload.get('errorMessage', '')}")
    raws = find_raw_matches(payload)
    matches = [m for m in (normalize(r) for r in raws) if m]
    notes: list[str] = []
    if raws and not matches:
        raise SchemaChanged("找到 %d 条比赛记录但都缺少队名或开赛时间，实际字段：%s" % (len(raws), sorted(raws[0])[:40]))
    if not raws:
        value = payload.get("value")
        empty_ok = payload.get("emptyFlag") is True or (isinstance(value, dict) and (
            value.get("totalCount") == 0 or value.get("matchInfoList") == []))
        if not empty_ok:
            keys = sorted(value) if isinstance(value, dict) else type(value).__name__
            raise SchemaChanged(f"响应里找不到比赛列表，value 的字段：{keys}")
    if len(matches) < len(raws):
        notes.append(f"{len(raws) - len(matches)} 条比赛记录缺少队名或开赛时间，已跳过")
    if matches and not any(m["had"] or m["hhad"] for m in matches):
        notes.append("响应中没有解析到胜平负/让球固定奖金（字段可能已改名）")
    if matches and not any(m["crs"] for m in matches):
        notes.append("响应中没有比分固定奖金，报告将省略“官方比分奖金最低三项”")
    seen, unique = set(), []
    for m in matches:
        key = m["match_id"] or (m["kickoff"], m["home"], m["away"])
        if key not in seen:
            seen.add(key)
            unique.append(m)
    unique.sort(key=lambda m: (m["business_date"], m["num"], m["kickoff"]))
    return unique, notes


# ---------------------------------------------------------------- 对外入口

BLOCK_HELP = (
    "处理办法（任选其一）：\n"
    "  1. 等几分钟再运行，不要连续重试。\n"
    "  2. 换到中国大陆网络，或设置环境变量 HTTPS_PROXY 指向你自己的代理后重试。\n"
    "  3. 用浏览器打开下面的地址，把页面内容另存为 JSON 文件，再用 --from-file 文件路径 运行：\n"
    f"     {ENDPOINTS[0][1]}?{urllib.parse.urlencode(ENDPOINTS[0][2], safe=',')}"
)


def load_matches(*, from_file: str | None = None, ttl: float = 600, max_stale: float = 6 * 3600,
                 refresh: bool = False, get=http_get, sleep=time.sleep) -> dict:
    """取在售比赛。返回 {matches, notes, source, fetched_at, stale, raw}。"""
    if from_file:
        payload = json.loads(Path(from_file).read_text(encoding="utf-8-sig"))
        if isinstance(payload, dict) and "payload" in payload and "fetched_at" in payload:
            payload = payload["payload"]          # 也接受本工具自己的缓存文件
        matches, notes = parse_payload(payload)
        fetched = datetime.fromtimestamp(Path(from_file).stat().st_mtime, CST)
        return {"matches": matches, "notes": notes, "source": f"本地文件 {from_file}", "fetched_at": fetched.isoformat(),
                "stale": False, "raw": payload}

    cdir = cache_dir()
    cached = _read_cache(cdir)
    now = time.time()
    if cached and not refresh and now - cached.get("fetched_at", 0) <= ttl:
        matches, notes = parse_payload(cached["payload"])
        return {"matches": matches, "notes": notes, "source": cached.get("url", "缓存"), "stale": False, "raw": cached["payload"],
                "fetched_at": datetime.fromtimestamp(cached["fetched_at"], CST).isoformat()}

    errors: list[str] = []
    fatal: SportteryError | None = None
    for name, base, params in ENDPOINTS:
        url = base + "?" + urllib.parse.urlencode(params, safe=",")
        payload = None
        try:
            payload = fetch_endpoint(url, cdir, get=get, sleep=sleep)
            matches, notes = parse_payload(payload)
        except (Blocked, NetworkDown) as err:   # 同一台主机、同一个 WAF，换接口没有意义，直接停
            fatal = err
            errors.append(f"{name}: {err}")
            break
        except (LookupError, SportteryError) as err:
            fatal = err if isinstance(err, SportteryError) else Unavailable(str(err))
            errors.append(f"{name}: {err}")
            if isinstance(err, SchemaChanged) and payload is not None:
                try:                            # 留下原始响应，方便排查字段变化
                    (cdir / f"unparsed_{name}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                except OSError:
                    pass
            continue
        if errors:
            notes.append("首选接口不可用，已改用备用接口 " + name + "（" + "；".join(errors) + "）")
        _write_cache(cdir, {"fetched_at": now, "endpoint": name, "url": url, "payload": payload})
        return {"matches": matches, "notes": notes, "source": url, "stale": False, "raw": payload,
                "fetched_at": datetime.fromtimestamp(now, CST).isoformat()}

    if cached and now - cached.get("fetched_at", 0) <= max_stale:
        matches, notes = parse_payload(cached["payload"])
        age = int((now - cached["fetched_at"]) / 60)
        notes.append(f"官方接口本次不可用（{'；'.join(errors)}），使用 {age} 分钟前的缓存，固定奖金可能已变化")
        return {"matches": matches, "notes": notes, "source": cached.get("url", "缓存"), "stale": True, "raw": cached["payload"],
                "fetched_at": datetime.fromtimestamp(cached["fetched_at"], CST).isoformat()}
    detail = "；".join(errors)
    if isinstance(fatal, Blocked):
        raise Blocked(f"{detail}\n{BLOCK_HELP}")
    if isinstance(fatal, SchemaChanged):
        raise SchemaChanged(f"{detail}\n原始响应已保存到 {cdir}（unparsed_*.json）；对照 references/sporttery-api.md 更新字段候选名。")
    raise (NetworkDown if isinstance(fatal, NetworkDown) else Unavailable)(detail)
