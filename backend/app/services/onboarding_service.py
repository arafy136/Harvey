"""Internal client-onboarding projects and delivery-task management."""

from app.db.database import get_connection


VALID_ONBOARDING_STATUSES = {
    "discovery",
    "information_pending",
    "active_delivery",
    "review",
    "complete",
    "paused",
}
VALID_PRIORITIES = {"low", "normal", "high"}
VALID_TASK_STATUSES = {"todo", "in_progress", "blocked", "completed"}


def _positive_integer(value, field_name):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive whole number.")


def _required_text(value, field_name, maximum_length=10000):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} is required.")
    if len(value.strip()) > maximum_length:
        raise ValueError(f"{field_name} is too long.")
    return value.strip()


def _optional_text(value, field_name, maximum_length=10000):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text.")
    normalized = value.strip()
    if len(normalized) > maximum_length:
        raise ValueError(f"{field_name} is too long.")
    return normalized or None


def _get_onboarding(connection, onboarding_id):
    onboarding = connection.execute("""
        SELECT
            onboarding.*,
            companies.name AS company_name,
            users.email AS owner_email,
            COUNT(onboarding_tasks.id) AS task_count,
            COALESCE(SUM(
                CASE WHEN onboarding_tasks.status = 'completed' THEN 1 ELSE 0 END
            ), 0) AS completed_task_count
        FROM client_onboardings AS onboarding
        JOIN companies ON companies.id = onboarding.company_id
        LEFT JOIN users ON users.id = onboarding.owner_user_id
        LEFT JOIN onboarding_tasks ON onboarding_tasks.onboarding_id = onboarding.id
        WHERE onboarding.id = ?
        GROUP BY onboarding.id
    """, (onboarding_id,)).fetchone()
    if not onboarding:
        raise ValueError("Onboarding project does not exist.")
    return dict(onboarding)


def create_onboarding(
    company_id,
    project_name,
    service_scope=None,
    priority="normal",
    target_start_date=None,
    target_completion_date=None,
    notes=None,
    owner_user_id=None,
):
    """Create an internal delivery engagement for an existing company."""

    _positive_integer(company_id, "Company ID")
    project_name = _required_text(project_name, "Project name", 255)
    service_scope = _optional_text(service_scope, "Service scope", 10000)
    notes = _optional_text(notes, "Notes", 10000)
    target_start_date = _optional_text(target_start_date, "Target start date", 50)
    target_completion_date = _optional_text(
        target_completion_date, "Target completion date", 50
    )

    if priority not in VALID_PRIORITIES:
        raise ValueError("Invalid onboarding priority.")

    if owner_user_id is not None:
        _positive_integer(owner_user_id, "Owner user ID")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        company = cursor.execute(
            "SELECT id FROM companies WHERE id = ?", (company_id,)
        ).fetchone()
        if not company:
            raise ValueError("Company does not exist.")

        if owner_user_id is not None:
            owner = cursor.execute("""
                SELECT id FROM users
                WHERE id = ? AND account_status = 'active'
            """, (owner_user_id,)).fetchone()
            if not owner:
                raise ValueError("Onboarding owner does not exist or is disabled.")

        cursor.execute("""
            INSERT INTO client_onboardings (
                company_id, project_name, service_scope, priority,
                target_start_date, target_completion_date, notes, owner_user_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            company_id,
            project_name,
            service_scope,
            priority,
            target_start_date,
            target_completion_date,
            notes,
            owner_user_id,
        ))
        onboarding = _get_onboarding(connection, cursor.lastrowid)
        connection.commit()
        return onboarding
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def list_onboardings(status=None):
    """List delivery engagements, newest first, with task progress."""

    if status is not None and status not in VALID_ONBOARDING_STATUSES:
        raise ValueError("Invalid onboarding status.")

    connection = get_connection()
    try:
        query = """
            SELECT
                onboarding.*,
                companies.name AS company_name,
                users.email AS owner_email,
                COUNT(onboarding_tasks.id) AS task_count,
                COALESCE(SUM(
                    CASE WHEN onboarding_tasks.status = 'completed' THEN 1 ELSE 0 END
                ), 0) AS completed_task_count
            FROM client_onboardings AS onboarding
            JOIN companies ON companies.id = onboarding.company_id
            LEFT JOIN users ON users.id = onboarding.owner_user_id
            LEFT JOIN onboarding_tasks ON onboarding_tasks.onboarding_id = onboarding.id
        """
        parameters = []
        if status is not None:
            query += " WHERE onboarding.status = ?"
            parameters.append(status)
        query += """
            GROUP BY onboarding.id
            ORDER BY
                CASE onboarding.priority
                    WHEN 'high' THEN 1
                    WHEN 'normal' THEN 2
                    ELSE 3
                END,
                onboarding.updated_at DESC,
                onboarding.id DESC
        """
        return [dict(row) for row in connection.execute(query, parameters).fetchall()]
    finally:
        connection.close()


def get_onboarding(onboarding_id):
    """Return one engagement and its delivery tasks."""

    _positive_integer(onboarding_id, "Onboarding ID")
    connection = get_connection()
    try:
        onboarding = _get_onboarding(connection, onboarding_id)
        tasks = connection.execute("""
            SELECT tasks.*, users.email AS assignee_email
            FROM onboarding_tasks AS tasks
            LEFT JOIN users ON users.id = tasks.assignee_user_id
            WHERE tasks.onboarding_id = ?
            ORDER BY
                CASE tasks.status
                    WHEN 'blocked' THEN 1
                    WHEN 'in_progress' THEN 2
                    WHEN 'todo' THEN 3
                    ELSE 4
                END,
                tasks.due_date ASC,
                tasks.id ASC
        """, (onboarding_id,)).fetchall()
        return {"onboarding": onboarding, "tasks": [dict(task) for task in tasks]}
    finally:
        connection.close()


def create_onboarding_task(
    onboarding_id,
    title,
    description=None,
    due_date=None,
    assignee_user_id=None,
):
    """Add a delivery task to an onboarding engagement."""

    _positive_integer(onboarding_id, "Onboarding ID")
    title = _required_text(title, "Task title", 255)
    description = _optional_text(description, "Task description", 10000)
    due_date = _optional_text(due_date, "Due date", 50)
    if assignee_user_id is not None:
        _positive_integer(assignee_user_id, "Assignee user ID")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        _get_onboarding(connection, onboarding_id)
        if assignee_user_id is not None:
            assignee = cursor.execute("""
                SELECT id FROM users
                WHERE id = ? AND account_status = 'active'
            """, (assignee_user_id,)).fetchone()
            if not assignee:
                raise ValueError("Task assignee does not exist or is disabled.")

        cursor.execute("""
            INSERT INTO onboarding_tasks (
                onboarding_id, title, description, due_date, assignee_user_id
            )
            VALUES (?, ?, ?, ?, ?)
        """, (onboarding_id, title, description, due_date, assignee_user_id))
        task = cursor.execute("""
            SELECT * FROM onboarding_tasks WHERE id = ?
        """, (cursor.lastrowid,)).fetchone()
        connection.commit()
        return dict(task)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def update_task_status(task_id, status):
    """Move a delivery task through its accountable workflow state."""

    _positive_integer(task_id, "Task ID")
    if status not in VALID_TASK_STATUSES:
        raise ValueError("Invalid task status.")

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("""
            UPDATE onboarding_tasks
            SET status = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (status, task_id))
        if cursor.rowcount != 1:
            raise ValueError("Onboarding task does not exist.")
        task = cursor.execute("""
            SELECT * FROM onboarding_tasks WHERE id = ?
        """, (task_id,)).fetchone()
        connection.commit()
        return dict(task)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
