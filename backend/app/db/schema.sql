-- =============================================================================
-- 金融消保分层智能审计框架：MVP 7 张核心运行态表 DDL (SQLite 3 WAL 模式)
-- 说明：为什么精确实现 7 张表（而非早期概念草案的 13 张）：
--   1) 静态知识配置（regulation_clauses / penalty_cases / scene_profiles / rule_definitions）
--      全部从 Git 版本化 backend/seeds/*.json 启动内存直载并经 Pydantic 引用完整性强校验；
--   2) submission_revisions 已扁平合并入不可变版本表 submissions（根治循环外键与重跑偏移错位）；
--   3) agent_audit_events 已收敛为 agent_executions.guardrail_summary_json + 外置 traces/<id>.jsonl。
-- =============================================================================

-- 表 1：知识子库版本快照元数据台账表（零大体积 BLOB，冻结内容外置于 snapshot_file_path）
CREATE TABLE IF NOT EXISTS kb_version_snapshots (
    snapshot_id             TEXT PRIMARY KEY,
    version_tag             TEXT NOT NULL UNIQUE,
    parent_snapshot_id      TEXT REFERENCES kb_version_snapshots(snapshot_id) ON DELETE RESTRICT,
    scene_id                TEXT NOT NULL DEFAULT 'retail_consumer_loan_v1',
    sublibrary_scope        TEXT NOT NULL CHECK (sublibrary_scope IN ('full_bundle', 'regulations', 'penalties', 'rules')),
    authored_by_type        TEXT NOT NULL CHECK (authored_by_type IN ('system_seed', 'agent_revision', 'human_admin')),
    authored_by_name        TEXT NOT NULL,
    trigger_execution_id    TEXT,
    change_summary          TEXT NOT NULL,
    diff_stat_json          TEXT NOT NULL DEFAULT '{}',
    snapshot_file_path      TEXT NOT NULL,
    content_sha256          TEXT NOT NULL,
    lifecycle_status        TEXT NOT NULL CHECK (lifecycle_status IN ('draft', 'tagged', 'dispatched', 'superseded', 'rolled_back')),
    marked_at               TEXT,
    dispatched_at           TEXT,
    dispatched_by           TEXT,
    dispatch_notice_no      TEXT,
    target_departments_json TEXT NOT NULL DEFAULT '[]',
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_kb_snapshots_scene_status
    ON kb_version_snapshots(scene_id, lifecycle_status, dispatched_at);

-- 表 2：扁平不可变版本化送审记录表（每次送审/重审均为独立不可变原文行）
CREATE TABLE IF NOT EXISTS submissions (
    submission_id               TEXT PRIMARY KEY,
    submission_group_id         TEXT NOT NULL,
    parent_submission_id        TEXT REFERENCES submissions(submission_id) ON DELETE RESTRICT,
    revision_no                 INTEGER NOT NULL DEFAULT 1 CHECK (revision_no >= 1),
    version_tag                 TEXT NOT NULL UNIQUE,
    scene_id                    TEXT NOT NULL DEFAULT 'retail_consumer_loan_v1',
    title                       TEXT NOT NULL,
    applicant_dept              TEXT NOT NULL,
    submitter_name              TEXT,
    channel_desc                TEXT NOT NULL DEFAULT '手机银行 App / 微信公众号推文',
    source_type                 TEXT NOT NULL CHECK (source_type IN ('upload_txt', 'paste', 'preset_sample', 'agent_revision', 'upload_doc')),
    preset_sample_code          TEXT,
    raw_text                    TEXT NOT NULL CHECK (length(trim(raw_text)) >= 20),
    content_sha256              TEXT NOT NULL,
    has_product_contract        INTEGER NOT NULL DEFAULT 0 CHECK (has_product_contract IN (0, 1)),
    materials_meta_json         TEXT NOT NULL DEFAULT '[]',
    authored_by_type            TEXT NOT NULL DEFAULT 'applicant' CHECK (authored_by_type IN ('applicant', 'agent', 'reviewer')),
    agent_contribution_ratio    REAL NOT NULL DEFAULT 0.0 CHECK (agent_contribution_ratio >= 0.0 AND agent_contribution_ratio <= 1.0),
    diff_from_parent_json       TEXT,
    marked_at                   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    dispatched_to_dept          TEXT,
    dispatched_at               TEXT,
    created_at                  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (submission_group_id, revision_no)
);

CREATE INDEX IF NOT EXISTS idx_submissions_group_rev
    ON submissions(submission_group_id, revision_no DESC);
CREATE INDEX IF NOT EXISTS idx_submissions_dept
    ON submissions(applicant_dept, created_at DESC);

-- 表 3：智能体运行与护栏审计主表
CREATE TABLE IF NOT EXISTS agent_executions (
    execution_id                    TEXT PRIMARY KEY,
    submission_id                   TEXT NOT NULL REFERENCES submissions(submission_id) ON DELETE CASCADE,
    kb_snapshot_id                  TEXT NOT NULL REFERENCES kb_version_snapshots(snapshot_id) ON DELETE RESTRICT,
    execution_mode                  TEXT NOT NULL CHECK (execution_mode IN ('controlled_harness', 'raw_llm', 'rule_only')),
    task_status                     TEXT NOT NULL CHECK (task_status IN ('pending', 'running', 'completed', 'failed', 'degraded_fallback')),
    degraded_mode                   INTEGER NOT NULL DEFAULT 0 CHECK (degraded_mode IN (0, 1)),
    model_provider                  TEXT NOT NULL DEFAULT 'deepseek',
    requested_model                 TEXT NOT NULL,
    response_model                  TEXT,
    temperature                     REAL NOT NULL DEFAULT 0.0,
    max_tokens_budget               INTEGER NOT NULL DEFAULT 4096,
    applied_confidence_threshold    REAL NOT NULL DEFAULT 8.0,
    input_tokens                    INTEGER NOT NULL DEFAULT 0,
    cached_tokens                   INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens                INTEGER NOT NULL DEFAULT 0,
    output_tokens                   INTEGER NOT NULL DEFAULT 0,
    total_tokens                    INTEGER NOT NULL DEFAULT 0,
    l2_signal_count                 INTEGER NOT NULL DEFAULT 0,
    l3_suppressed_count             INTEGER NOT NULL DEFAULT 0,
    l4_guard_action_count           INTEGER NOT NULL DEFAULT 0,
    final_finding_count             INTEGER NOT NULL DEFAULT 0,
    latency_ms                      INTEGER NOT NULL DEFAULT 0,
    guardrail_summary_json          TEXT NOT NULL DEFAULT '[]',
    trace_jsonl_path                TEXT NOT NULL,
    trace_sha256                    TEXT,
    error_code                      TEXT,
    error_message                   TEXT,
    started_at                      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at                     TEXT
);

CREATE INDEX IF NOT EXISTS idx_executions_sub_mode
    ON agent_executions(submission_id, execution_mode, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_executions_kb_snap
    ON agent_executions(kb_snapshot_id);

-- 表 4：标准化审查发现与乐观锁人工裁决表
CREATE TABLE IF NOT EXISTS audit_findings (
    finding_id              TEXT PRIMARY KEY,
    execution_id            TEXT NOT NULL REFERENCES agent_executions(execution_id) ON DELETE CASCADE,
    display_code            TEXT NOT NULL,
    finding_type            TEXT NOT NULL CHECK (finding_type IN ('non_compliant', 'needs_evidence', 'reminder')),
    source_channel          TEXT NOT NULL CHECK (source_channel IN ('rule', 'llm', 'hybrid')),
    severity                TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
    confidence_score        REAL NOT NULL DEFAULT 9.0 CHECK (confidence_score >= 0.0 AND confidence_score <= 10.0),
    exact_quote             TEXT NOT NULL DEFAULT '',
    occurrence_index        INTEGER NOT NULL DEFAULT 0 CHECK (occurrence_index >= 0),
    start_offset            INTEGER NOT NULL DEFAULT -1,
    end_offset              INTEGER NOT NULL DEFAULT -1,
    quote_verified          INTEGER NOT NULL DEFAULT 0 CHECK (quote_verified IN (0, 1)),
    clause_id               TEXT,
    legal_basis_label       TEXT NOT NULL,
    related_penalty_id      TEXT,
    triggered_rule_id       TEXT,
    analysis                TEXT NOT NULL,
    suggested_fix           TEXT NOT NULL,
    human_decision          TEXT NOT NULL DEFAULT 'pending'
                            CHECK (human_decision IN ('pending', 'accepted', 'edited', 'rejected')),
    human_final_fix         TEXT,
    human_note              TEXT,
    decision_version        INTEGER NOT NULL DEFAULT 0 CHECK (decision_version >= 0),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (
        (quote_verified = 1 AND start_offset >= 0 AND end_offset > start_offset)
        OR
        (quote_verified = 0 AND start_offset = -1 AND end_offset = -1)
    ),
    UNIQUE (execution_id, display_code)
);

CREATE INDEX IF NOT EXISTS idx_findings_exec_decision
    ON audit_findings(execution_id, human_decision);

-- 表 5：人工裁决历史与驳回归因日志表 (Append-Only)
CREATE TABLE IF NOT EXISTS adjudication_logs (
    log_id                      TEXT PRIMARY KEY,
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

CREATE INDEX IF NOT EXISTS idx_adj_logs_exec
    ON adjudication_logs(execution_id, created_at);

-- 表 6：《金融消费者权益保护审查意见书》双门禁与联动失效台账表
CREATE TABLE IF NOT EXISTS opinion_documents (
    opinion_id                      TEXT PRIMARY KEY,
    doc_no                          TEXT NOT NULL UNIQUE,
    opinion_version_no              INTEGER NOT NULL DEFAULT 1 CHECK (opinion_version_no >= 1),
    version_tag                     TEXT NOT NULL UNIQUE,
    submission_id                   TEXT NOT NULL REFERENCES submissions(submission_id) ON DELETE RESTRICT,
    execution_id                    TEXT NOT NULL REFERENCES agent_executions(execution_id) ON DELETE RESTRICT,
    kb_snapshot_id                  TEXT NOT NULL REFERENCES kb_version_snapshots(snapshot_id) ON DELETE RESTRICT,
    applicant_dept                  TEXT NOT NULL,
    review_dept                     TEXT NOT NULL DEFAULT '总行消费者权益保护部',
    conclusion                      TEXT NOT NULL CHECK (conclusion IN (
                                        'approve', 'conditional_approve', 'return_for_revision'
                                    )),
    pending_count_at_issue          INTEGER NOT NULL DEFAULT 0 CHECK (pending_count_at_issue >= 0),
    accepted_count_at_issue         INTEGER NOT NULL DEFAULT 0 CHECK (accepted_count_at_issue >= 0),
    edited_count_at_issue           INTEGER NOT NULL DEFAULT 0 CHECK (edited_count_at_issue >= 0),
    rejected_count_at_issue         INTEGER NOT NULL DEFAULT 0 CHECK (rejected_count_at_issue >= 0),
    confirmed_finding_ids_json      TEXT NOT NULL,
    confirmed_items_snapshot_json   TEXT NOT NULL,
    rectification_deadline          TEXT NOT NULL DEFAULT '3 个工作日',
    manual_check_reminder           TEXT NOT NULL,
    is_invalidated                  INTEGER NOT NULL DEFAULT 0 CHECK (is_invalidated IN (0, 1)),
    invalidated_at                  TEXT,
    invalidation_reason             TEXT,
    dispatch_status                 TEXT NOT NULL DEFAULT 'draft'
                                    CHECK (dispatch_status IN ('draft', 'marked', 'dispatched', 'acknowledged')),
    marked_at                       TEXT,
    dispatched_at                   TEXT,
    dispatched_target_depts_json    TEXT NOT NULL DEFAULT '[]',
    created_at                      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at                      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (NOT (conclusion = 'approve' AND pending_count_at_issue > 0)),
    CHECK (NOT (conclusion = 'approve' AND (accepted_count_at_issue > 0 OR edited_count_at_issue > 0))),
    UNIQUE (execution_id, opinion_version_no)
);

CREATE INDEX IF NOT EXISTS idx_opinions_dept_status
    ON opinion_documents(applicant_dept, dispatch_status, is_invalidated);

-- 表 7：L6 同源三模式量化评测批次汇总表
CREATE TABLE IF NOT EXISTS eval_runs (
    eval_batch_id                       TEXT PRIMARY KEY,
    batch_group_id                      TEXT NOT NULL,
    run_stage                           TEXT NOT NULL DEFAULT 'initial' CHECK (run_stage IN ('initial', 'post_fix_rerun')),
    execution_mode                      TEXT NOT NULL CHECK (execution_mode IN ('rule_only', 'raw_llm', 'controlled_harness')),
    kb_snapshot_id                      TEXT NOT NULL REFERENCES kb_version_snapshots(snapshot_id) ON DELETE RESTRICT,
    dataset_version                     TEXT NOT NULL,
    requested_model                     TEXT NOT NULL,
    response_model                      TEXT,
    temperature                         REAL NOT NULL DEFAULT 0.0,
    applied_confidence_threshold        REAL NOT NULL,
    total_assertions                    INTEGER NOT NULL CHECK (total_assertions > 0),
    non_compliant_raw_recall_hits       INTEGER NOT NULL,
    non_compliant_grounded_recall_hits  INTEGER NOT NULL,
    non_compliant_recall_denominator    INTEGER NOT NULL CHECK (non_compliant_recall_denominator > 0),
    false_positive_hits                 INTEGER NOT NULL,
    false_positive_denominator          INTEGER NOT NULL CHECK (false_positive_denominator > 0),
    citation_applicability_passes       INTEGER,
    citation_applicable_denominator     INTEGER,
    quote_grounding_passes              INTEGER,
    quote_grounding_denominator         INTEGER,
    needs_evidence_hits                 INTEGER NOT NULL,
    needs_evidence_denominator          INTEGER NOT NULL CHECK (needs_evidence_denominator > 0),
    guardrail_fault_injection_passed    INTEGER CHECK (guardrail_fault_injection_passed IN (0, 1)),
    failed_call_count                   INTEGER NOT NULL DEFAULT 0,
    avg_latency_ms                      REAL NOT NULL,
    metrics_summary_json                TEXT NOT NULL,
    detail_jsonl_path                   TEXT NOT NULL,
    created_at                          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (batch_group_id, execution_mode, run_stage)
);
