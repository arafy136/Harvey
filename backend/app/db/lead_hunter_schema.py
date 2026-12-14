"""Tables for the Lead Hunter: one row per job post researched, plus the owner's pitch settings."""

LEAD_HUNTER_TABLES = ("lead_hunter_settings", "lead_hunts")

DEFAULT_MODEL = "local"   # Harvey's own web search plus the local AI; Codex and Gemini are optional


def create_lead_hunter_tables(cursor):
    cursor.execute(f"""
        CREATE TABLE IF NOT EXISTS lead_hunter_settings (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            model TEXT NOT NULL DEFAULT '{DEFAULT_MODEL}',
            sender_name TEXT NOT NULL DEFAULT '',
            sender_email TEXT NOT NULL DEFAULT '',
            signature TEXT NOT NULL DEFAULT '',
            portfolio TEXT NOT NULL DEFAULT '',
            services TEXT NOT NULL DEFAULT '',
            rates TEXT NOT NULL DEFAULT '',
            style_sample TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("INSERT OR IGNORE INTO lead_hunter_settings (id) VALUES (1)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lead_hunts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_url TEXT NOT NULL DEFAULT '',
            job_text TEXT NOT NULL,
            client_info TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued', 'researching', 'ready', 'failed', 'emailed', 'replied', 'skipped')),
            stage TEXT NOT NULL DEFAULT '',
            company_name TEXT NOT NULL DEFAULT '',
            website TEXT NOT NULL DEFAULT '',
            job_json TEXT NOT NULL DEFAULT '{}',
            company_json TEXT NOT NULL DEFAULT '{}',
            checks_json TEXT NOT NULL DEFAULT '{}',
            people_json TEXT NOT NULL DEFAULT '[]',
            sources_json TEXT NOT NULL DEFAULT '[]',
            log_json TEXT NOT NULL DEFAULT '[]',
            chosen_person INTEGER NOT NULL DEFAULT 0,
            to_email TEXT NOT NULL DEFAULT '',
            email_subject TEXT NOT NULL DEFAULT '',
            email_body TEXT NOT NULL DEFAULT '',
            model_used TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            created_by INTEGER,
            emailed_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_lead_hunts_created ON lead_hunts(created_at)")
    # Added 2026-12: the "About the client" box from the job page (country, city, company size, history).
    columns = {row[1] for row in cursor.execute("PRAGMA table_info(lead_hunts)").fetchall()}
    if "client_info" not in columns:
        cursor.execute("ALTER TABLE lead_hunts ADD COLUMN client_info TEXT NOT NULL DEFAULT ''")
    # Added 2026-12-15: what came of the lead, so Harvey learns which leads pay and can show revenue.
    for column, kind in (("outcome", "TEXT NOT NULL DEFAULT ''"), ("deal_value", "REAL"),
                         ("deal_currency", "TEXT NOT NULL DEFAULT 'USD'"), ("outcome_at", "TEXT")):
        if column not in columns:
            cursor.execute(f"ALTER TABLE lead_hunts ADD COLUMN {column} {kind}")
    # Added 2026-12-12: the owner's company, standard extras and whether drafts carry an opt-out line.
    settings_columns = {row[1] for row in cursor.execute("PRAGMA table_info(lead_hunter_settings)").fetchall()}
    for column, kind in (("company_name", "TEXT NOT NULL DEFAULT ''"), ("company_url", "TEXT NOT NULL DEFAULT ''"),
                         ("always_include", "TEXT NOT NULL DEFAULT ''"), ("opt_out", "INTEGER NOT NULL DEFAULT 1")):
        if column not in settings_columns:
            cursor.execute(f"ALTER TABLE lead_hunter_settings ADD COLUMN {column} {kind}")
