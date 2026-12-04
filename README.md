# zucai-score-predict

竞彩足球玄学比分预测 skill：从中国体彩官方接口取在售比赛，逐场排盘，分级断语后每场给 4 个比分，输出一份 Markdown 分析报告。
按 Agent Skills 规范组织（`SKILL.md` + 脚本），只依赖 Python 3.9+ 标准库，无第三方依赖。

## 断语方法（分级融合）

1. **排盘**：主队名数取上卦、客队名数取下卦（梅花易数），另排日柱、月令、月相。
2. **断方向（分级）**：
   - 官方胜平负赔率**强弱分明**（最低赔率/次低 ≤ 0.7，约七成场次）→ 方向随赔率热门；
   - 赔率**接近或未开售** → 随卦象：主队为体，比和断平向，用生体/体克用断主胜向，体生用/用克体断客胜向。
3. **断比分**：方向内取该联赛、该方向实际赛果的历史最常见比分（向全局收缩），另配一手全局最稳比分作「退守」。
4. **历史库与线上同源**：队名都是官方中文名（简称），由 `scripts/fetch_history.py` 从官方接口采集，
   与 [lottery_lab](https://github.com/ahui-ABC/lottery_lab) 项目的 jc_matches 同源同构。

每场报告都会写明方向来自市场还是卦象——卦象只处理市场说不清的三成场次。

## 回测结果（每场 4 个比分，验证窗 2026-06 之后 1,993 场）

| 方案 | 命中率 | 不同比分组合数 | 最高频组合占比 |
|---|---:|---:|---:|
| **v3 分级融合（现行）** | **38.6%** | 9 | 59% |
| 恒猜全局最常见 4 比分 | 33.6% | 1 | 100% |
| 全市场方向 | 39.5% | 6 | 63% |
| 纯卦象方向（v2） | 31.3% | 9 | 41% |
| 古法直断（体用生克定三比分） | 20.9% | 4 | 40% |

- 首次跑赢「什么都不做」基线（+5.0pt ≈ 3.3σ），提升**全部来自官方赔率里的信号**；
- 卦象部分没有可测量的预测能力——这一点按数据如实写进报告与文档；
- 选型与验证分窗（阈值和 k 在 2025-07 之后的选型窗上定，验证窗只核对），避免在留出集上挑参数；
- 细节见 [`references/backtest.md`](references/backtest.md)。

## 安装

把整个目录复制到所用 agent 的 skills 目录：

- Claude Code：`~/.claude/skills/`（个人）或项目里的 `.claude/skills/`；
- 其他支持 Agent Skills 的工具：位置以该工具的文档为准；
- 不支持 skills 的 agent：把目录放进工作区，让它先读 `SKILL.md` 再运行脚本。

## 直接使用

```bash
python scripts/predict.py --out report.md      # 全部在售比赛，Markdown 报告
python scripts/predict.py --date 2026-12-03    # 只看某竞彩销售日
python scripts/predict.py --league 英超 --match 周四002
python scripts/predict.py --direction-mode guaxiang   # 纯卦象模式（默认 auto＝分级断语）
python scripts/predict.py --format json        # 结构化输出
```

全部参数、退出码和出错处理见 [`SKILL.md`](SKILL.md)。官方接口有限速与 WAF 拦截，
脚本已内置跨进程限速、缓存和退避重试，**不要**绕开脚本直接高频请求。

## 数据与回测（lottery_lab 同源）

```bash
python scripts/fetch_history.py                        # 采集 2021-01-01 至昨天的赛果（限速约 20 分钟）
python scripts/backtest.py --holdout-from 2026-06-01   # 验证窗回测
python scripts/build_model.py                          # 全量重建 data/model.json
```

- 采集只走 `getUniformMatchResultV1` 列表接口（自带全场比分），约 500 次请求拿到 2.5 万场，
  比 lottery_lab 按日逐场回填少两个数量级的请求；`--db` 可写入 lottery_lab 兼容的 SQLite。
- `backtest.py --db` 可直接回测已有 lottery_lab 数据库。

## 项目结构

```
SKILL.md                    # agent 入口：用法、参数、退出码、交付要求
README.md
scripts/
  predict.py                # 入口：取在售比赛 → 排盘 → 断语 → 报告
  sporttery.py              # 官方接口客户端（限速/缓存/重试/拦截识别）
  xuanxue.py                # 排盘（干支、月令、月相、梅花易数）
  model.py                  # 查表模型：分级断语 + 方向内比分分布
  report.py                 # Markdown 报告渲染
  fetch_history.py          # 历史赛果采集
  backtest.py               # 回测（命中率 + 多样性 + 基线对照）
  build_model.py            # 重建 data/model.json
data/
  model.json                # 全局/联赛比分分布、分方向比分分布、回测摘要
  jc_history.csv.gz         # 采集的原始赛果（2.6 万场）
references/
  backtest.md               # 两窗回测方法与结论
  sporttery-api.md          # 官方接口字段与拦截排查
tests/                      # 离线测试（不联网）
```

## 测试

```bash
python -m unittest discover -s tests
```

## 声明

本工具是玄学娱乐，断语不构成购彩建议；命中率提升来自官方赔率，长期期望仍由返奖率决定。理性购彩，量力而行。
