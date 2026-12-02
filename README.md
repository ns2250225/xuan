# zucai-score-predict

竞彩足球玄学比分预测 skill：从中国体彩官方接口取在售比赛，逐场排盘，每场给 3 个比分，输出 Markdown 分析报告。
按 Agent Skills 规范组织（`SKILL.md` + 脚本），只依赖 Python 3.9+ 标准库。

## 安装

把整个 `zucai-score-predict` 目录复制到所用 agent 的 skills 目录：

- Claude Code：`~/.claude/skills/`（个人）或项目里的 `.claude/skills/`。
- 其他支持 Agent Skills 的工具：放到它规定的 skills 目录，位置以该工具的文档为准。
- 不支持 skills 的 agent：把目录放进工作区，让它先读 `SKILL.md` 再运行脚本。

## 直接使用

```bash
python scripts/predict.py --out report.md
```

参数、退出码和出错处理见 `SKILL.md`；命中率和局限见 `references/backtest.md`。

## 测试

```bash
python -m unittest discover -s tests
```
