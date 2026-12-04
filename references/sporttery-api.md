# 中国体彩竞彩足球官方接口

以下内容是 2026-12-03 实际请求观察到的，官方没有公开文档，接口和字段可能随时变化。

## 接口

主机 `https://webapi.sporttery.cn/gateway`，全部是 GET、返回 JSON。脚本按顺序尝试：

| 名称 | 路径 | 参数 | 内容 |
|---|---|---|---|
| uniform-calculator | `/uniform/football/getMatchCalculatorV1.qry` | `channel=c&poolCode=hhad,had,crs` | 在售比赛 + 胜平负、让球、比分固定奖金 |
| jc-calculator | `/jc/football/getMatchCalculatorV1.qry` | 同上 | 同上（旧路径，目前仍可用） |
| uniform-matchlist | `/uniform/football/getMatchListV1.qry` | `clientCode=3001` | 赛程列表，奖金在 `oddsList` 里，没有比分奖金 |
| uniform-result | `/uniform/football/getUniformMatchResultV1.qry` | `matchBeginDate & matchEndDate & leagueId & pageSize & pageNo & isFix=0 & matchPage=1 & pcOrWap=1` | 按比赛日区间的历史比赛与赛果（`scripts/fetch_history.py` 用） |

响应外层：`success`、`errorCode`（成功为 `"0"`）、`errorMessage`、`emptyFlag`、`value`。
比赛在 `value.matchInfoList[].subMatchList[]`，外层每组带 `businessDate`（竞彩销售日）。

## 字段

| 含义 | 脚本依次尝试的字段名 | 观察到的差异 |
|---|---|---|
| 主/客队 | `homeTeamAbbName`、`homeTeamAllName`、`homeTeamName`、`homeTeam`（客队同理） | 简称与全称可能不同，如“热刺 / 托特纳姆热刺” |
| 赛事 | `leagueAbbName`、`leagueAllName`、`leagueName` | `leagueId` 有的接口是数字，有的是字符串 |
| 编号 | `matchNumStr`；没有时用 `matchWeek` + `matchNum` 后三位 | `matchNum` 是数字（如 4002） |
| 销售日 | `businessDate`；没有时用 `matchNumDate`（`261203`） | — |
| 开赛时间 | `matchDate` + `matchTime`，北京时间 | `matchTime` 有 `04:00:00` 和 `01:00` 两种写法 |
| 胜平负 | `had.h / d / a`；或 `oddsList` 中 `poolCode=HAD` 的项 | 未开售时 `had` 是空对象 |
| 让球胜平负 | `hhad.h / d / a`，让球数 `goalLine`、`goalLineValue`、`fixedOddsgoalLine` | 让球数是带符号的字符串，如 `-1`、`+1` |
| 比分奖金 | `crs` 中形如 `s02s01` 的键（主 2 客 1） | `s1sh / s1sd / s1sa` 是胜其他/平其他/负其他；以 `f` 结尾的键是变化标记，都不用 |

奖金数值都是字符串。

## 历史赛果接口（uniform-result）

- 2026-12-05 观察：`pageSize` 实测上限 100（传 200 也按 100 返回），按月翻页即可
  （一个月约 250–680 场、最多 7 页），比赛在 `value.matchResult[]`，总数在 `value.total/pages`。
- 每场的字段：队名 `allHomeTeam/allAwayTeam`（全称）与 `homeTeam/awayTeam`（简称，与在售接口的
  `homeTeamAbbName` 同串）、`homeTeamId/awayTeamId`、赛事 `leagueName`（全称）与 `leagueNameAbbr`（简称）、
  胜平负奖金 `h/d/a` 与让球线 `goalLine`、编号 `matchNumStr`、比赛日 `matchDate`。
- 赛果：`sectionsNo999` 是 90 分钟全场比分（如 `"3:2"`），`sectionsNo1` 是半场比分；
  `winFlag` 是 H/D/A（未开单固的场次可能为空串，比分仍在）。取消或未完赛的场次没有比分，
  按 `sectionsNo999` 缺失过滤即可。
- 这个接口一次请求就能拿到一段日期的全部比赛（含比分），不需要像 `getFixedBonusV1`
  那样逐场请求——lottery_lab 的按日全量回填要走逐场接口，本 skill 的采集只走这个列表接口，
  请求量小两个数量级。
- 比分口径与竞彩比分玩法一致：90 分钟含补时，不含加时/点球。

## 访问限制与拦截

- 官方接口前面是腾讯 EdgeOne。不带浏览器请求头（例如 Python 默认 User-Agent）会得到
  **HTTP 567**，正文是一个 HTML 页面而不是 JSON。带普通浏览器请求头和
  `Referer: https://www.sporttery.cn/` 时正常返回 gzip 压缩的 JSON。
- 脚本的做法：
  - 发送普通浏览器请求头，接受并解压 gzip。User-Agent 可用环境变量 `ZUCAI_USER_AGENT` 覆盖。
  - 两次请求至少间隔 1.5 秒（跨进程生效）；结果缓存 10 分钟，缓存期内不发请求。
  - 超时、429、5xx：按 2 秒、5 秒、12 秒退避重试，遵守 `Retry-After`。
  - 识别拦截（403、567、或正文是 HTML）：冷却约 8 秒后只再试一次，仍被拦截就停止，
    不再尝试其他接口；6 小时内有缓存则用缓存并在报告里标明。
  - 404、接口报错或解析不出比赛：换下一个接口，并在报告里注明用了备用接口。
- 脚本不做的事：不轮换 IP、不伪造令牌或 Cookie、不执行或破解验证页。
- 代理：脚本用标准库 `urllib`，会读取 `HTTPS_PROXY` 环境变量。海外网络访问官方接口经常被拦截。
- 缓存目录：`ZUCAI_CACHE_DIR`，默认 `~/.cache/zucai-score-predict`。

## 被拦截时的离线办法

用浏览器打开首选接口的完整地址，把页面显示的 JSON 另存为文件，然后：

```bash
python scripts/predict.py --from-file 保存的文件.json
```

## 字段变了怎么排查

退出码 4 时，错误信息会列出实际看到的字段名，原始响应保存在缓存目录的 `unparsed_*.json`。

1. 打开保存的原始响应，找到比赛列表和队名、时间、奖金所在的字段。
2. 在 `scripts/sporttery.py` 里补充候选名：
   - 比赛列表位置：`find_raw_matches`（找不到已知路径时它会全文搜索含主客队字段的对象）。
   - 队名、赛事、时间、编号：`normalize` 和 `_parse_kickoff` 里 `pick(...)` 的候选名。
   - 奖金：`_pool`（奖金所在位置）和 `_parse_crs`（比分键的格式）。
3. 把这份响应放进 `tests/fixtures/`，在 `tests/test_skill.py` 里加一条断言，运行
   `python -m unittest discover -s tests`。
4. 官方赛事改名导致联赛对不上时，重跑 `python scripts/build_model.py` 用新数据重建 `data/model.json`
   （联赛表直接来自历史库，不需要手工别名映射）。
