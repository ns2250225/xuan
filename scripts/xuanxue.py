"""玄学排盘：只依赖比赛日期与两队队名，全部是开赛前已知信息。

- 日柱干支（儒略日推算，精确）
- 月令（按节气固定日期近似，误差 ±1 天）与球队五行的旺相休囚死
- 月相（朔望月平均周期近似）
- 梅花易数：主队名数取上卦、客队名数取下卦，(主数+客数+日支数) 取动爻，得本卦/变卦
- 体用生克：主队为体、客队为用
- 洛书数：队名数的数根
"""
from __future__ import annotations

from datetime import date

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
WUXING = "木火土金水"  # 相生顺序：木→火→土→金→水→木
STEM_WX = [0, 0, 1, 1, 2, 2, 3, 3, 4, 4]
BRANCH_WX = [4, 2, 0, 0, 2, 1, 1, 2, 3, 3, 2, 4]

# 先天八卦数 1..8：乾兑离震巽坎艮坤；爻自下而上，1 为阳
GUA_NAMES = ["乾", "兑", "离", "震", "巽", "坎", "艮", "坤"]
GUA_WX = [3, 3, 1, 0, 0, 4, 2, 2]
GUA_LINES = [(1, 1, 1), (1, 1, 0), (1, 0, 1), (1, 0, 0), (0, 1, 1), (0, 1, 0), (0, 0, 1), (0, 0, 0)]
LINES_TO_GUA = {lines: i for i, lines in enumerate(GUA_LINES)}

RELATIONS = ["比和", "用生体", "体生用", "体克用", "用克体"]
SEASON_STATES = ["旺", "相", "休", "囚", "死"]
MOON_NAMES = ["朔", "蛾眉", "上弦", "盈凸", "望", "亏凸", "下弦", "残月"]
WEEKDAYS = ["月曜", "火曜", "水曜", "木曜", "金曜", "土曜", "日曜"]

# 十二节（月柱分界）近似日期 -> 月支序号（子=0）
_JIE = [(1, 6, 1), (2, 4, 2), (3, 6, 3), (4, 5, 4), (5, 6, 5), (6, 6, 6),
        (7, 7, 7), (8, 8, 8), (9, 8, 9), (10, 8, 10), (11, 7, 11), (12, 7, 0)]


def relation(ti: int, yong: int) -> int:
    """体、用五行的生克关系，返回 RELATIONS 的下标。"""
    d = (yong - ti) % 5
    return {0: 0, 4: 1, 1: 2, 2: 3, 3: 4}[d]


def season_state(wx: int, month_wx: int) -> int:
    """五行在月令中的旺相休囚死：同我旺、令生我相、我生令休、我克令囚、令克我死。"""
    d = (wx - month_wx) % 5
    return {0: 0, 1: 1, 4: 2, 3: 3, 2: 4}[d]


def name_number(name: str) -> int:
    """队名数：拉丁字母按 A=1..Z=26 计，数字取其值，其余字符取 Unicode 码点。"""
    total = 0
    for ch in name:
        if ch.isspace():
            continue
        if ch.isascii() and ch.isalpha():
            total += ord(ch.upper()) - 64
        elif ch.isdigit():
            total += int(ch)
        else:
            total += ord(ch)
    return max(total, 1)


def month_branch(d: date) -> int:
    idx = 0  # 1 月 6 日小寒之前仍属子月
    for m, day, br in _JIE:
        if (d.month, d.day) >= (m, day):
            idx = br
    return idx


def moon_phase(d: date) -> int:
    """月相八分：0 朔 … 4 望 … 7 残月。基准朔：2000-01-06 18:14 UTC。"""
    jd = d.toordinal() + 1721424.5 + 0.5  # 当日正午 UTC
    age = (jd - 2451550.26) % 29.530588853
    return int(age / 29.530588853 * 8 + 0.5) % 8


def paipan(d: date, home: str, away: str, hn: int | None = None, an: int | None = None) -> dict:
    """排盘，返回全部玄学特征（整数编码）及可读描述。hn/an 可覆盖队名数（对照实验用）。"""
    jdn = d.toordinal() + 1721425
    stem, branch = (jdn + 9) % 10, (jdn + 1) % 12
    m_branch = month_branch(d)
    m_wx = BRANCH_WX[m_branch]

    hn = name_number(home) if hn is None else hn
    an = name_number(away) if an is None else an
    upper, lower = (hn - 1) % 8, (an - 1) % 8          # 主队上卦、客队下卦
    yao = (hn + an + branch) % 6                       # 动爻 0..5（初爻..上爻）
    h_wx, a_wx = GUA_WX[upper], GUA_WX[lower]

    # 变卦：动爻所在经卦该爻阴阳互变
    lines = list(GUA_LINES[lower]) + list(GUA_LINES[upper])
    lines[yao] ^= 1
    b_lower, b_upper = LINES_TO_GUA[tuple(lines[:3])], LINES_TO_GUA[tuple(lines[3:])]
    # 主队为体：动在客卦则客卦变，看变后客卦对主的生克；动在主卦则看变后主卦受客的生克
    bian_rel = relation(h_wx, GUA_WX[b_lower]) if yao < 3 else relation(GUA_WX[b_upper], a_wx)

    feats = {
        "day_stem": stem,                                   # 10
        "day_branch": branch,                               # 12
        "day_wx": STEM_WX[stem],                            # 5
        "month_branch": m_branch,                           # 12
        "moon": moon_phase(d),                              # 8
        "weekday": d.weekday(),                             # 7
        "home_gua": upper,                                  # 8
        "away_gua": lower,                                  # 8
        "home_wx": h_wx,                                    # 5
        "away_wx": a_wx,                                    # 5
        "tiyong": relation(h_wx, a_wx),                     # 5 体用生克
        "bian": bian_rel,                                   # 5 变卦生克
        "dongyao": yao,                                     # 6
        "home_day": relation(h_wx, STEM_WX[stem]),          # 5 日干对主队
        "away_day": relation(a_wx, STEM_WX[stem]),          # 5 日干对客队
        "home_season": season_state(h_wx, m_wx),            # 5 主队月令
        "away_season": season_state(a_wx, m_wx),            # 5 客队月令
        "home_luoshu": (hn - 1) % 9,                        # 9
        "away_luoshu": (an - 1) % 9,                        # 9
    }
    text = {
        "日柱": STEMS[stem] + BRANCHES[branch] + f"（{WUXING[STEM_WX[stem]]}日）",
        "月令": BRANCHES[m_branch] + f"月（{WUXING[m_wx]}）",
        "月相": MOON_NAMES[feats["moon"]],
        "七曜": WEEKDAYS[d.weekday()],
        "主队": f"名数{hn} → {GUA_NAMES[upper]}卦（{WUXING[h_wx]}），月令{SEASON_STATES[feats['home_season']]}，洛书{feats['home_luoshu'] + 1}",
        "客队": f"名数{an} → {GUA_NAMES[lower]}卦（{WUXING[a_wx]}），月令{SEASON_STATES[feats['away_season']]}，洛书{feats['away_luoshu'] + 1}",
        "本卦": f"上{GUA_NAMES[upper]}下{GUA_NAMES[lower]}，动{'初二三四五上'[yao]}爻",
        "变卦": f"上{GUA_NAMES[b_upper]}下{GUA_NAMES[b_lower]}（{RELATIONS[bian_rel]}）",
        "体用": RELATIONS[feats["tiyong"]] + "（主队为体，客队为用）",
        "日干": f"对主队{RELATIONS[feats['home_day']]}，对客队{RELATIONS[feats['away_day']]}",
    }
    return {"feats": feats, "text": text}


# 各特征的取值个数（回测建表用）
CARD = {
    "day_stem": 10, "day_branch": 12, "day_wx": 5, "month_branch": 12, "moon": 8, "weekday": 7,
    "home_gua": 8, "away_gua": 8, "home_wx": 5, "away_wx": 5, "tiyong": 5, "bian": 5,
    "dongyao": 6, "home_day": 5, "away_day": 5, "home_season": 5, "away_season": 5,
    "home_luoshu": 9, "away_luoshu": 9,
}

# 不经任何数据拟合的“古法断语”：体用生克直接定比分
GUFA_SCORE = {0: (1, 1), 1: (2, 0), 2: (1, 2), 3: (1, 0), 4: (0, 1)}
# 同一套断语的三比分版：比和主平，用生体主大胜，体生用主泄气客胜，体克用主小胜，用克体客胜
GUFA_TOP3 = {
    0: [(1, 1), (0, 0), (2, 2)],
    1: [(2, 0), (3, 0), (2, 1)],
    2: [(1, 2), (0, 1), (0, 2)],
    3: [(1, 0), (2, 1), (2, 0)],
    4: [(0, 1), (1, 2), (0, 2)],
}
