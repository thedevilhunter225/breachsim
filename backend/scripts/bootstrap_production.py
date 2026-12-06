"""Create the first production organization and MFA-protected administrator.

Run after ``alembic upgrade head``. An active MFA-protected administrator and
platform operator may be the same account. Once both roles are covered, the
command exits without reading bootstrap credentials or changing the accounts.
"""

from __future__ import annotations

import sys

import pyotp

from app.core.config import is_production_environment, settings
from app.core.security import hash_password, password_is_strong
from app.db.session import SessionLocal
from app.models.entities import Organization, OrganizationBranding, Role, User, UserRoleLink
from app.models.enums import UserRole
from app.services.domains import ensure_platform_landing_domain
from app.services.policy_engine import get_or_create_policy
from app.services.seed import ensure_failure_reasons, ensure_roles, ensure_training_modules


def main() -> int:
    if not is_production_environment(settings.environment):
        print("Refusing production bootstrap unless ENVIRONMENT=production.", file=sys.stderr)
        return 2

    db = SessionLocal()
    try:
        organization = db.query(Organization).filter(Organization.slug == settings.bootstrap_org_slug).first()
        if organization:
            if organization.suspended_at is not None:
                print("Cannot bootstrap a suspended organization.", file=sys.stderr)
                return 2
            required_roles = {UserRole.ADMIN, UserRole.PLATFORM_OPERATOR}
            protected_roles = (
                db.query(Role.name)
                .join(UserRoleLink, UserRoleLink.role_id == Role.id)
                .join(User, User.id == UserRoleLink.user_id)
                .filter(
                    User.organization_id == organization.id,
                    User.is_active.is_(True),
                    User.mfa_enabled.is_(True),
                    User.mfa_secret.is_not(None),
                    Role.name.in_(required_roles),
                )
                .distinct()
                .all()
            )
            if {role for (role,) in protected_roles} == required_roles:
                print("An active MFA-protected administrator and platform operator already exist.")
                return 0

        accounts = [
            (
                settings.bootstrap_admin_email,
                settings.bootstrap_admin_name,
                settings.bootstrap_admin_password,
                settings.bootstrap_admin_mfa_secret,
                "BOOTSTRAP_ADMIN",
                (UserRole.ADMIN, UserRole.PLATFORM_OPERATOR),
            )
        ]
        if any(
            (
                settings.bootstrap_reviewer_email,
                settings.bootstrap_reviewer_password,
                settings.bootstrap_reviewer_mfa_secret,
            )
        ):
            accounts.append(
                (
                    settings.bootstrap_reviewer_email,
                    settings.bootstrap_reviewer_name,
                    settings.bootstrap_reviewer_password,
                    settings.bootstrap_reviewer_mfa_secret,
                    "BOOTSTRAP_REVIEWER",
                    (UserRole.ADMIN,),
                )
            )
        for email, _name, password, mfa_secret, label, _roles in accounts:
            if not email or not email.strip() or not password or not mfa_secret:
                print(f"{label} requires an email, password, and MFA secret.", file=sys.stderr)
                return 2
            if not password_is_strong(str(password)):
                print(
                    f"{label}_PASSWORD must be at least 14 characters and contain upper, lower, digit, and symbol.",
                    file=sys.stderr,
                )
                return 2
            try:
                pyotp.TOTP(str(mfa_secret)).now()
            except Exception:
                print(f"{label}_MFA_SECRET must be a valid base32 TOTP secret.", file=sys.stderr)
                return 2
        normalized_emails = [str(email).strip().lower() for email, _name, _password, _mfa, _label, _roles in accounts]
        if len(set(normalized_emails)) != len(accounts):
            print("Bootstrap administrator and reviewer emails must be different.", file=sys.stderr)
            return 2
        passwords = [str(password) for _email, _name, password, _mfa, _label, _roles in accounts]
        if len(set(passwords)) != len(accounts):
            print("Bootstrap administrator passwords must be different.", file=sys.stderr)
            return 2

        roles = ensure_roles(db)
        if not organization:
            organization = Organization(
                name=settings.bootstrap_org_name,
                slug=settings.bootstrap_org_slug,
                timezone=settings.bootstrap_org_timezone,
            )
            db.add(organization)
            db.flush()
        ensure_platform_landing_domain(db, organization)
        if not db.query(OrganizationBranding).filter(OrganizationBranding.organization_id == organization.id).first():
            db.add(OrganizationBranding(organization_id=organization.id, sender_name=organization.name))

        ensure_failure_reasons(db)
        ensure_training_modules(db, organization)
        get_or_create_policy(db, organization.id)
        for normalized_email, (_email, full_name, password, mfa_secret, _label, account_roles) in zip(
            normalized_emails, accounts, strict=True
        ):
            user = db.query(User).filter(User.email == normalized_email).first()
            if user and user.organization_id != organization.id:
                print(f"Cannot bootstrap {normalized_email}: email belongs to another organization.", file=sys.stderr)
                db.rollback()
                return 2
            if user and not user.is_active:
                print("Cannot bootstrap an inactive account.", file=sys.stderr)
                db.rollback()
                return 2
            if not user:
                user = User(
                    organization_id=organization.id,
                    email=normalized_email,
                    full_name=full_name,
                    password_hash=hash_password(str(password)),
                    mfa_enabled=True,
                    mfa_secret=str(mfa_secret),
                    mfa_recovery_hashes=[],
                )
                db.add(user)
                db.flush()
            elif not user.mfa_enabled or not user.mfa_secret:
                user.mfa_enabled = True
                user.mfa_secret = str(mfa_secret)
            for role_name in account_roles:
                if not db.query(UserRoleLink).filter(
                    UserRoleLink.user_id == user.id,
                    UserRoleLink.role_id == roles[role_name].id,
                ).first():
                    db.add(UserRoleLink(user_id=user.id, role_id=roles[role_name].id))
        db.commit()
        print("Production administrator bootstrap complete.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
