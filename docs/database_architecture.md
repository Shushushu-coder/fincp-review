# 金融消保分层智能审计框架：数据库、版本快照与智能体审计存储规范（V2 · 审计加固收敛版）

> **文档定位**：本规范与 [pipeline_architecture.md](./pipeline_architecture.md)（V2）严格对齐，落实外部架构与工程审计结论：**在 100% 保留“子库版本标记/下发时间/下发部门追踪”与“智能体运行审计账本”核心治理能力的前提下，消除过度工程与全部 7 项 DDL/并发致命风险**。  
> **收敛摘要**：采用 **【Plane A：5 份 Git 静态受控种子 JSON（启动内存加载 + Pydantic 引用强校验，不建冗余数据库表） + Plane B：7 张高内聚零 BLOB SQLite 关系表 + Plane C：外置 Append-Only JSONL 思考轨迹与评测逐例流】** 架构。
> - **为什么 `schema.sql` 精确是 7 张表（而非早期草案的 13 张）**：早期草案中的 4 张静态知识配置表（`regulation_clauses`、`penalty_cases`、`scene_profiles`、`rule_definitions`）已收敛为 Git 版本化 JSON 种子启动内存直载（速度更快、DB 更干净、变更由 Git + SHA-256 追踪）；`submission_revisions` 已扁平合并入不可变版本表 `submissions`（消除循环外键）；`agent_audit_events` 已合并入 `agent_executions.guardrail_summary_json` + 外置 `traces/<exec_id>.jsonl`（消除双写冗余）。因此 `db/schema.sql` 精确实现 **7 张运行态核心表**：`kb_version_snapshots`、`submissions`、`agent_executions`、`audit_findings`、`adjudication_logs`、`opinion_documents`、`eval_runs`。

---

## 一、 三平面收敛存储架构

| 存储平面 | 物理载体 | 承载内容 | 审计加固与减负收益 |
| :--- | :--- | :--- | :--- |
| **Plane A · Git 版本化策略与知识种子** | `backend/seeds/`<br>• `regulations.json`（7 部法规原子条款）<br>• `penalties.json`（实名罚单按业态隔离）<br>• `scenes_and_rules.json`（消费贷策略、规则与豁免先例）<br>• `eval_assertions.json`（冻结断言集 + 独立护栏注入测试） | 静态受控法规、罚单、场景配置、L2 规则算子及黄金评测基准 | 省去 4 张静态配置表的后台导入联调；服务启动时由 `Pydantic v2` 校验结构与 `clause_id` 引用完整性，计算内容 `SHA-256` 并幂等登记基线快照 `KBS-BASELINE-V1` |
| **Plane B · 关系型业务与审计主账本** | `backend/data/fincp_audit.db`<br>（Python 内置 `sqlite3`，`WAL` 模式 + 外键与 `CHECK` 强约束，共 **7 张核心表**） | ① 子库版本标记与部门下发台账（无大 BLOB）；<br>② 扁平不可变版本化送审记录（合并修订版本，消除循环外键）；<br>③ 智能体运行主审计表；<br>④ 审查发现与乐观锁裁决表；<br>⑤ 人工裁决 Diff 飞轮日志；<br>⑥ 意见书门禁与联动失效台账；<br>⑦ 三模式同源评测汇总表 | 保留完整 ACID 事务、版本下发治理与跨维度迎检 SQL 查询能力，同时压降约 40% 数据层代码量 |
| **Plane C · 外置不可变文件与轨迹流** | • `backend/data/traces/<execution_id>.jsonl`<br>• `backend/data/snapshots/<version_tag>.json`<br>• `backend/data/evals/<eval_batch_id>.jsonl` | 单次智能体运行的完整组装 Prompt、`reasoning_content` 思考链、护栏事件流水；冻结的子库快照全文 JSON；评测逐例输入输出明细 | 主数据库表零大体积 BLOB 膨胀，`JOIN` 扫描恒定亚毫秒级；Slide 4 每一项评测指标可直接追溯到逐例 `.jsonl` |

---

## 二、 收敛后全局 ER 关系全景图（7 张高内聚核心表）

```mermaid
erDiagram
    KB_VERSION_SNAPSHOTS ||--o{ KB_VERSION_SNAPSHOTS : "parent_snapshot_id"
    SUBMISSIONS ||--o{ SUBMISSIONS : "parent_submission_id"

    KB_VERSION_SNAPSHOTS ||--o{ AGENT_EXECUTIONS : "kb_snapshot_id"
    SUBMISSIONS ||--o{ AGENT_EXECUTIONS : "submission_id"

    AGENT_EXECUTIONS ||--o{ AUDIT_FINDINGS : "execution_id"
    AUDIT_FINDINGS ||--o{ ADJUDICATION_LOGS : "finding_id"
    KB_VERSION_SNAPSHOTS ||--o{ ADJUDICATION_LOGS : "promoted_to_kb_snapshot_id"

    SUBMISSIONS ||--o{ OPINION_DOCUMENTS : "submission_id"
    AGENT_EXECUTIONS ||--o| OPINION_DOCUMENTS : "UNIQUE(submission_id, execution_id)"
    KB_VERSION_SNAPSHOTS ||--o{ OPINION_DOCUMENTS : "kb_snapshot_id"

    KB_VERSION_SNAPSHOTS ||--o{ EVAL_RUNS : "kb_snapshot_id"
```

---

## 三、 完整 SQLite 标准 DDL 规范（`backend/db/schema.sql` 权威蓝图）

所有数据库连接打开时必须立即执行以下连接级指令，且所有多表写操作必须显式包裹在 `BEGIN IMMEDIATE ... COMMIT` 事务块内（异常必执行 `ROLLBACK`）：

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
```

### 表 1：`kb_version_snapshots`（知识子库版本快照与部门下发台账表 · 零大 BLOB 设计）

- **审计修复点**：移除原先单行 150KB–300KB 的 `frozen_payload_json` 内联大字段，改为外置只读快照文件指针 `snapshot_file_path` + `content_sha256` 校验指纹，彻底消除 `eval_runs` / `agent_executions` 关联查询时的页扫描延迟，同时完整保留智能体/人工修订版本标记、下发时间与下发目标部门台账。

```sql
CREATE TABLE IF NOT EXISTS kb_version_snapshots (
    snapshot_id             TEXT PRIMARY KEY,           -- 基线固定为 'KBS-BASELINE-V1'，演进版如 'KBS-20261210-002'
    version_tag             TEXT NOT NULL UNIQUE,       -- 版本标记，如 'KB-2026.12.v1.0-baseline', 'KB-2026.12.v1.1-agent'
    parent_snapshot_id      TEXT REFERENCES kb_version_snapshots(snapshot_id) ON DELETE RESTRICT,
    scene_id                TEXT NOT NULL DEFAULT 'retail_consumer_loan_v1',
    sublibrary_scope        TEXT NOT NULL CHECK (sublibrary_scope IN ('full_bundle', 'regulations', 'penalties', 'rules')),
    authored_by_type        TEXT NOT NULL CHECK (authored_by_type IN ('system_seed', 'agent_revision', 'human_admin')),
    authored_by_name        TEXT NOT NULL,
    trigger_execution_id    TEXT,                       -- 若由某次审查/飞轮触发子库修订提案，记录来源 execution_id
    change_summary          TEXT NOT NULL,
    diff_stat_json          TEXT NOT NULL DEFAULT '{}', -- 轻量变更摘要（新增/修改的 rule_id 或豁免句式统计，< 4KB）
    snapshot_file_path      TEXT NOT NULL,              -- 外置冻结快照 JSON 相对路径，如 'data/snapshots/KB-2026.12.v1.0-baseline.json'
    content_sha256          TEXT NOT NULL,              -- 外置快照文件 SHA-256 指纹（加载时强校验防篡改）
    lifecycle_status        TEXT NOT NULL CHECK (lifecycle_status IN ('draft', 'tagged', 'dispatched', 'superseded', 'rolled_back')),
    marked_at               TEXT,                       -- 版本打标锁定时间 (ISO-8601 UTC)
    dispatched_at           TEXT,                       -- 版本正式下发时间 (ISO-8601 UTC)
    dispatched_by           TEXT,                       -- 签发部门/角色（如 '总行消费者权益保护部'）
    dispatch_notice_no      TEXT,                       -- 下发文号
    target_departments_json TEXT NOT NULL DEFAULT '[]', -- 下发目标部门及回执数组，如 '[{"dept_name":"总行零售信贷部","dispatched_at":"...","ack":true}]'
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_kb_snapshots_scene_status ON kb_version_snapshots(scene_id, lifecycle_status, dispatched_at);
```

---

### 表 2：`submissions`（扁平不可变版本化送审表 · 根治循环外键与重跑坐标错位）

- **审计修复点（根治 Flaw 2）**：合并原 `submissions` 与 `submission_revisions`。**每一行本身即为一个不可变的送审文本版本快照**（`raw_text` 写入后严禁 `UPDATE`，长度由 L1 与 SQL `CHECK` 双重保证非空）；同一业务送审单的多次文案演进（如初稿 `v1` ➔ 智能体辅助改写稿 `v2` ➔ 核定下发稿 `v3`）通过 `submission_group_id + revision_no` 及 `parent_submission_id` 显式外键串联，彻底消灭 `latest_revision_id` 半写失效与重跑高亮错位问题。

```sql
CREATE TABLE IF NOT EXISTS submissions (
    submission_id               TEXT PRIMARY KEY,       -- 本版本唯一 ID (UUID)
    submission_group_id         TEXT NOT NULL,          -- 同一业务送审单组号，如 'SUBGRP-20261209-001'
    parent_submission_id        TEXT REFERENCES submissions(submission_id) ON DELETE RESTRICT,
    revision_no                 INTEGER NOT NULL DEFAULT 1 CHECK (revision_no >= 1),
    version_tag                 TEXT NOT NULL UNIQUE,   -- 如 'SUB-20261209-001@v1-init', 'SUB-20261209-001@v2-agent'
    scene_id                    TEXT NOT NULL DEFAULT 'retail_consumer_loan_v1',
    title                       TEXT NOT NULL,
    applicant_dept              TEXT NOT NULL,          -- 申请部门（如 '总行零售信贷部'）
    submitter_name              TEXT,
    channel_desc                TEXT NOT NULL DEFAULT '手机银行 App / 微信公众号推文',
    source_type                 TEXT NOT NULL CHECK (source_type IN ('upload_txt', 'paste', 'preset_sample', 'agent_revision', 'upload_doc')),
    preset_sample_code          TEXT,                   -- 'SAMPLE_01' | 'SAMPLE_02' | 'SAMPLE_03' | NULL
    raw_text                    TEXT NOT NULL CHECK (length(trim(raw_text)) >= 20), -- 不可变原文快照（数据库层兜底拦截空白文本）
    content_sha256              TEXT NOT NULL,
    has_product_contract        INTEGER NOT NULL DEFAULT 0 CHECK (has_product_contract IN (0, 1)),
    materials_meta_json         TEXT NOT NULL DEFAULT '[]', -- 送审材料列表元数据（主文本 + 预留合同附件槽位）
    authored_by_type            TEXT NOT NULL DEFAULT 'applicant' CHECK (authored_by_type IN ('applicant', 'agent', 'reviewer')),
    agent_contribution_ratio    REAL NOT NULL DEFAULT 0.0 CHECK (agent_contribution_ratio >= 0.0 AND agent_contribution_ratio <= 1.0),
    diff_from_parent_json       TEXT,
    marked_at                   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')), -- 版本标记时间
    dispatched_to_dept          TEXT,                   -- 若该修订稿下发至业务部门，记录接收部门
    dispatched_at               TEXT,                   -- 版本下发时间
    created_at                  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (submission_group_id, revision_no)
);

CREATE INDEX IF NOT EXISTS idx_submissions_group_rev ON submissions(submission_group_id, revision_no DESC);
CREATE INDEX IF NOT EXISTS idx_submissions_dept ON submissions(applicant_dept, created_at DESC);
```

---

### 表 3：`agent_executions`（智能体运行与细粒度审计主表）

- **审计修复点**：
  1. 显式拆分 `requested_model` 与服务端实际返回的 `response_model`，并记录本次实际生效的 `applied_confidence_threshold`（如 `raw_llm` 模式强制记为 `0.0`），确保三组对照参数 100% 透明可核查；
  2. 将原 `agent_audit_events` 合并为本表的结构化 `guardrail_summary_json` + 外置 `traces/<execution_id>.jsonl` 逐帧事件流，消除表与 JSONL 双写冗余。

```sql
CREATE TABLE IF NOT EXISTS agent_executions (
    execution_id                    TEXT PRIMARY KEY,   -- 如 'EXEC-20261209-...'
    submission_id                   TEXT NOT NULL REFERENCES submissions(submission_id) ON DELETE CASCADE,
    kb_snapshot_id                  TEXT NOT NULL REFERENCES kb_version_snapshots(snapshot_id) ON DELETE RESTRICT,
    execution_mode                  TEXT NOT NULL CHECK (execution_mode IN ('controlled_harness', 'raw_llm', 'rule_only')),
    task_status                     TEXT NOT NULL CHECK (task_status IN ('pending', 'running', 'completed', 'failed', 'degraded_fallback')),
    degraded_mode                   INTEGER NOT NULL DEFAULT 0 CHECK (degraded_mode IN (0, 1)),
    model_provider                  TEXT NOT NULL DEFAULT 'deepseek',
    requested_model                 TEXT NOT NULL,      -- 请求发送的模型标识（如 'deepseek-flash'，rule_only 记 'none'）
    response_model                  TEXT,               -- API 响应体实际返回的 model 字段
    temperature                     REAL NOT NULL DEFAULT 0.0,
    max_tokens_budget               INTEGER NOT NULL DEFAULT 4096,
    applied_confidence_threshold    REAL NOT NULL DEFAULT 8.0, -- 本次运行实际生效阈值（raw_llm 模式为 0.0）
    -- 分项 Token 计量
    input_tokens                    INTEGER NOT NULL DEFAULT 0,
    cached_tokens                   INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens                INTEGER NOT NULL DEFAULT 0,
    output_tokens                   INTEGER NOT NULL DEFAULT 0,
    total_tokens                    INTEGER NOT NULL DEFAULT 0,
    -- 各层运行与护栏动作统计
    l2_signal_count                 INTEGER NOT NULL DEFAULT 0,
    l3_suppressed_count             INTEGER NOT NULL DEFAULT 0,
    l4_guard_action_count           INTEGER NOT NULL DEFAULT 0,
    final_finding_count             INTEGER NOT NULL DEFAULT 0,
    latency_ms                      INTEGER NOT NULL DEFAULT 0,
    guardrail_summary_json          TEXT NOT NULL DEFAULT '[]', -- 关键消歧、错引拦截、回退、阈值过滤摘要列表
    trace_jsonl_path                TEXT NOT NULL,              -- 外置完整思考链与分层事件流 'data/traces/<execution_id>.jsonl'
    trace_sha256                    TEXT,
    error_code                      TEXT,
    error_message                   TEXT,
    started_at                      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at                     TEXT
);

CREATE INDEX IF NOT EXISTS idx_executions_sub_mode ON agent_executions(submission_id, execution_mode, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_executions_kb_snap ON agent_executions(kb_snapshot_id);
```

---

### 表 4：`audit_findings`（标准化审查发现与乐观锁裁决表）

- **审计修复点（根治 Flaw 1、Flaw 4、Edge Case 4、Highlight 1）**：
  1. `finding_type` 统一为 `'non_compliant' | 'needs_evidence' | 'reminder'`；
  2. `start_offset` 与 `end_offset` 强制 `INTEGER NOT NULL DEFAULT -1`，**并增加 SQL 引擎级 `CHECK` 不变式约束**：当 `quote_verified = 1` 时必须满足 `start_offset >= 0 AND end_offset > start_offset`；当 `quote_verified = 0` 时必须满足 `start_offset = -1 AND end_offset = -1`，从数据库物理层彻底封死 `NULL` 偏移与状态不一致导致的白屏风险；
  3. 增加 `occurrence_index` 保存重复短语出现次序，增加 `decision_version` 乐观锁防止前端双击并发覆盖。

```sql
CREATE TABLE IF NOT EXISTS audit_findings (
    finding_id              TEXT PRIMARY KEY,           -- UUID
    execution_id            TEXT NOT NULL REFERENCES agent_executions(execution_id) ON DELETE CASCADE,
    display_code            TEXT NOT NULL,              -- 'F-01', 'F-02'...
    finding_type            TEXT NOT NULL CHECK (finding_type IN ('non_compliant', 'needs_evidence', 'reminder')),
    source_channel          TEXT NOT NULL CHECK (source_channel IN ('rule', 'llm', 'hybrid')),
    severity                TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
    confidence_score        REAL NOT NULL DEFAULT 9.0 CHECK (confidence_score >= 0.0 AND confidence_score <= 10.0),
    exact_quote             TEXT NOT NULL DEFAULT '',
    occurrence_index        INTEGER NOT NULL DEFAULT 0 CHECK (occurrence_index >= 0),
    start_offset            INTEGER NOT NULL DEFAULT -1,
    end_offset              INTEGER NOT NULL DEFAULT -1,
    quote_verified          INTEGER NOT NULL DEFAULT 0 CHECK (quote_verified IN (0, 1)),
    clause_id               TEXT,                       -- 关联 seeds/regulations.json 中的 clause_id（未匹配或 raw_llm 编造时为 NULL）
    legal_basis_label       TEXT NOT NULL,              -- 精确法规条号展示文本或护栏拦截提示语
    related_penalty_id      TEXT,                       -- 按业态匹配的 seeds/penalties.json 中的 penalty_id（可选）
    triggered_rule_id       TEXT,                       -- 关联 seeds/scenes_and_rules.json 中的 rule_id（可选）
    analysis                TEXT NOT NULL,
    suggested_fix           TEXT NOT NULL,
    -- L5 人工裁决状态与并发乐观锁
    human_decision          TEXT NOT NULL DEFAULT 'pending'
                            CHECK (human_decision IN ('pending', 'accepted', 'edited', 'rejected')),
    human_final_fix         TEXT,                       -- 采纳或编辑后用于写入正式意见书的最终文本
    human_note              TEXT,                       -- 驳回误报原因或审查批注
    decision_version        INTEGER NOT NULL DEFAULT 0 CHECK (decision_version >= 0),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- 表级约束置于所有列定义之后（SQLite DDL 语法规范）
    CHECK (
        (quote_verified = 1 AND start_offset >= 0 AND end_offset > start_offset)
        OR
        (quote_verified = 0 AND start_offset = -1 AND end_offset = -1)
    ),
    UNIQUE (execution_id, display_code)
);

CREATE INDEX IF NOT EXISTS idx_findings_exec_decision ON audit_findings(execution_id, human_decision);
```

---

### 表 5：`adjudication_logs`（人工裁决历史与演进飞轮日志表 · Append-Only）

```sql
CREATE TABLE IF NOT EXISTS adjudication_logs (
    log_id                      TEXT PRIMARY KEY,       -- UUID
    finding_id                  TEXT NOT NULL REFERENCES audit_findings(finding_id) ON DELETE CASCADE,
    execution_id                TEXT NOT NULL REFERENCES agent_executions(execution_id) ON DELETE CASCADE,
    reviewer_name               TEXT NOT NULL DEFAULT '消保审查岗',
    prev_decision               TEXT NOT NULL,
    new_decision                TEXT NOT NULL CHECK (new_decision IN ('pending', 'accepted', 'edited', 'rejected')),
    decision_version_after      INTEGER NOT NULL,
    ai_original_fix             TEXT NOT NULL,
    human_edited_fix            TEXT,
    reject_reason_tag           TEXT CHECK (reject_reason_tag IN (
                                    'negation_exempt', 'clause_mismatch', 'missing_context',
                                    'over_strict', 'duplicate', 'other'
                                )),
    reviewer_comment            TEXT,
    promoted_to_kb_snapshot_id  TEXT REFERENCES kb_version_snapshots(snapshot_id) ON DELETE SET NULL,
    created_at                  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_adj_logs_exec ON adjudication_logs(execution_id, created_at);
```

---

### 表 6：`opinion_documents`（《消保审查意见书》物理门禁、联动失效与部门下发台账表）

- **审计修复点（根治 Flaw 5 & Highlight 3）**：
  1. 增加 `UNIQUE(submission_id, execution_id)`，同一运行批次仅维护一份权威意见书记录（重新生成时在同一记录上原子递增 `opinion_version_no` 并清除失效标记，杜绝多份冗余弹窗）；
  2. 增加 `is_invalidated`、`invalidated_at`、`invalidation_reason`：当 `audit_findings` 发生任何后续裁决修改时，同一事务内自动置 `is_invalidated = 1` 并阻止直接下发；
  3. 增加数据库级门禁约束 `CHECK (NOT (conclusion = 'approve' AND pending_count_at_issue > 0))`：**物理禁止在仍有 `pending` 待处理项时出具“同意上线”结论**。

```sql
CREATE TABLE IF NOT EXISTS opinion_documents (
    opinion_id                      TEXT PRIMARY KEY,   -- UUID
    doc_no                          TEXT NOT NULL UNIQUE, -- 如 '消保审意〔2026〕第120901号'
    opinion_version_no              INTEGER NOT NULL DEFAULT 1 CHECK (opinion_version_no >= 1),
    version_tag                     TEXT NOT NULL UNIQUE, -- 如 'OPN-20261209-01@v1'
    submission_id                   TEXT NOT NULL REFERENCES submissions(submission_id) ON DELETE RESTRICT,
    execution_id                    TEXT NOT NULL REFERENCES agent_executions(execution_id) ON DELETE RESTRICT,
    kb_snapshot_id                  TEXT NOT NULL REFERENCES kb_version_snapshots(snapshot_id) ON DELETE RESTRICT,
    applicant_dept                  TEXT NOT NULL,      -- 主送接收部门
    review_dept                     TEXT NOT NULL DEFAULT '总行消费者权益保护部',
    conclusion                      TEXT NOT NULL CHECK (conclusion IN (
                                        'approve', 'conditional_approve', 'return_for_revision'
                                    )),
    pending_count_at_issue          INTEGER NOT NULL DEFAULT 0 CHECK (pending_count_at_issue >= 0),
    accepted_count_at_issue         INTEGER NOT NULL DEFAULT 0 CHECK (accepted_count_at_issue >= 0),
    edited_count_at_issue           INTEGER NOT NULL DEFAULT 0 CHECK (edited_count_at_issue >= 0),
    rejected_count_at_issue         INTEGER NOT NULL DEFAULT 0 CHECK (rejected_count_at_issue >= 0),
    confirmed_finding_ids_json      TEXT NOT NULL,      -- 仅含 accepted / edited 的 finding_id 列表
    confirmed_items_snapshot_json   TEXT NOT NULL,      -- 冻结的正式意见条目（edited 项采用 human_final_fix）
    rectification_deadline          TEXT NOT NULL DEFAULT '3 个工作日',
    manual_check_reminder           TEXT NOT NULL,
    -- 裁决变更联动失效机制
    is_invalidated                  INTEGER NOT NULL DEFAULT 0 CHECK (is_invalidated IN (0, 1)),
    invalidated_at                  TEXT,
    invalidation_reason             TEXT,
    -- 版本标记与部门下发台账
    dispatch_status                 TEXT NOT NULL DEFAULT 'draft'
                                    CHECK (dispatch_status IN ('draft', 'marked', 'dispatched', 'acknowledged')),
    marked_at                       TEXT,
    dispatched_at                   TEXT,
    dispatched_target_depts_json    TEXT NOT NULL DEFAULT '[]',
    created_at                      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at                      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- 表级物理门禁约束置于所有列定义之后
    CHECK (NOT (conclusion = 'approve' AND pending_count_at_issue > 0)),
    CHECK (NOT (is_invalidated = 1 AND dispatch_status = 'dispatched')),
    UNIQUE (submission_id, execution_id)
);

CREATE INDEX IF NOT EXISTS idx_opinions_dept_status ON opinion_documents(applicant_dept, dispatch_status, is_invalidated);
```

---

### 表 7：`eval_runs`（L6 同源三模式量化评测结果台账表）

- **审计修复点（根治 Flaw 3、Edge Case 3、Highlight 4 & 5）**：
  1. 增加 `UNIQUE(batch_group_id, execution_mode)` 防止同批次重复混写；
  2. 为所有比率指标配置**独立显式分母列**（`citation_applicable_denominator`、`quote_grounding_denominator`、`needs_evidence_denominator`），无适用输出时分子/分母可置 `NULL`（前端/PPT 呈现为 `N/A`），彻底杜绝除零异常与不同源分母错比；
  3. 显式拆分 `non_compliant_raw_recall_hits`（问题检出命中数）与 `non_compliant_grounded_recall_hits`（问题检出且引用法条真实适用命中数），公平揭示 `raw_llm`“猜对违规但编造法条”的现象；
  4. 逐例完整输出外置落盘至 `detail_jsonl_path`（`data/evals/<eval_batch_id>.jsonl`），确保 PPT Slide 4 任一数字均可一键反查逐例原始报文。

```sql
CREATE TABLE IF NOT EXISTS eval_runs (
    eval_batch_id                       TEXT PRIMARY KEY,   -- 如 'EVAL-GRP01-OURS'
    batch_group_id                      TEXT NOT NULL,      -- 同源三组对照批次号，如 'EVAL-GRP-20261210-01'
    run_stage                           TEXT NOT NULL DEFAULT 'initial' CHECK (run_stage IN ('initial', 'post_fix_rerun')), -- 区分首次真实评测与修复后复跑
    execution_mode                      TEXT NOT NULL CHECK (execution_mode IN ('rule_only', 'raw_llm', 'controlled_harness')),
    kb_snapshot_id                      TEXT NOT NULL REFERENCES kb_version_snapshots(snapshot_id) ON DELETE RESTRICT,
    dataset_version                     TEXT NOT NULL,      -- 如 'GOLDEN-LOAN-v1.0'
    requested_model                     TEXT NOT NULL,
    response_model                      TEXT,
    temperature                         REAL NOT NULL DEFAULT 0.0,
    applied_confidence_threshold        REAL NOT NULL,
    total_assertions                    INTEGER NOT NULL CHECK (total_assertions > 0),
    -- 1. 明确不合规召回（拆分裸检出 vs 法条适用对齐检出）
    non_compliant_raw_recall_hits       INTEGER NOT NULL,
    non_compliant_grounded_recall_hits  INTEGER NOT NULL,
    non_compliant_recall_denominator    INTEGER NOT NULL CHECK (non_compliant_recall_denominator > 0),
    -- 2. 否定/合规免责反例误报（越低越好）
    false_positive_hits                 INTEGER NOT NULL,
    false_positive_denominator          INTEGER NOT NULL CHECK (false_positive_denominator > 0),
    -- 3. 引用法条存在且适用通过（无适用引用输出时允许 NULL = N/A，杜绝除零）
    citation_applicability_passes       INTEGER,
    citation_applicable_denominator     INTEGER,
    -- 4. 原文 exact_quote 精确坐标锚定通过（无输出发现项时允许 NULL = N/A）
    quote_grounding_passes              INTEGER,
    quote_grounding_denominator         INTEGER,
    -- 5. 缺产品合同“依据不足 (needs_evidence)”边界识别
    needs_evidence_hits                 INTEGER NOT NULL,
    needs_evidence_denominator          INTEGER NOT NULL CHECK (needs_evidence_denominator > 0),
    -- 6. 独立护栏故障注入专项验证（与有机评测断言严格分列，不混充真实 Badcase）
    guardrail_fault_injection_passed    INTEGER CHECK (guardrail_fault_injection_passed IN (0, 1)),
    failed_call_count                   INTEGER NOT NULL DEFAULT 0,
    avg_latency_ms                      REAL NOT NULL,
    metrics_summary_json                TEXT NOT NULL,
    detail_jsonl_path                   TEXT NOT NULL,      -- 逐例输入/输出/判分明细 'data/evals/<eval_batch_id>.jsonl'
    created_at                          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (batch_group_id, execution_mode, run_stage)
);
```

---

## 四、 关键并发与一致性事务协议（Repository 层强制规范）

1. **裁决更新与意见书联动失效原子事务**：
   ```sql
   BEGIN IMMEDIATE;
   -- Step 1: 乐观锁条件更新发现项裁决
   UPDATE audit_findings
      SET human_decision = :new_decision,
          human_final_fix = :final_fix,
          human_note = :note,
          decision_version = decision_version + 1,
          updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
    WHERE finding_id = :finding_id
      AND decision_version = :expected_version;
   -- (应用层检查 rowcount == 1，若为 0 立即 ROLLBACK 并抛 HTTP 409)

   -- Step 2: 追加不可变飞轮日志
   INSERT INTO adjudication_logs (...) VALUES (...);

   -- Step 3: 若该执行批次已生成意见书，自动标记失效防止不一致签发
   UPDATE opinion_documents
      SET is_invalidated = 1,
          invalidated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
          invalidation_reason = '审查员已更新发现项裁决状态，请重新生成意见书后再行下发',
          dispatch_status = CASE WHEN dispatch_status = 'dispatched' THEN dispatch_status ELSE 'draft' END,
          updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
    WHERE execution_id = :execution_id
      AND is_invalidated = 0;
   COMMIT;
   ```
2. **子库版本快照发布与部门下发原子事务**：
   - 将新修订的子库 JSON 写入 `data/snapshots/<version_tag>.json` 并计算 `content_sha256` 后，在单一 `BEGIN IMMEDIATE ... COMMIT` 事务内完成：旧 `dispatched` 快照更新为 `'superseded'` + 新快照插入/更新为 `'dispatched'` 并记录精确 `marked_at`、`dispatched_at` 与 `target_departments_json`。默认评测与预置样本固定传参 `kb_snapshot_id = 'KBS-BASELINE-V1'`，线上新送审默认读取当前最新 `dispatched` 快照。
