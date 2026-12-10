"""Tables for the Operator: whole-computer tasks, their steps and settings."""

OPERATOR_TABLES = ("operator_settings", "operator_tasks", "operator_steps")


def create_operator_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS operator_settings (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            enabled INTEGER NOT NULL DEFAULT 0,
            approval_mode TEXT NOT NULL DEFAULT 'risky'
                CHECK(approval_mode IN ('risky', 'everything', 'never')),
            max_steps INTEGER NOT NULL DEFAULT 40 CHECK(max_steps BETWEEN 5 AND 200),
            remote_mode TEXT NOT NULL DEFAULT 'off' CHECK(remote_mode IN ('off', 'quick', 'named')),
            remote_hostname TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("INSERT OR IGNORE INTO operator_settings (id) VALUES (1)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS operator_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prompt TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued', 'running', 'waiting_approval', 'waiting_reply',
                                 'done', 'failed', 'stopped')),
            result TEXT,
            created_by INTEGER,
            step_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS operator_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL REFERENCES operator_tasks(id) ON DELETE CASCADE,
            actor TEXT NOT NULL CHECK(actor IN ('harvey', 'owner')),
            action TEXT NOT NULL,
            args_json TEXT NOT NULL DEFAULT '{}',
            thought TEXT,
            risk_reason TEXT,
            status TEXT NOT NULL
                CHECK(status IN ('done', 'failed', 'refused', 'waiting', 'approved', 'rejected', 'note')),
            result TEXT,
            image BLOB,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_operator_steps_task ON operator_steps(task_id, id)")
