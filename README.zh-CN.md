# System-Xray v2.0（系统病理学诊断框架）

*[English README](README.md)*

一套**七维度**复杂系统结构诊断框架——适用于企业、政府/国资机构、市场、平台生态、地缘政治实体，以及**关系系统**（系统本身即多方互动格局，如战略对抗、冲突、联盟与出口管制博弈）。面向 **Google Antigravity**（及兼容 Skill 宿主）原生重构，采用**「重感知采集 + 锐利透镜 + 轻确定性管道」**架构。

> **设计哲学与诚实边界**：本工具的目标不是用复杂算术伪装“绝对真相”，而是把表层叙事还原为底层结构——通过多源异质采集、原文核验、竞争假说对冲与可证伪预测，让**真正驱动系统命运的 2–3 个病灶**与**关键未知边界**同时清晰可见。

## 核心能力（v2.0）

- **七维认知透镜 + 关系系统重诠释**：边界结构（D1）、激励机制（D2）、信息与反馈（D3）、演化能力（D4）、合法性与叙事（D5）、耦合与依赖（D6）、权力结构（D7）；对 `relational` 系统按「互动可管理性」重诠释七维。
- **多源深挖与真实联网核验（`agent/tools/collector.py`）**：
  - 探测并衔接本机 `defuddle`、`agent-reach`、`xreach`、`gh`、`yt-dlp` 等工具，经 SSRF 护栏提取 800–1,200 字原文核心段落，避免 200 字截断导致的主从方向反转；
  - `--verify-sources` 真实联网探活并核对页面标题与关键数字，取代口头自报；
  - `normalize_url` 自动剥离 `www.` 与追踪参数（`utm_*` / `fbclid` / `spm` 等）执行规范去重。
- **跨语种双语查询规划（`agent/tools/query_generator.py`）**：支持 6 种本地语言（中/阿/波/俄/日/韩），通过 `--name-en` / `--name-zh` / `--aliases-json` 注入对应语种实体名，月初（1–10 日）自动启用滚动 30 天双月窗口。
- **聚焦深度分析 + 轻量 S0 正确性原子**：
  - 按断言类型区分过期阈值（`officeholder` 7 天 vs `charter_rule` 730 天）与系统节奏（快变 2 天 / 常规 30 天）；
  - 预测区分**发生型 (`occurrence`)** 与 **持续型 (`persistence`)** 对称时序裁定，杜绝提前确认/提前证伪谬误；
  - 55 个校准历史类比案例（含 2024–2026 AI 算力生态、基础模型治理、中美出口管制与地方国资转型案例）。
- **选项 1 一键确定性交付（`agent/tools/render_html.py`）**：模型只专注写好 **1 篇深度 Markdown 主稿 + 1 份精简 JSON**，由 Python 编译器零 LLM 参与生成**离线自包含 Brookings 智库版 HTML**（内嵌七维 SVG 雷达图、评分徽章、预测卡片与折叠信源审计）及研究素材 MD。

## 安装与使用

### 前置条件
- Python 3.10+（全部核心工具仅依赖 Python 标准库，无需 `pip install`）
- 可选增强采集 CLI（有则自动启用）：`defuddle`、`agent-reach`、`xreach`、`gh`、`yt-dlp`

### 挂载为 Antigravity 单一真源 Skill

```bash
git clone https://github.com/Eleven1111/system-xray.git ~/Claudecode/system-xray
cd ~/Claudecode/system-xray
./scripts/sync_skill.sh
```

`scripts/sync_skill.sh` 会自动备份已有目标目录，并将 `~/.gemini/config/plugins/user-skills/skills/system-xray` 软链指向仓库根目录，杜绝多副本失步。输出目录默认读取环境变量 `SYSTEM_XRAY_OUTPUT_DIR`（未设置时回退到本机 Obsidian `System Pathology` 目录）。

### CLI 参考

```bash
# 能力探测与双语查询生成
python3 -m agent.agent --capabilities
python3 -m agent.agent --list-types
python3 -m agent.agent -s "字节跳动" -t private_company --name-en "ByteDance" --queries-only

# 网页正文提取与真实联网核验
python3 -m agent.agent --fetch "https://example.com/article"
python3 -m agent.agent --verify-sources --input tmp/sx_brief.json --sample 4

# 启发式引擎、断言分诊与实体别名归并
python3 -m agent.agent --danger-zones --input tmp/sx_scores.json
python3 -m agent.agent --ach-score --input tmp/sx_ach.json
python3 -m agent.agent --causal --input tmp/sx_causal.json
python3 -m agent.agent --triage-claims --input tmp/sx_analysis.json
python3 -m agent.agent --alias "中美AI竞争格局" --canonical "中美AI竞争"

# 一键确定性打包交付（JSON + MD 主稿 + 离线 HTML + 研究素材 MD）
python3 -m agent.agent -s "字节跳动" -t private_company --export-bundle \
  --input tmp/sx_report.md --analysis-file tmp/sx_analysis.json \
  --brief-file tmp/sx_brief.json --title "主标题：副标题"
```

## 输出结构

每次 `--export-bundle` 落盘四份对齐产物：

| 文件 | 格式 | 用途 |
|---|---|---|
| `~/.system_pathology/data/{system}/{YYYYMMDD}.json` | JSON | 结构化底稿（支持跨别名历史对比与预测校准） |
| `{date} {name} 系统诊断.md` | Markdown | 作品级深度叙事主稿（分层阅读 + 反顾问腔） |
| `{date} {name} 诊断报告.html` | HTML | `render_html.py` 确定性编译的离线智库报告（含内联 SVG 雷达图与折叠信源审计） |
| `{date} {name} 研究素材.md` | Markdown | 合并后的原始信源清单、矛盾信号与覆盖缺口 |

## 目录结构

```text
system-xray/
├── SKILL.md                          # 精简 Skill 入口（≤180 行）
├── scripts/
│   └── sync_skill.sh                 # Antigravity Symlink 单一真源挂载脚本
├── agent/
│   ├── agent.py                      # 统一 CLI 入口
│   ├── prompts/
│   │   ├── system.md                 # Antigravity 原生 Orchestrator 调度与写作规范
│   │   ├── researcher-base.md        # 高自主调查员（1-2 跳顺藤摸瓜 + 正文深取）
│   │   ├── researcher-sources.md     # 6 种本地语言信源分级表
│   │   └── researcher-modes.md       # Round 2 补查与对抗式 fact_check 模式
│   ├── store/
│   │   └── db.py                     # 原子版本化持久化、aliases 归一化、v3 硬校验、跨期未决预测账本
│   └── tools/
│       ├── collector.py              # SSRF 安全抓取（HTML/PDF）、分段读取、本地 PDF 页码提取、链接探活
│       ├── query_generator.py        # 双语实体别名触发、月初滚动窗口、一手信源目录与轻量种子查询
│       ├── render_html.py            # 展示层全集（HTML/CSS/SVG 雷达图/链接探活审计）+ 原子 export_bundle
│       ├── history_compare.py        # 跨期对比、同类型可选类比、对称预测校准（含 inconclusive）、分型风险先验
│       ├── ach_score.py              # 可选启发式 ACH 排序（含全假说鉴别力与 untestable 置底）
│       └── causal_graph.py           # 可选启发式拓扑闭环与一跳处方方向冲突检查
├── references/
│   ├── workflow-and-templates.md     # 七维检查表、关系系统重诠释与理论工具箱
│   ├── scoring-calibration.md        # 7 类系统 × 7 维度 1-5 分锚点案例（支持 null 未知）
│   ├── research-protocol.md          # 统一 T1–T3 分级与多语种采集协议
│   ├── question-banks.md             # 内部人访谈问题库
│   ├── analogy-cases.json            # 55 个校准历史案例（可选参考）
│   └── diagnostic-schema.json        # 与 v3.0 db.py validate_analysis() 严格对齐的 JSON Schema
└── tests/                            # 单元、端到端与变异检查测试套件
```

## License

MIT
