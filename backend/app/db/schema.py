
from app.db.database import get_connection


def initialize_database():
    """Create the initial database tables."""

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

        connection.commit()
        print("Harvey database tables initialized successfully.")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()
