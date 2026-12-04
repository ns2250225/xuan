# zucai-score-predict

竞彩足球玄学比分预测 skill：从中国体彩官方接口取在售比赛，逐场排盘，分级断语（赔率强弱分明随市场、势均力敌随卦象）后每场给 4 个比分，输出 Markdown 分析报告。
按 Agent Skills 规范组织（`SKILL.md` + 脚本），只依赖 Python 3.9+ 标准库。

验证集（2026-06 之后 1,993 场）上 4 比分命中率约 38.6%，恒猜基线 33.6%——提升全部来自官方赔率里的信号，
卦象部分没有预测能力，这个 skill 把这一点量化给你看（见 `references/backtest.md`）。

## 安装

把整个 `zucai-score-predict` 目录复制到所用 agent 的 skills 目录：

- Claude Code：`~/.claude/skills/`（个人）或项目里的 `.claude/skills/`。
- 其他支持 Agent Skills 的工具：放到它规定的 skills 目录，位置以该工具的文档为准。
- 不支持 skills 的 agent：把目录放进工作区，让它先读 `SKILL.md` 再运行脚本。

## 直接使用

```bash
python scripts/predict.py --out report.md
```

参数、退出码和出错处理见 `SKILL.md`；命中率、多样性和局限见 `references/backtest.md`。

## 数据与回测（lottery_lab 同源）

历史赛果来自官方 `getUniformMatchResultV1` 接口（与 [lottery_lab](https://github.com/ahui-ABC/lottery_lab)
项目的 jc_matches 同源同构，队名为官方中文名）：

```bash
python scripts/fetch_history.py                        # 采集 2021-01-01 至昨天（限速约 20 分钟；--db 可写入 lottery_lab 兼容 SQLite）
python scripts/backtest.py --holdout-from 2026-06-01   # 验证窗回测：命中率 + 多样性 + 基线（--db 可直接读 lottery_lab 的库）
python scripts/build_model.py                          # 全量重建 data/model.json
```

## 测试

```bash
python -m unittest discover -s tests
```
