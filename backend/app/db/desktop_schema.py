"""Tables for Harvey's desktop layer: owner-approved folders, apps, file
versions and an append-only history of every desktop action."""

DESKTOP_TABLES = ("desktop_folders", "desktop_apps", "desktop_file_versions", "desktop_actions")


def create_desktop_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS desktop_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL,
            path TEXT NOT NULL UNIQUE,
            access TEXT NOT NULL DEFAULT 'read' CHECK(access IN ('read', 'read_write')),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS desktop_apps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL,
            path TEXT NOT NULL UNIQUE,
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
            builtin INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS desktop_file_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_id INTEGER NOT NULL REFERENCES desktop_folders(id) ON DELETE CASCADE,
            relative_path TEXT NOT NULL,
            content BLOB,
            existed INTEGER NOT NULL DEFAULT 1,
            actor_type TEXT NOT NULL,
            actor_id INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS desktop_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_type TEXT NOT NULL CHECK(actor_type IN ('user', 'agent', 'system')),
            actor_id INTEGER,
            kind TEXT NOT NULL,
            target TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('completed', 'failed', 'refused')),
            message TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_desktop_versions_file ON desktop_file_versions(folder_id, relative_path, id)")
    for verb in ("UPDATE", "DELETE"):
        cursor.execute(f"""
            CREATE TRIGGER IF NOT EXISTS prevent_desktop_action_{verb.lower()}
            BEFORE {verb} ON desktop_actions
            BEGIN SELECT RAISE(ABORT, 'Desktop action history is immutable.'); END
        """)
