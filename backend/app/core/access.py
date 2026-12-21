"""Role and permission definitions for Harvey's single-business account model."""

from enum import Enum


class Role(str, Enum):
    """Roles available to Harvey users."""

    ADMIN = "admin"
    OPERATOR = "operator"
    SALES = "sales"                     # sales staff: only the leads assigned to them


class Permission(str, Enum):
    """Application capabilities checked by API routes."""

    READ_BUSINESS_DATA = "read_business_data"
    OPERATE_BUSINESS_DATA = "operate_business_data"
    APPROVE_OUTREACH = "approve_outreach"
    MANAGE_SUPPRESSIONS = "manage_suppressions"
    MANAGE_USERS = "manage_users"
    MANAGE_SESSIONS = "manage_sessions"
    MANAGE_INTEGRATIONS = "manage_integrations"
    MANAGE_AUTOMATIONS = "manage_automations"
    APPROVE_SYSTEM_ACTIONS = "approve_system_actions"
    WORK_LEADS = "work_leads"           # open, move, comment on and schedule assigned leads


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.ADMIN: frozenset(Permission),
    Role.OPERATOR: frozenset({
        Permission.READ_BUSINESS_DATA,
        Permission.OPERATE_BUSINESS_DATA,
    }),
    Role.SALES: frozenset({
        Permission.WORK_LEADS,
    }),
}


def role_has_permission(role: Role | str, permission: Permission) -> bool:
    """Return whether a role is allowed to perform an application capability."""

    try:
        normalized_role = Role(role)
    except ValueError:
        return False

    return permission in ROLE_PERMISSIONS[normalized_role]
