from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import Base
from app.models.entities import Employee, FailureReason, Organization, OrganizationDomain, Role, User
from app.models.enums import DomainKind, DomainPurpose, VerificationStatus
from app.services.domains import ensure_platform_landing_domain
from app.services.policy_engine import get_or_create_policy
from app.services.seed import seed_database


def test_startup_can_initialize_reference_data_without_bootstrapping_sample_workspace(monkeypatch):
    monkeypatch.setattr(settings, "bootstrap_demo_workspace", False)
    monkeypatch.setattr(settings, "seed_demo_content", True)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        seed_database(db)

        assert db.query(Role).count() > 0
        assert db.query(FailureReason).count() > 0
        assert db.query(Organization).count() == 0
        assert db.query(User).count() == 0
        assert db.query(Employee).count() == 0
    engine.dispose()


def test_verified_managed_domain_survives_workspace_rename(monkeypatch):
    monkeypatch.setattr(settings, "platform_training_domain", "breachsim.example.org")
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        workspace = Organization(name="BreachSim", slug="breachsim")
        db.add(workspace)
        db.flush()
        domain = OrganizationDomain(
            organization_id=workspace.id,
            hostname="breachsim.example.org",
            purpose=DomainPurpose.LANDING,
            kind=DomainKind.PLATFORM,
            status=VerificationStatus.ACTIVE,
            is_primary=True,
            verified_at=datetime.now(timezone.utc),
        )
        db.add(domain)
        db.flush()
        workspace.slug = "breachsim-renamed"
        assert ensure_platform_landing_domain(db, workspace).id == domain.id
        assert db.query(OrganizationDomain).filter_by(organization_id=workspace.id).count() == 1
        assert get_or_create_policy(db, workspace.id).approved_training_domains == [domain.hostname]

        customer = Organization(name="Customer", slug="customer")
        db.add(customer)
        db.flush()
        assert ensure_platform_landing_domain(db, customer).hostname == "customer.breachsim.example.org"
    engine.dispose()
