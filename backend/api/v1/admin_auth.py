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
    """Verify if a user has admin privileges.

    Admin status is determined by the user's assigned role only. An email being
    on the AUTHORIZED_ADMIN_EMAILS whitelist governs which roles a user may be
    granted (see resolve_user_role) but does not by itself confer admin access;
    a user explicitly assigned a non-admin role such as "Compliance Officer" is
    not an admin even if their email is allowlisted.

    Checks:
    - User role is in ["Admin", "General Counsel", "Senior Reviewer"]
    """
    return user.role in ADMIN_ROLES
