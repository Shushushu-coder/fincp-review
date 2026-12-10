from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def create_connection(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def _migrate_opinion_documents_if_legacy(conn: sqlite3.Connection) -> None:
    """Idempotently migrate legacy UNIQUE(submission_id, execution_id) opinion_documents schema."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'opinion_documents'"
    ).fetchone()
    if row is None or not row["sql"]:
        return
    ddl_text: str = row["sql"]
    if "UNIQUE (submission_id, execution_id)" not in ddl_text:
        return
    conn.execute("PRAGMA foreign_keys = OFF;")
    try:
        conn.executescript(
            """
            ALTER TABLE opinion_documents RENAME TO opinion_documents_legacy;
            CREATE TABLE opinion_documents (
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
            INSERT INTO opinion_documents SELECT * FROM opinion_documents_legacy;
            DROP TABLE opinion_documents_legacy;
            CREATE INDEX IF NOT EXISTS idx_opinions_dept_status
                ON opinion_documents(applicant_dept, dispatch_status, is_invalidated);
            """
        )
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")


def init_database(db_path: Path, schema_sql_path: Path) -> None:
    sql_script = schema_sql_path.read_text(encoding="utf-8")
    conn = create_connection(db_path)
    try:
        conn.executescript(sql_script)
        _migrate_opinion_documents_if_legacy(conn)
        conn.execute("PRAGMA foreign_keys = ON;")
    finally:
        conn.close()


@contextmanager
def immediate_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Cursor]:
    cursor = conn.cursor()
    cursor.execute("BEGIN IMMEDIATE;")
    try:
        yield cursor
        cursor.execute("COMMIT;")
    except Exception:
        cursor.execute("ROLLBACK;")
        raise
    finally:
        cursor.close()
