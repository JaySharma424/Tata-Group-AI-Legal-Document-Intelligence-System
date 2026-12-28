# Shared admin authorization module - consolidates AUTHORIZED_ADMIN_EMAILS
# This eliminates duplicate lists across auth.py, review.py, risk_review.py, and other files

# Owner account responsible for approving new registrations.
OWNER_ADMIN_EMAIL = "dhananjayraj8210@gmail.com"

# Authorized Admin Emails Whitelist
# Emails explicitly permitted to hold elevated Admin roles
AUTHORIZED_ADMIN_EMAILS = [
    OWNER_ADMIN_EMAIL,
    "admin@tata.com",
    "legal.admin@tata.com",
    "generalcounsel@tata.com",
    "senior.reviewer@tata.com"
]

ADMIN_ROLES = {"Admin", "General Counsel", "Senior Reviewer"}


def is_authorized_admin_email(email: str) -> bool:
    """Check an exact, normalized email against the admin allowlist."""
    return email.strip().lower() in AUTHORIZED_ADMIN_EMAILS


def is_owner_admin_email(email: str) -> bool:
    """Check whether an email belongs to the designated owner administrator."""
    return email.strip().lower() == OWNER_ADMIN_EMAIL


def resolve_user_role(
    email: str,
    requested_role: str,
    *,
    email_verified: bool = False,
) -> str:
    """Apply role rules, granting allowlisted access only after Google verification."""
    if email_verified and is_authorized_admin_email(email):
        return requested_role if requested_role in ADMIN_ROLES else "Admin"
    if not email_verified and requested_role in ADMIN_ROLES:
        return "Compliance Officer"
    return requested_role


def check_is_admin(user) -> bool:
    """Verify if a user has admin privileges via role or authorized email.

    Checks:
    - User role is in ["Admin", "General Counsel", "Senior Reviewer"]
    - User email is in the AUTHORIZED_ADMIN_EMAILS whitelist

    Note: Substring matching (e.g., "admin" in email) has been removed to prevent
    non-admin users with "admin" in their email from gaining elevated privileges.
    """
    email_lower = user.email.lower() if user.email else ""
    is_role_admin = user.role in ADMIN_ROLES
    is_email_admin = is_authorized_admin_email(email_lower)
    return is_role_admin or is_email_admin
