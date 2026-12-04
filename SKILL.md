---
name: zucai-score-predict
description: 用玄学排盘（干支、五行、梅花易数）预测中国体彩竞彩足球的比分，体用生克断方向后每场给出 3 个比分并生成 Markdown 分析报告；比赛和固定奖金取自中国体育彩票官方接口。当用户要预测足彩/竞彩足球比分、要今天或某天在售比赛的比分预测、要“玄学”或“排盘”分析球赛、或要一份竞彩足球分析报告时使用。
---

# 竞彩足球玄学比分预测

对中国体彩竞彩足球当前在售的比赛逐场排盘，先以体用生克断方向（主胜向/平向/客胜向），
再按方向给出 3 个比分，输出一份 Markdown 分析报告。
全部逻辑在 `scripts/predict.py` 里，只需要 Python 3.9+，没有第三方依赖。

## 断语怎么来的

1. 排盘：主队名数取上卦、客队名数取下卦（梅花易数），另排日柱、月令、月相（`scripts/xuanxue.py`）。
2. 断方向：主队为体、客队为用——比和断平向，用生体/体克用断主胜向，体生用/用克体断客胜向。
   不同卦象断出不同方向，这是各场比分不再雷同的原因。
3. 断比分：方向内取该联赛历史最常见的比分（向全局收缩），另配一手全局最稳比分作退守；
   退守手在报告里标注「退守」。
4. 历史库与线上队名同源：都是官方中文名（简称），由 `scripts/fetch_history.py` 从官方接口采集，
   与 lottery_lab（https://github.com/ahui-ABC/lottery_lab）项目同源同构。

## 运行

在 skill 目录下执行（系统里是 `python3` 就换成 `python3`）：

```bash
python scripts/predict.py --out report.md
```

报告同时打印到标准输出。常用参数：

| 参数 | 作用 |
|---|---|
| `--date 2026-12-03` | 只看该竞彩销售日（官方的 businessDate，不是开赛日） |
| `--league 英超` | 只看该赛事，名称用官方写法 |
| `--match 周四002` | 只看一场 |
| `--limit 10` | 最多输出多少场 |
| `--market-hint` | 方向改由官方胜平负赔率最低项决定（非玄学，见回测对照） |
| `--format json` | 输出结构化 JSON，供程序或其他 agent 读取 |
| `--refresh` | 忽略 10 分钟缓存，重新请求官方接口 |
| `--from-file 文件.json` | 不联网，读取已保存的官方接口 JSON |

不要自己另写代码去请求官方接口，也不要循环重试：脚本已经做了限速、缓存和重试，
绕过它直接高频请求会触发官方的访问拦截。

## 把结果交给用户

- 把报告原样给用户，可以在前面加一两句总结；用户只问某一场时，只摘那一场。
- 保留报告里“先看这个”一节的内容。回测显示：断语方向模型在留出集上的三比分命中率约 27.0%，
  每场都猜 1-1/1-0/2-1 是 29.1%——方向断语没有可测量的预测能力，还略低于恒猜，
  它的价值是每场断语不同；不要把断语说成有把握的预测，也不要承诺命中或盈利。
- 比分列表末尾标「退守」的一手是全局最稳比分，不是方向断语的结果；转述时不要混淆。
- “官方比分奖金最低三项”是官方数据的原样排序，不是模型输出，转述时不要混在一起。
- 用户问命中率、方法、多样性或局限时，读 `references/backtest.md`。

## 出错时

脚本用退出码说明情况，错误详情在标准错误输出里：

| 退出码 | 含义 | 怎么办 |
|---|---|---|
| 0 | 成功 | — |
| 2 | 没有符合条件的在售比赛 | 告诉用户当前没有比赛，或放宽筛选条件 |
| 3 | 官方接口被拦截或网络不可用 | 把错误输出里的处理办法转给用户（稍后再试、换网络或设置代理、浏览器另存 JSON 后用 `--from-file`）；不要立即重试 |
| 4 | 官方接口字段结构变了 | 读 `references/sporttery-api.md`，按其中步骤更新字段候选名后重跑 |

报告开头如果出现“缓存数据”或“已改用备用接口”的提示，转告用户。

## 数据与回测

| 命令 | 作用 |
|---|---|
| `python scripts/fetch_history.py` | 采集 2021-01-01 至昨天的官方历史赛果到 `data/jc_history.csv.gz`（限速约 20 分钟；`--db` 可同时写 lottery_lab 兼容的 SQLite） |
| `python scripts/backtest.py` | 跑留出回测（命中率 + 多样性 + 基线对照；`--db` 可直接回测 lottery_lab 的 jc_matches 库） |
| `python scripts/build_model.py` | 用全量历史重建 `data/model.json` 并把回测摘要写进去 |

历史数据更新后按顺序跑这三条；模型表由全量数据重建，回测摘要只作展示。

## 文件

- `scripts/predict.py`：入口。`scripts/sporttery.py`：官方接口客户端。`scripts/xuanxue.py`：排盘。
  `scripts/model.py`：查表模型与建表。`scripts/report.py`：报告渲染。
- `scripts/fetch_history.py`：历史赛果采集。`scripts/backtest.py`：回测。`scripts/build_model.py`：重建模型表。
- `data/model.json`：由官方历史赛果（2021 年至今）导出的全局/联赛比分分布与分方向比分分布。
- `data/jc_history.csv.gz`：采集到的原始赛果（回测与重建表的输入，lottery_lab jc_matches 同构字段）。
- `references/backtest.md`：回测方法、命中率、多样性、局限。`references/sporttery-api.md`：接口、字段、拦截表现和排查步骤。
- `tests/`：离线测试，`python -m unittest discover -s tests`。
