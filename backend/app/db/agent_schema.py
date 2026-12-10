"""Tables for Harvey's agent workforce (org chart, goals, tasks, heartbeats).

Inspired by Paperclip's model of an AI organisation: agents have a title, a
manager and a job description; work is tracked as goals and tasks with a
comment thread; agents wake in short heartbeats; every run, approval and
change is recorded. All tables are additive; no existing table is modified.
"""

AGENT_TABLES = (
    "agents", "agent_goals", "agent_tasks", "agent_task_comments",
    "agent_runs", "agent_approvals", "agent_activity",
)


def create_agent_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            title TEXT NOT NULL,
            role_key TEXT NOT NULL DEFAULT 'custom'
                CHECK(role_key IN ('chief', 'researcher', 'qualifier', 'writer', 'custom')),
            reports_to_agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
            instructions TEXT NOT NULL DEFAULT '',
            brain TEXT NOT NULL DEFAULT 'rules'
                CHECK(brain IN ('rules', 'local', 'gemini')),
            skills_json TEXT NOT NULL DEFAULT '[]',
            approval_tools_json TEXT NOT NULL DEFAULT '[]',
            heartbeat_enabled INTEGER NOT NULL DEFAULT 1,
            heartbeat_minutes INTEGER NOT NULL DEFAULT 60
                CHECK(heartbeat_minutes BETWEEN 5 AND 10080),
            wake_on_assignment INTEGER NOT NULL DEFAULT 1,
            monthly_run_limit INTEGER NOT NULL DEFAULT 300
                CHECK(monthly_run_limit BETWEEN 1 AND 100000),
            max_steps_per_run INTEGER NOT NULL DEFAULT 4
                CHECK(max_steps_per_run BETWEEN 1 AND 10),
            status TEXT NOT NULL DEFAULT 'idle'
                CHECK(status IN ('idle', 'running', 'paused', 'error')),
            pause_reason TEXT,
            builtin_key TEXT UNIQUE,
            wake_requested_at TEXT,
            wake_reason TEXT,
            last_heartbeat_at TEXT,
            next_heartbeat_at TEXT,
            archived_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agent_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            owner_agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active', 'paused', 'achieved', 'cancelled')),
            planned_at TEXT,
            created_by_user_id INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agent_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goal_id INTEGER REFERENCES agent_goals(id) ON DELETE SET NULL,
            parent_task_id INTEGER REFERENCES agent_tasks(id) ON DELETE SET NULL,
            depends_on_task_id INTEGER REFERENCES agent_tasks(id) ON DELETE SET NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            assignee_agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
            status TEXT NOT NULL DEFAULT 'todo'
                CHECK(status IN ('backlog', 'todo', 'in_progress', 'blocked',
                                 'in_review', 'done', 'cancelled')),
            priority TEXT NOT NULL DEFAULT 'normal'
                CHECK(priority IN ('low', 'normal', 'high', 'urgent')),
            tool_key TEXT,
            tool_input_json TEXT,
            result_summary TEXT,
            blocker TEXT,
            created_by TEXT NOT NULL DEFAULT 'system',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agent_task_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
            author_type TEXT NOT NULL CHECK(author_type IN ('user', 'agent', 'system')),
            author_id INTEGER,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agent_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
            task_id INTEGER REFERENCES agent_tasks(id) ON DELETE SET NULL,
            goal_id INTEGER REFERENCES agent_goals(id) ON DELETE SET NULL,
            trigger TEXT NOT NULL CHECK(trigger IN ('timer', 'assignment', 'on_demand', 'comment', 'approval')),
            status TEXT NOT NULL DEFAULT 'running'
                CHECK(status IN ('running', 'succeeded', 'blocked', 'waiting_approval', 'failed')),
            brain TEXT NOT NULL,
            steps_json TEXT NOT NULL DEFAULT '[]',
            summary TEXT,
            error TEXT,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            finished_at TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agent_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
            task_id INTEGER REFERENCES agent_tasks(id) ON DELETE CASCADE,
            tool_key TEXT NOT NULL,
            tool_input_json TEXT NOT NULL DEFAULT '{}',
            reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending', 'approved', 'rejected', 'used')),
            decided_by_user_id INTEGER,
            decided_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agent_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_type TEXT NOT NULL CHECK(actor_type IN ('user', 'agent', 'system')),
            actor_id INTEGER,
            event_type TEXT NOT NULL,
            message TEXT NOT NULL,
            agent_id INTEGER,
            task_id INTEGER,
            goal_id INTEGER,
            details_json TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_agent_tasks_assignee ON agent_tasks(assignee_agent_id, status)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_agent_runs_agent ON agent_runs(agent_id, started_at)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_agent_activity_created ON agent_activity(created_at)")
    for verb in ("UPDATE", "DELETE"):
        cursor.execute(f"""
            CREATE TRIGGER IF NOT EXISTS prevent_agent_activity_{verb.lower()}
            BEFORE {verb} ON agent_activity
            BEGIN
                SELECT RAISE(ABORT, 'Agent activity history is immutable.');
            END
        """)
