# Git Project Hunting

`git-project-hunting` 是一个面向 Codex Skill 的 GitHub 项目找寻与验证工具。它适合把“帮我找一批符合条件的开源项目”这类任务拆成可重复执行的搜索、去重、克隆、静态审计和证据打包流程。

当前最主要的使用场景是：根据类似 `Fable 5 5个 web项目` 的自然语言需求，连续发现候选仓库，过滤掉已看过或不符合条件的项目，克隆可用项目，在本地启动 Web 服务，截图验证，并输出 `c1..cN` 编号案例目录。

## 核心能力

- 基于 GitHub Search API 搜索仓库，支持关键词、语言、stars、更新时间等查询条件。
- 用 `searched.csv` 和 `rejected.csv` 记录状态，避免重复审查同一个仓库。
- 按必选关键词和排除关键词做候选项目初筛。
- 浅克隆候选仓库，并进行本地静态审计。
- 检查 README、License、包管理文件、危险安装脚本、疑似密钥、动态执行等风险信号。
- 针对 Fable 5 Web 项目，自动启动本地服务、采集截图、计算视觉分数并生成案例包。
- 输出 JSON、CSV、Markdown 报告，方便后续人工复核和批量沉淀。

## 适用场景

适合使用：

- 需要从 GitHub 中找一批满足明确条件的项目。
- 需要保留搜索记录，避免反复看同一批候选。
- 需要先做安全和质量初筛，再决定是否深入运行或学习项目。
- 需要把 Fable 5 Web 项目整理成可展示、可复查的案例目录。

不适合使用：

- 没有目标关键词、数量上限或筛选条件的开放式爬取。
- 需要证明项目绝对安全的正式安全审计。
- 需要直接运行未知仓库中的任意安装脚本、构建脚本或 Docker 文件。

## 目录结构

```text
.
├── SKILL.md
├── agents/
│   └── openai.yaml
├── references/
│   └── audit-policy.md
├── scripts/
│   ├── git_project_hunting.py
│   ├── fable5_web_hunter.py
│   └── capture_evidence.cjs
└── tests/
    ├── test_git_project_hunting.py
    └── test_fable5_web_hunter.py
```

关键文件说明：

- `SKILL.md`：Skill 的触发条件、工作流和使用边界。
- `scripts/git_project_hunting.py`：通用项目搜索、状态记录、克隆和静态审计 CLI。
- `scripts/fable5_web_hunter.py`：面向 `Fable 5 N个 web项目` 的封装入口。
- `scripts/capture_evidence.cjs`：使用 Playwright 采集页面截图并计算展示质量分数。
- `references/audit-policy.md`：审计评分、拒绝原因和报告字段说明。
- `tests/`：覆盖搜索过滤、状态去重、静态审计和 Fable 5 案例打包流程。

## 快速开始

### 1. 通用 GitHub 项目找寻

```bash
python3 scripts/git_project_hunting.py hunt \
  --query 'topic:agent language:TypeScript stars:>100 pushed:>2025-01-01' \
  --must-keyword agent \
  --must-keyword typescript \
  --reject-keyword tutorial \
  --workdir work/git-project-hunting \
  --limit 50
```

该命令会在 `work/git-project-hunting/` 下生成：

```text
work/git-project-hunting/
├── queue.json
├── clone-manifest.json
├── audit-report.json
├── audit-report.md
└── state/
    ├── searched.csv
    └── rejected.csv
```

### 2. Fable 5 Web 项目案例打包

```bash
python3 scripts/fable5_web_hunter.py \
  "Fable 5 5个 web项目" \
  --workdir work/fable5-web \
  --target 5
```

成功后会输出类似结构：

```text
work/fable5-web/
├── summary.json
├── state/
│   ├── searched.csv
│   └── rejected.csv
└── cases/
    ├── manifest.csv
    ├── manifest.json
    ├── c1/
    │   ├── README.md
    │   ├── case.json
    │   ├── source/
    │   └── evidence/
    │       ├── run.log
    │       ├── 01-initial.png
    │       ├── 02-interaction.png
    │       ├── 03-result.png
    │       ├── screenshot.png
    │       └── report.json
    └── c5/
```

### 3. 分步执行搜索、克隆和审计

只搜索并更新状态：

```bash
python3 scripts/git_project_hunting.py search \
  --query 'topic:llm language:Python stars:>200' \
  --must-keyword llm \
  --state-dir work/git-project-hunting/state \
  --limit 50 \
  --output work/git-project-hunting/queue.json
```

根据队列克隆：

```bash
python3 scripts/git_project_hunting.py clone \
  --queue work/git-project-hunting/queue.json \
  --dest work/git-project-hunting/repos \
  --manifest work/git-project-hunting/clone-manifest.json
```

对已克隆仓库做静态审计：

```bash
python3 scripts/git_project_hunting.py audit \
  --manifest work/git-project-hunting/clone-manifest.json \
  --output work/git-project-hunting/audit-report.json \
  --markdown work/git-project-hunting/audit-report.md
```

## 状态文件

`state/searched.csv` 记录每轮新处理过的候选，包括查询语句、仓库名、链接、匹配关键词、处理决策和原因。

`state/rejected.csv` 记录被拒绝的候选，包括关键词不匹配、克隆失败、分数过低、高危发现过多、运行验证失败等原因。

持续迭代同一批任务时，保留同一个 `workdir/state/` 可以显著减少重复劳动。

## Fable 5 验收规则

Fable 5 Web 案例打包默认采用更严格的准入条件：

- 仓库元信息必须直接出现 `Fable 5`、`Fable5`、`Claude Fable 5` 或 `claude-fable-5`。
- 候选项目应当像一个可运行的 Web app、游戏、Demo、仪表盘、可视化工具或交互项目。
- 接受的案例必须能启动本地 Web 服务。
- 必须成功生成 `evidence/screenshot.png`。
- 截图和 DOM 信号需要达到最低视觉分数。
- 未通过验证的项目会写入 `state/rejected.csv`，对应案例目录会被移除。

## 安全边界

通用 `audit` 流程只做静态审计，不运行候选仓库中的安装、测试、构建、Docker 或 shell 脚本。

Fable 5 Web 打包为了验证页面，会尝试安装依赖、启动本地服务并截图。因此建议：

- 始终使用明确的 `--target`、`--limit` 或 `--attempt-limit`。
- 在独立 `workdir` 中运行。
- 只对已通过关键词和元信息过滤的候选运行验证。
- 对 `run.log`、`report.json` 和静态审计结果进行人工复核。

## 测试

```bash
python3 -m unittest discover -s tests
```

测试覆盖：

- fixture 搜索和关键词过滤。
- `searched.csv` / `rejected.csv` 状态去重。
- 本地仓库克隆和静态审计。
- Fable 5 Web 项目案例生成、截图和 manifest 输出。

## 维护建议

- 修改审计评分或拒绝阈值前，先阅读 `references/audit-policy.md`。
- 新增危险模式检测时，同步补充测试 fixture。
- 调整 Fable 5 验收逻辑时，确认 `test_fable5_web_hunter.py` 仍能覆盖成功路径和拒绝路径。
- 不要把 `work/`、候选仓库源码或截图产物提交到 Skill 仓库。
