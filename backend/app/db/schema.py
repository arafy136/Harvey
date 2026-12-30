
from app.db.agent_schema import create_agent_tables
from app.db.database import get_connection
from app.db.desktop_schema import create_desktop_tables
from app.core.focus import create_focus_table
from app.services.voice_commands import create_voice_table
from app.services.lead_autopilot import create_autopilot_tables
from app.services.auto_send import create_auto_send_tables
from app.services.first_email_service import create_first_email_tables
from app.services.followup_service import create_followup_tables
from app.services.decision_maker_service import create_decision_maker_tables
from app.services.calendar_service import create_calendar_tables
from app.services.deal_service import create_deal_tables
from app.services.goal_service import create_goal_tables
from app.services.phone_service import create_phone_tables
from app.services.site_check import create_prospect_tables
from app.services.card_service import create_card_tables
from app.services.invoice_service import create_invoice_tables
from app.services.reply_writer import create_reply_tables
from app.services.lead_finder import create_finder_tables
from app.services.loss_estimate import create_estimate_table
from app.services.lead_scoring_line import create_scoring_tables
from app.services.inbox_service import create_inbox_tables
from app.db.lead_hunter_schema import create_lead_hunter_tables
from app.db.operator_schema import create_operator_tables


def _ensure_column(cursor, table_name, column_definition):
    """Apply a narrow additive column migration to an existing local database."""

    column_name = column_definition.split()[0]
    columns = {
        row["name"] for row in cursor.execute(f"PRAGMA table_info({table_name})")
    }
    if column_name not in columns:
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_definition}")


def _upgrade_users(cursor):
    """Older databases: the users table allowed only admin and operator and had no name. SQLite cannot
    change a CHECK, so the table is rebuilt once with the same rows (sessions keep pointing at it)."""
    sql = cursor.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone()[0]
    if "'sales'" in sql:
        return
    have = {row[1] for row in cursor.execute("PRAGMA table_info(users)")}
    cursor.execute("PRAGMA foreign_keys = OFF")
    cursor.execute("""
        CREATE TABLE users_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('admin', 'operator', 'sales')),
            display_name TEXT NOT NULL DEFAULT '',
            account_status TEXT NOT NULL DEFAULT 'active'
                CHECK(account_status IN ('active', 'disabled')),
            last_login_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    name = "display_name" if "display_name" in have else "''"
    cursor.execute(f"""INSERT INTO users_new (id, email, password_hash, role, display_name, account_status,
                                              last_login_at, created_at, updated_at)
                       SELECT id, email, password_hash, role, {name}, account_status, last_login_at, created_at, updated_at
                       FROM users""")
    cursor.execute("DROP TABLE users")
    cursor.execute("ALTER TABLE users_new RENAME TO users")
    cursor.connection.commit()
    cursor.execute("PRAGMA foreign_keys = ON")


def initialize_database():
    """Create Harvey's business and local-authentication tables."""

    connection = get_connection()

    try:
        cursor = connection.cursor()

        # Companies table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS companies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                website TEXT,
                industry TEXT,
                country TEXT,
                city TEXT,
                company_size TEXT,
                description TEXT,
                source TEXT,
                status TEXT NOT NULL DEFAULT 'new',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Prospects table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS prospects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER NOT NULL,
                full_name TEXT,
                job_title TEXT,
                email TEXT,
                phone TEXT,
                linkedin_url TEXT,
                is_decision_maker INTEGER NOT NULL DEFAULT 0,
                contact_verification TEXT NOT NULL DEFAULT 'unverified',
                lead_score INTEGER NOT NULL DEFAULT 0,
                qualification_status TEXT NOT NULL DEFAULT 'new',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (company_id)
                    REFERENCES companies(id)
                    ON DELETE CASCADE
            )
        """)

        # Frequently used lookup indexes
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_companies_status
            ON companies(status)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_prospects_company_id
            ON prospects(company_id)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_prospects_lead_score
            ON prospects(lead_score)
        """)


        # Lead scoring history table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS lead_score_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prospect_id INTEGER NOT NULL,
                previous_score INTEGER,
                new_score INTEGER NOT NULL,
                previous_status TEXT,
                new_status TEXT NOT NULL,
                scoring_breakdown TEXT NOT NULL,
                evidence TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (prospect_id)
                    REFERENCES prospects(id)
                    ON DELETE CASCADE
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_score_history_prospect
            ON lead_score_history(prospect_id)
        """)

        # Company research and intelligence table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS company_research (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER NOT NULL,
                research_type TEXT NOT NULL,
                finding TEXT NOT NULL,
                evidence TEXT NOT NULL,
                source_url TEXT,
                related_service TEXT,
                confidence_level TEXT NOT NULL DEFAULT 'medium',
                verification_status TEXT NOT NULL DEFAULT 'unverified',
                estimated_impact TEXT,
                researched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (company_id)
                    REFERENCES companies(id)
                    ON DELETE CASCADE
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_company_id
            ON company_research(company_id)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_research_type
            ON company_research(research_type)
        """)

        # Shared decision intelligence and audit history
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS decision_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER,
                prospect_id INTEGER,
                decision_type TEXT NOT NULL,
                decision TEXT NOT NULL,
                reasoning TEXT NOT NULL,
                evidence TEXT NOT NULL,
                weaknesses TEXT,
                recommended_action TEXT,
                confidence_level TEXT NOT NULL DEFAULT 'medium',
                score INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (company_id)
                    REFERENCES companies(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (prospect_id)
                    REFERENCES prospects(id)
                    ON DELETE CASCADE
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_decisions_company
            ON decision_records(company_id)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_decisions_prospect
            ON decision_records(prospect_id)
        """)

        # Permanent outreach suppression records
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS outreach_suppressions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                identifier_type TEXT NOT NULL,
                identifier_value TEXT NOT NULL,
                suppression_scope TEXT NOT NULL,
                company_id INTEGER,
                prospect_id INTEGER,
                reason TEXT NOT NULL,
                source TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (company_id)
                    REFERENCES companies(id)
                    ON DELETE SET NULL,

                FOREIGN KEY (prospect_id)
                    REFERENCES prospects(id)
                    ON DELETE SET NULL,

                UNIQUE(identifier_type, identifier_value, suppression_scope)
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_suppressions_status
            ON outreach_suppressions(status)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_suppressions_prospect
            ON outreach_suppressions(prospect_id)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_suppressions_company
            ON outreach_suppressions(company_id)
        """)


        # Immutable suppression audit history
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS suppression_audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                suppression_id INTEGER NOT NULL,
                action TEXT NOT NULL
                    CHECK(action IN ('deactivated', 'reactivated')),
                actor TEXT NOT NULL,
                reason TEXT NOT NULL,
                authorization_reference TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (suppression_id)
                    REFERENCES outreach_suppressions(id)
                    ON DELETE RESTRICT
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_suppression_audit_record
            ON suppression_audit_events(suppression_id)
        """)

        # Local single-business account records.  These tables intentionally do
        # not add tenant or organisation identifiers to any business table.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('admin', 'operator', 'sales')),
                display_name TEXT NOT NULL DEFAULT '',
                account_status TEXT NOT NULL DEFAULT 'active'
                    CHECK(account_status IN ('active', 'disabled')),
                last_login_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        _upgrade_users(cursor)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                revoked_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE RESTRICT
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_user_sessions_user_id
            ON user_sessions(user_id)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_user_sessions_expires_at
            ON user_sessions(expires_at)
        """)

        # Internal client-onboarding records.  A company can progress from a
        # qualified lead into one or more delivery engagements without turning
        # Harvey into a multi-tenant product.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS client_onboardings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER NOT NULL,
                project_name TEXT NOT NULL,
                service_scope TEXT,
                status TEXT NOT NULL DEFAULT 'discovery'
                    CHECK(status IN (
                        'discovery',
                        'information_pending',
                        'active_delivery',
                        'review',
                        'complete',
                        'paused'
                    )),
                priority TEXT NOT NULL DEFAULT 'normal'
                    CHECK(priority IN ('low', 'normal', 'high')),
                target_start_date TEXT,
                target_completion_date TEXT,
                notes TEXT,
                owner_user_id INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (company_id)
                    REFERENCES companies(id)
                    ON DELETE RESTRICT,

                FOREIGN KEY (owner_user_id)
                    REFERENCES users(id)
                    ON DELETE SET NULL,

                UNIQUE(company_id, project_name)
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_onboardings_company
            ON client_onboardings(company_id)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_onboardings_status
            ON client_onboardings(status)
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS onboarding_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                onboarding_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT,
                status TEXT NOT NULL DEFAULT 'todo'
                    CHECK(status IN ('todo', 'in_progress', 'blocked', 'completed')),
                due_date TEXT,
                assignee_user_id INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (onboarding_id)
                    REFERENCES client_onboardings(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (assignee_user_id)
                    REFERENCES users(id)
                    ON DELETE SET NULL
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_onboarding_tasks_onboarding
            ON onboarding_tasks(onboarding_id)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_onboarding_tasks_status
            ON onboarding_tasks(status)
        """)

        # Internal outreach preparation and approval.  These records describe
        # messages only; Harvey deliberately does not send email or connect to
        # any mail provider from this module.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS outreach_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prospect_id INTEGER NOT NULL,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft'
                    CHECK(status IN (
                        'draft',
                        'pending_approval',
                        'approved',
                        'rejected'
                    )),
                created_by_user_id INTEGER NOT NULL,
                reviewed_by_user_id INTEGER,
                review_note TEXT,
                reviewed_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (prospect_id)
                    REFERENCES prospects(id)
                    ON DELETE RESTRICT,

                FOREIGN KEY (created_by_user_id)
                    REFERENCES users(id)
                    ON DELETE RESTRICT,

                FOREIGN KEY (reviewed_by_user_id)
                    REFERENCES users(id)
                    ON DELETE RESTRICT
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_outreach_drafts_status
            ON outreach_drafts(status)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_outreach_drafts_prospect
            ON outreach_drafts(prospect_id)
        """)

        # The append-only event trail explains each state transition and
        # remains available even if a rejected draft is corrected and
        # resubmitted later.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS outreach_approval_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                outreach_draft_id INTEGER NOT NULL,
                action TEXT NOT NULL
                    CHECK(action IN (
                        'draft_created',
                        'submitted',
                        'approved',
                        'rejected'
                    )),
                actor_user_id INTEGER NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (outreach_draft_id)
                    REFERENCES outreach_drafts(id)
                    ON DELETE RESTRICT,

                FOREIGN KEY (actor_user_id)
                    REFERENCES users(id)
                    ON DELETE RESTRICT
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_outreach_events_draft
            ON outreach_approval_events(outreach_draft_id)
        """)

        # Connection metadata intentionally contains no passwords, OAuth
        # refresh tokens, or API keys.  cPanel mailbox passwords live only in
        # the host operating system's credential vault.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS integration_connections (
                provider TEXT PRIMARY KEY
                    CHECK(provider IN ('cpanel_mail', 'google_calendar')),
                status TEXT NOT NULL DEFAULT 'not_configured'
                    CHECK(status IN (
                        'not_configured',
                        'connected',
                        'assistant_connected',
                        'oauth_required',
                        'error'
                    )),
                account_email TEXT,
                configuration_json TEXT NOT NULL DEFAULT '{}',
                last_error TEXT,
                connected_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Immutable-ish operational record of actual delivery attempts.  The
        # message content remains on the approved draft; this table stores
        # delivery state and a provider message identifier only.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS outbound_email_deliveries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                outreach_draft_id INTEGER NOT NULL UNIQUE,
                provider TEXT NOT NULL DEFAULT 'cpanel_mail'
                    CHECK(provider = 'cpanel_mail'),
                recipient_email TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'sending'
                    CHECK(status IN ('sending', 'sent', 'failed')),
                provider_message_id TEXT,
                safe_error_message TEXT,
                requested_by_user_id INTEGER NOT NULL,
                sent_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (outreach_draft_id)
                    REFERENCES outreach_drafts(id)
                    ON DELETE RESTRICT,

                FOREIGN KEY (requested_by_user_id)
                    REFERENCES users(id)
                    ON DELETE RESTRICT
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_email_deliveries_status
            ON outbound_email_deliveries(status)
        """)

        # Voice-model configuration is deliberately separate from integration
        # records: it keeps only the selected model and voice.  The OpenAI API
        # key is stored exclusively in the operating-system credential vault.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS voice_ai_configuration (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                model TEXT NOT NULL,
                voice TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # The free local provider stores only a model preference.  Ollama runs
        # on this computer and needs neither an API key nor a cloud account.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS voice_local_configuration (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                model TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Prospect Finder keeps a reproducible record of public company
        # discovery. It deliberately stores company-level candidates only;
        # individual contact enrichment and outreach remain separate, guarded
        # workflows.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS prospecting_searches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                search_query TEXT NOT NULL,
                industry TEXT,
                country TEXT,
                city TEXT,
                company_size TEXT,
                service_focus TEXT,
                provider TEXT NOT NULL DEFAULT 'bing_rss'
                    CHECK(provider = 'bing_rss'),
                result_count INTEGER NOT NULL DEFAULT 0,
                created_by_user_id INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (created_by_user_id)
                    REFERENCES users(id)
                    ON DELETE SET NULL
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_prospecting_searches_created
            ON prospecting_searches(created_at DESC)
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS prospecting_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                search_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                website TEXT,
                source_url TEXT NOT NULL,
                source_title TEXT,
                summary TEXT,
                industry TEXT,
                country TEXT,
                city TEXT,
                status TEXT NOT NULL DEFAULT 'new'
                    CHECK(status IN ('new', 'imported', 'dismissed')),
                imported_company_id INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (search_id)
                    REFERENCES prospecting_searches(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (imported_company_id)
                    REFERENCES companies(id)
                    ON DELETE SET NULL,

                UNIQUE(search_id, source_url)
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_prospecting_candidates_search
            ON prospecting_candidates(search_id, status)
        """)

        # A single local mission drives Harvey's recurring prospecting work.
        # It is intentionally company-focused and cannot send email, create
        # meetings, or access personal contact data.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS prospecting_autopilot_settings (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
                search_query TEXT NOT NULL DEFAULT '',
                industry TEXT,
                country TEXT,
                city TEXT,
                company_size TEXT,
                service_focus TEXT,
                run_interval_hours INTEGER NOT NULL DEFAULT 24
                    CHECK(run_interval_hours BETWEEN 1 AND 168),
                max_results INTEGER NOT NULL DEFAULT 10
                    CHECK(max_results BETWEEN 1 AND 20),
                auto_import_enabled INTEGER NOT NULL DEFAULT 0
                    CHECK(auto_import_enabled IN (0, 1)),
                auto_import_min_score INTEGER NOT NULL DEFAULT 80
                    CHECK(auto_import_min_score BETWEEN 0 AND 100),
                last_run_at TEXT,
                last_result_summary TEXT,
                last_error TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS prospecting_autopilot_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                status TEXT NOT NULL
                    CHECK(status IN ('running', 'completed', 'failed')),
                search_id INTEGER,
                result_count INTEGER NOT NULL DEFAULT 0,
                shortlisted_count INTEGER NOT NULL DEFAULT 0,
                imported_count INTEGER NOT NULL DEFAULT 0,
                summary TEXT,
                safe_error_message TEXT,
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                completed_at TEXT,

                FOREIGN KEY (search_id)
                    REFERENCES prospecting_searches(id)
                    ON DELETE SET NULL
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_autopilot_runs_started
            ON prospecting_autopilot_runs(started_at DESC)
        """)

        # Every autonomous recommendation remains explainable and linked to
        # the exact public candidate that triggered it.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS prospecting_candidate_decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_id INTEGER NOT NULL,
                autopilot_run_id INTEGER,
                decision TEXT NOT NULL
                    CHECK(decision IN ('shortlist', 'needs_review')),
                score INTEGER NOT NULL CHECK(score BETWEEN 0 AND 100),
                reasoning TEXT NOT NULL,
                evidence TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (candidate_id)
                    REFERENCES prospecting_candidates(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (autopilot_run_id)
                    REFERENCES prospecting_autopilot_runs(id)
                    ON DELETE SET NULL
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_candidate_decisions_candidate
            ON prospecting_candidate_decisions(candidate_id, id DESC)
        """)

        # Mission Control is Harvey's outcome-driven operating layer. These
        # tables sit alongside the established business records; they do not
        # alter the existing seven business tables or introduce tenants.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS business_operating_context (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                business_name TEXT NOT NULL DEFAULT 'The Nova Tek',
                services TEXT NOT NULL DEFAULT '',
                ideal_customer_profile TEXT NOT NULL DEFAULT '',
                brand_voice TEXT NOT NULL DEFAULT 'Clear, direct and evidence-led.',
                operating_constraints TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS autonomous_missions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                outcome TEXT NOT NULL,
                success_definition TEXT,
                priority TEXT NOT NULL DEFAULT 'normal'
                    CHECK(priority IN ('normal', 'high')),
                status TEXT NOT NULL DEFAULT 'planning'
                    CHECK(status IN (
                        'planning', 'active', 'blocked', 'completed', 'cancelled'
                    )),
                plan_json TEXT NOT NULL DEFAULT '[]',
                context_snapshot_json TEXT NOT NULL DEFAULT '{}',
                created_by_user_id INTEGER,
                started_at TEXT,
                completed_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (created_by_user_id)
                    REFERENCES users(id)
                    ON DELETE SET NULL
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_autonomous_missions_status
            ON autonomous_missions(status, updated_at DESC)
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS mission_workers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id INTEGER NOT NULL,
                worker_key TEXT NOT NULL,
                name TEXT NOT NULL,
                purpose TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK(status IN ('queued', 'working', 'blocked', 'completed', 'paused')),
                output_summary TEXT,
                blocker TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (mission_id)
                    REFERENCES autonomous_missions(id)
                    ON DELETE CASCADE,

                UNIQUE(mission_id, worker_key)
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_mission_workers_mission
            ON mission_workers(mission_id, id)
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS mission_receipts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id INTEGER NOT NULL,
                worker_id INTEGER,
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (mission_id)
                    REFERENCES autonomous_missions(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (worker_id)
                    REFERENCES mission_workers(id)
                    ON DELETE SET NULL
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_mission_receipts_mission
            ON mission_receipts(mission_id, id DESC)
        """)

        # Lead Intelligence separates observable buying intent from cold
        # website opportunity research. Platform connections are explicit so
        # Harvey never impersonates a source it cannot lawfully access.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS lead_source_connections (
                source_key TEXT PRIMARY KEY
                    CHECK(source_key IN (
                        'manual_intent', 'public_website', 'upwork', 'freelancer',
                        'reddit', 'linkedin', 'threads'
                    )),
                display_name TEXT NOT NULL,
                lane TEXT NOT NULL CHECK(lane IN ('warm', 'cold', 'both')),
                status TEXT NOT NULL DEFAULT 'needs_access'
                    CHECK(status IN ('ready', 'needs_access', 'connected', 'paused')),
                access_note TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        _ensure_column(
            cursor,
            "lead_source_connections",
            "configuration_json TEXT NOT NULL DEFAULT '{}'",
        )
        _ensure_column(cursor, "lead_source_connections", "last_verified_at TEXT")
        _ensure_column(
            cursor,
            "lead_source_connections",
            "verification_note TEXT NOT NULL DEFAULT ''",
        )

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS lead_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lane TEXT NOT NULL CHECK(lane IN ('warm', 'cold')),
                source_key TEXT NOT NULL,
                title TEXT NOT NULL,
                brief TEXT NOT NULL DEFAULT '',
                source_url TEXT,
                business_name TEXT,
                budget_text TEXT,
                target_website TEXT,
                detected_services_json TEXT NOT NULL DEFAULT '[]',
                evidence_json TEXT NOT NULL DEFAULT '[]',
                intent_score INTEGER NOT NULL DEFAULT 0
                    CHECK(intent_score BETWEEN 0 AND 100),
                status TEXT NOT NULL DEFAULT 'new'
                    CHECK(status IN ('new', 'researched', 'qualified', 'dismissed')),
                created_by_user_id INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (source_key)
                    REFERENCES lead_source_connections(source_key)
                    ON DELETE RESTRICT,

                FOREIGN KEY (created_by_user_id)
                    REFERENCES users(id)
                    ON DELETE SET NULL
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_lead_signals_queue
            ON lead_signals(status, lane, intent_score DESC, id DESC)
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS lead_signal_research (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                signal_id INTEGER NOT NULL,
                research_type TEXT NOT NULL,
                finding TEXT NOT NULL,
                evidence_json TEXT NOT NULL DEFAULT '{}',
                source_url TEXT,
                confidence_level TEXT NOT NULL DEFAULT 'medium'
                    CHECK(confidence_level IN ('high', 'medium', 'low')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (signal_id)
                    REFERENCES lead_signals(id)
                    ON DELETE CASCADE
            )
        """)

        # Track provider project IDs independently of titles or changing URLs.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS freelancer_lead_imports (
                project_id INTEGER PRIMARY KEY,
                signal_id INTEGER NOT NULL UNIQUE REFERENCES lead_signals(id) ON DELETE CASCADE,
                imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_lead_signal_research_signal
            ON lead_signal_research(signal_id, id DESC)
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS lead_contact_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                signal_id INTEGER NOT NULL,
                full_name TEXT,
                job_title TEXT,
                email TEXT,
                phone TEXT,
                linkedin_url TEXT,
                source_url TEXT,
                visibility TEXT NOT NULL DEFAULT 'public_business'
                    CHECK(visibility IN ('public_business', 'unknown')),
                verification_status TEXT NOT NULL DEFAULT 'unverified'
                    CHECK(verification_status IN ('unverified', 'verified', 'dismissed')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (signal_id)
                    REFERENCES lead_signals(id)
                    ON DELETE CASCADE
            )
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_lead_contact_candidates_signal
            ON lead_contact_candidates(signal_id, verification_status)
        """)

        # Per-administrator, revocable permissions for supported system actions.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS os_action_grants (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                kind TEXT NOT NULL CHECK(kind IN ('list_folder', 'open_website', 'open_app')),
                enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(user_id, kind)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS os_action_grant_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                kind TEXT NOT NULL,
                event_type TEXT NOT NULL CHECK(event_type IN ('granted', 'revoked')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Permissioned operating-system actions and their append-only history.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS os_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                arguments_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','running','completed','failed','denied')),
                requested_by INTEGER NOT NULL REFERENCES users(id),
                approved_by INTEGER REFERENCES users(id),
                result_json TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TEXT NOT NULL DEFAULT (datetime('now', '+15 minutes')),
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS os_action_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_id INTEGER NOT NULL REFERENCES os_actions(id),
                actor_id INTEGER NOT NULL REFERENCES users(id),
                event_type TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_os_action_event_update
            BEFORE UPDATE ON os_action_events
            BEGIN SELECT RAISE(ABORT, 'OS action history is immutable.'); END
        """)
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_os_action_event_delete
            BEFORE DELETE ON os_action_events
            BEGIN SELECT RAISE(ABORT, 'OS action history is immutable.'); END
        """)

        # Prevent modification or deletion of audit history
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_suppression_audit_update
            BEFORE UPDATE ON suppression_audit_events
            BEGIN
                SELECT RAISE(ABORT, 'Suppression audit history is immutable.');
            END
        """)

        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_suppression_audit_delete
            BEFORE DELETE ON suppression_audit_events
            BEGIN
                SELECT RAISE(ABORT, 'Suppression audit history cannot be deleted.');
            END
        """)

        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_outreach_event_update
            BEFORE UPDATE ON outreach_approval_events
            BEGIN
                SELECT RAISE(ABORT, 'Outreach approval history is immutable.');
            END
        """)

        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS prevent_outreach_event_delete
            BEFORE DELETE ON outreach_approval_events
            BEGIN
                SELECT RAISE(ABORT, 'Outreach approval history cannot be deleted.');
            END
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS voice_provider_selection (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                provider TEXT NOT NULL CHECK(provider IN ('local', 'gemini'))
            )
        """)
        create_agent_tables(cursor)
        create_desktop_tables(cursor)
        create_operator_tables(cursor)
        create_lead_hunter_tables(cursor)
        create_focus_table(cursor)
        create_voice_table(cursor)
        create_autopilot_tables(cursor)
        create_followup_tables(cursor)
        create_first_email_tables(cursor)
        create_auto_send_tables(cursor)
        create_inbox_tables(cursor)
        create_decision_maker_tables(cursor)
        create_scoring_tables(cursor)
        create_finder_tables(cursor)
        create_estimate_table(cursor)
        create_deal_tables(cursor)
        create_invoice_tables(cursor)
        create_card_tables(cursor)
        create_calendar_tables(cursor)
        create_reply_tables(cursor)
        create_goal_tables(cursor)
        create_phone_tables(cursor)
        create_prospect_tables(cursor)
        connection.commit()
        print("Harvey database tables initialized successfully.")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()
