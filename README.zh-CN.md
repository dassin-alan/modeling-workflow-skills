# modeling-workflow-skills

[CSV 表头空白与重复指标核查](docs/engineering.md) · [CI](https://github.com/dassin-alan/modeling-workflow-skills/actions/workflows/ci.yml)

[English](README.md) | [简体中文](README.zh-CN.md)

一个**非官方**、独立、**离线只读**的数学建模提交前自检 Skill 与 CLI 工具集。

> **重要声明**
> - **非官方工具：** 本项目与任何数学建模竞赛主办方无关，不内置也不复述任何竞赛原文规则。最终提交要求请务必以目标赛事的官方通知为准。
> - **不支持 OCR：** 不对扫描版或纯图片 PDF 执行 OCR。当未安装可选依赖 `pypdf` 或 PDF 可提取文本过少时，工具会返回 `UNKNOWN`（退出码 `3`）或 `REVIEW`（退出码 `1`）。
> - **许可状态：** 本仓库当前未附带新的许可证文件，许可方案由仓库所有者后续决定。详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

所有检查均被跳过时，整体状态为 UNKNOWN。consistency 可单独比对结构化指标，all 还会检查 PDF。空白页和提取失败的页面需要人工核对。报告中可能保留未命中规则的姓名或项目标签，对外分享前请检查。

## Paper Trace · 论文里的 80% 能复算出来吗？

正文和台账都写着 80%。打开[源表](examples/paper-trace/wrong-denominator/counts.csv)，A 组两行分别是 50 次中成功 30 次、50 次中成功 34 次。把分母换成 80 就改变了统计口径。按全部尝试计算，结果是 **64%**。

![A 组共尝试 100 次，成功 64 次](examples/paper-trace/reproducible-paper/response.svg)

在仓库根目录使用 Python 3.12 及以上版本，只需标准库。第一条命令故意演示失败，预期退出码为 2。

~~~sh
python skills/paper-claim-audit/scripts/check.py --root examples/paper-trace/wrong-denominator
python skills/paper-claim-audit/scripts/check.py --root examples/paper-trace/reproducible-paper --format json
~~~

第一份报告把 `C1` 定位到 Results 第 5 行。正文与台账一致，源表摘要也匹配，但复算发现 `count_mismatch`。第二份报告还会复算中位数、均值与分位数。

| [合成交接包](examples/paper-trace) | 预期状态与退出码 | 证据 |
| --- | --- | --- |
| `wrong-denominator` | BLOCKED · 2 | 源表为 64/100，台账为 64/80 |
| `stale-figure` | BLOCKED · 2 | 图 F1 仍使用旧输入 |
| `duplicate-claim` | BLOCKED · 2 | 两条台账记录共用 C1 |
| `unclear-scope` | REVIEW · 1 | 数值相符，统计范围缺少说明 |
| `missing-source` | UNKNOWN · 3 | 两处正文均匹配，仅一条主张可复算 |
| `reproducible-paper` | PASS · 0 | 四条主张复算一致，一张图的来源摘要相符 |

对同一份交接包运行下面两条命令。第一次只检查包内材料，退出码为 3。第二次补齐外部冻结来源，两条主张都能复算，退出码为 0。

~~~sh
python skills/paper-claim-audit/scripts/check.py --root examples/paper-trace/missing-source
python skills/paper-claim-audit/scripts/check.py --root examples/paper-trace/missing-source --sources examples/paper-trace/frozen-inputs
~~~

可对照[标记正文](examples/paper-trace/reproducible-paper/paper.md)、[主张台账](examples/paper-trace/reproducible-paper/trace.json)与[格式说明](skills/paper-claim-audit/references/format.md)。[独立 Skill](skills/paper-claim-audit/SKILL.md) 核对显式 Markdown 标记、CSV 和 JSON 数据行及制图来源。统计口径是否合理、图面是否正确仍需人工复核。下方提交预检工具保留原有命令和输入格式。

## 功能概览

- **项目结构与 AI 披露检查（`project`）**：校验必交目录、必交文件、命名规范（系统垃圾文件、临时前缀、草稿/副本标记）、符号链接阻断、`ai_disclosure.json` 结构校验，以及配置文本文件中的匿名线索扫描（脱敏输出，不回显匹配原文）。
- **PDF 文档检查（`paper`）**：只读校验 `%PDF-` 文件头、加密检测、可选 `pypdf` 页数范围、可提取文本密度（纯图片 PDF 标为 `REVIEW` 并提示无 OCR）、元数据字段及正文匿名线索扫描（严格脱敏）。
- **一致性与过期检测（`consistency`）**：核对 `paper/claims.json` 及论文文本内指标与 `results/metrics.json`、`results/summary.csv` 是否一致，交叉比对 JSON 与 CSV，检查 `figures/` 与 `attachments/` 清单（缺失、空文件、SHA-256 重复、未登记孤立文件），验证 `results/run_manifest.json` 输入/代码/输出摘要及 Python 版本漂移，禁止越根路径读取。
- **ZIP 压缩包安全检查（`archive`）**：仅读取 ZIP 中央目录与条目元数据，**绝不解压或释放任何条目**。阻断路径穿越（Zip Slip、`..`、绝对/盘符/UNC 路径）、符号链接/特殊文件模式、禁入文件名/扩展名、重复条目、超大声明体积与异常压缩比；加密条目返回 `UNKNOWN`，大小写冲突与嵌套压缩包返回 `REVIEW`。
- **可独立拷贝的 Skill 目录**：`skills/modeling-submission-check/` 不依赖仓库外部代码，可直接拷贝至任意支持 Skill 的本地目录使用。

## 项目架构

```text
modeling-workflow-skills/
├── skills/
│   ├── paper-claim-audit/           # Paper Trace
│   └── modeling-submission-check/   # 可独立拷贝的 Skill
│       ├── SKILL.md
│       ├── agents/openai.yaml
│       ├── scripts/
│       │   ├── check.py             # CLI 入口、规则模板加载与报告生成
│       │   ├── documents.py         # PDF 文件头/可选 pypdf 检查与匿名脱敏
│       │   ├── consistency.py       # 指标核对、图表附件与运行摘要过期检查
│       │   └── archive.py           # 只读不解压 ZIP 安全检查
│       └── references/
│           ├── profiles.json        # 内置可定制规则模板
│           ├── report-schema.json   # JSON 报告结构 Schema（Draft 2020-12）
│           └── troubleshooting.md
├── examples/
│   ├── paper-trace/                 # Paper Trace
│   ├── valid-project/               # 合成一致示例
│   ├── missing-evidence/            # 合成缺失证据示例
│   └── inconsistent-results/        # 合成指标冲突、重复图与摘要过期示例
├── docs/
│   ├── workflow.md
│   ├── configuration.md
│   └── upstream-skills.md
└── tests/                           # stdlib unittest 单元与 CLI 测试
```

## 快速开始

需要 **Python 3.12+**。核心功能仅依赖 Python 标准库；如需 PDF 页数、正文与元数据检查，可自行在本地环境准备可选依赖 `pypdf`。

```bash
# 检查运行环境与可选依赖（明确标注无 OCR）
python skills/modeling-submission-check/scripts/check.py doctor --format json

# 检查目录结构、命名规范、AI 披露与文本匿名线索
python skills/modeling-submission-check/scripts/check.py project --root examples/valid-project

# 检查 PDF（未安装 pypdf 时返回 UNKNOWN/3，不会误报 PASS）
python skills/modeling-submission-check/scripts/check.py paper --file paper/submission.pdf --root examples/valid-project

# 检查指标一致性、图表附件清单与运行摘要过期情况
python skills/modeling-submission-check/scripts/check.py consistency --root examples/valid-project

# 只读不解压检查 ZIP 归档
python skills/modeling-submission-check/scripts/check.py archive --file <bundle.zip> --format json

# 运行全部检查并可选指定自定义规则模板
python skills/modeling-submission-check/scripts/check.py all --root examples/valid-project --profile default --format json
```

### 退出码语义

| 退出码 | 状态 | 含义 |
| --- | --- | --- |
| `0` | `PASS` | 所有已执行检查均通过，无告警或遗漏。 |
| `1` | `REVIEW` | 无阻断项或未验证必查项，但存在需人工复核的提示。 |
| `2` | `BLOCKED` | 缺失必交项、指标冲突、不安全路径/压缩包、非法输入或规则模板错误。 |
| `3` | `UNKNOWN` | 检查未能完成（如缺少 `pypdf`、PDF 或 ZIP 条目加密、源数据不可解析）。 |

状态优先级：`BLOCKED` > `UNKNOWN` > `REVIEW` > `PASS`。

## 合成示例

全部示例均为纯合成数据，不含任何真实竞赛数据或私密材料：

- `examples/valid-project`：符合 `default` 模板；运行 `code/run_demo.py` 可复现 `results/metrics.json`（`mae: 0.92`、`rmse: 0.9695`、`sample_count: 5`），并与 `results/summary.csv`、`paper/claims.json` 和 `results/run_manifest.json` 一致。
- `examples/missing-evidence`：故意缺失 `paper/submission.pdf`、`ai_disclosure.json`、`results/run_manifest.json` 及清单引用的 `figures/fig_missing.svg`。
- `examples/inconsistent-results`：包含指标冲突（`mae`）、重复 SVG 资产、输入文件 SHA-256 过期、Python 次版本漂移，以及 `attachments/notes.txt` 中的占位匿名线索（报告中严格脱敏，不回显原文）。

## 运行测试

```bash
python -m unittest discover -s tests -v
```

提交预检测试会复用 `.test-tmp` 下的目录。在同一份工作副本中，请按顺序运行不同版本的 Python 测试。

测试完全离线运行，仅使用标准库 `unittest`，测试结束后自动清理临时目录。覆盖中文空格路径、越根阻断、Zip Slip、符号链接、异常压缩比不解压阻断、匿名线索脱敏、模拟 `pypdf` 解析、未检查 PDF 返回 `UNKNOWN`、自定义规则模板与 Skill 独立拷贝运行。

## 文档索引

- [工作流与状态语义](docs/workflow.md)
- [配置与自定义规则模板](docs/configuration.md)
- [Skill 独立集成说明](docs/upstream-skills.md)
- [故障排查手册](skills/modeling-submission-check/references/troubleshooting.md)
- [变更日志](CHANGELOG.md)
- [第三方说明](THIRD_PARTY_NOTICES.md)

## 已知限制

- **不支持 OCR**：纯图片/扫描 PDF 需人工复核。
- **启发式匿名检测**：正则与自定义词表可能误报或漏报（如嵌入图片中的文字）。
- **仅检查 ZIP 头部元数据**：为避免解压异常项或压缩炸弹，不执行成员 CRC 解压校验。
- **文本内指标匹配范围有限**：仅匹配已知指标键与常见连接符（`=`、`:`、`is`、`was`、`of`、`为`、`是`）；复杂排版表格建议导出到 `paper/claims.json`。
- **内置模板非官方规则**：`profiles.json` 为通用可自定义模板，不代表任何具体赛事官方要求。

标记紧跟完整数值和单位。百分号置于注释后会改变读者看到的比例，现按 display_mismatch 阻断。复杂公式仍需人工核对。
