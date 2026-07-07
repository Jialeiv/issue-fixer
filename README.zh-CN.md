# issue-fixer

[English](README.md) | **中文**

信号驱动的自动修复框架:**发现 → 诊断 → 打补丁 → 开 PR**,全程带人工审批闸门。

一条监控信号(或手工建的 issue)描述一个症状;issue-fixer 拉取该 issue,从它的执行
trace 复原故障,让 LLM 给出结构化诊断,在隔离工作区里应用建议改动,跑你的验证套件,
**只有**全绿才开一个 **draft** PR 交人工审核。**任何东西都不会自动合并**。

## 架构

```mermaid
flowchart TB
    subgraph SIG["信号层(上游)"]
        SRC["SignalSource.poll()<br/>内置: prometheus<br/>插件: 你的 APM / 日志"] --> JUDGE["judge: 硬规则闸<br/>+ is_code_bug + 严重度"]
        JUDGE --> FILE["建 needs-review issue"]
    end
    FILE -.-> TRACKER[("issue tracker<br/>GitHub via gh")]
    TRACKER --> ORCH
    subgraph FIX["Fixer (orchestrator.py)"]
        ORCH["拉取 backlog issue"] --> PARSE["body_parser<br/>+ trace_resolver"]
        PARSE --> DIAG["diagnoser<br/>(LLM → DiagnosisReport JSON)"]
        DIAG --> CONF{"置信度 ≥ 阈值?"}
        CONF -- "否" --> CMT["在 issue 上评论, 停止"]
        CONF -- "是" --> PATCH["patcher (隔离工作区<br/>应用改动)"]
        PATCH --> VALID["validator<br/>(锚点 / diff 大小)"]
        VALID --> VERIFY["verifier<br/>(跑你的测试套件)"]
        VERIFY -- "红" --> CMT
        VERIFY -- "绿" --> MR["mr_builder → draft PR"]
    end
    MR --> REVIEW["人工审核 + 合并"]
    ORCH -.-> OBS["observability<br/>(每次尝试 1 个 OTel span)"]
    DIAG -.-> OBS
    VERIFY -.-> OBS
```

## 工作原理

1. **信号层**(`signals/`)——`SignalSource` 轮询后端、产出 `CandidateSignal`;judge 只
   保留「能用代码修」的(见 [`signals/README.md`](signals/README.md)),建成 needs-review issue。
2. **拉取 + 解析**(`orchestrator.py`/`body_parser.py`/`trace_resolver.py`)——读 `backlog`
   状态的 issue,按项目的 `IssueContract` 解析正文,加载引用的执行 trace。
3. **诊断**(`diagnoser.py`)——LLM(默认本地 `claude` CLI)返回严格 JSON 的
   `DiagnosisReport`:根因、证据引用、置信度、建议改动。低于 `draft_threshold` 只评论。
4. **打补丁 + 校验**(`patcher.py`/`validator.py`)——在隔离工作区应用改动;锚点无效或
   diff 过大则拒绝。
5. **验证**(`verifier.py`)——跑项目声明的必需(及可选)验证步骤。红 → 评论,不开 PR。
6. **开 PR**(`mr_builder.py`)——建分支、提交、推送,经 `gh` CLI 开一个 **draft** PR 并
   回链到来源 issue。由人工审核合并。

每次尝试发一个 OTel span(`observability.py`)。

## 扩展点

| 缝 | 位置 | 怎么替换 |
|---|---|---|
| **信号源** | `signals/registry.py` + `issue_fixer.signal_sources` entry points | 内置 `prometheus`;把你的 APM / 日志 / 告警源做成插件注册(工厂 `(entry, *, service) -> SignalSource`)。 |
| **Issue/PR 后端** | `fixer/issue_source.py`(`GitHubIssueSource`,走 `gh`) | 实现同样方法面(`get`/`list_backlog`/`comment`/`create_issue`/`create_mr`)即可接 GitLab/Gitea/内部 tracker。 |
| **诊断模型** | `fixer/diagnoser.py` | 默认本地 `claude` CLI;换成任意能返回该 JSON schema 的模型。 |
| **验证** | 项目配置 `verification:` | 声明你自己的必需/可选 shell 步骤。 |

## 快速开始

```bash
python3.11 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -m "not live_llm" -q     # 154 个测试

# 1) 信号扫描 → needs-review issue(dry-run 打印草稿)
fixer-signal-scan --config myproject.yaml

# 2) fixer pass:拉 backlog issue → 诊断 → 打补丁 → draft PR(dry-run)
fixer-run --config myproject.yaml --dry-run
```

依赖:Python 3.11+;issue/PR 后端需 `gh` CLI(先 `gh auth login` 一次);诊断需 PATH 上有
`claude` CLI。

## 配置

项目配置 yaml 声明:目标仓、issue contract(解析器依据的小节标题 + trace-id 正则)、验证
步骤、fix contract(分支前缀、PR 目标、draft 阈值、diff 上限)。完整带注释示例见
[`config.example.yaml`](config.example.yaml) 与
[`tests/fixtures/project_configs/legacy.yaml`](tests/fixtures/project_configs/legacy.yaml),
`signals:` / `signal_judge:` 段见 [`signals/README.md`](signals/README.md)。

## License

MIT —— 见 [LICENSE](LICENSE)。
