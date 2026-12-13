"""Repository for pricing profiles and immutable pricing snapshots."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.pricing import PricingProfileRecord, PricingSnapshotRecord


class PricingRepository:
    """Synchronous SQLAlchemy data access for pricing profiles and snapshots."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_active_profile(self) -> PricingProfileRecord | None:
        stmt = (
            select(PricingProfileRecord)
            .where(PricingProfileRecord.is_active.is_(True))
            .order_by(PricingProfileRecord.updated_at.desc())
        )
        return self._session.execute(stmt).scalars().first()

    def get_profile(self, profile_id: str) -> PricingProfileRecord | None:
        return self._session.get(PricingProfileRecord, profile_id)

    def get_profile_by_name(self, name: str) -> PricingProfileRecord | None:
        stmt = select(PricingProfileRecord).where(PricingProfileRecord.profile_name == name)
        return self._session.execute(stmt).scalars().first()

    def list_profiles(self) -> list[PricingProfileRecord]:
        stmt = select(PricingProfileRecord).order_by(
            PricingProfileRecord.is_active.desc(), PricingProfileRecord.profile_name.asc()
        )
        return list(self._session.execute(stmt).scalars())

    def save_profile(self, profile: PricingProfileRecord) -> PricingProfileRecord:
        self._session.add(profile)
        self._session.flush()
        return profile

    def get_latest_snapshot(self, profile_id: str) -> PricingSnapshotRecord | None:
        stmt = (
            select(PricingSnapshotRecord)
            .where(PricingSnapshotRecord.profile_id == profile_id)
            .order_by(PricingSnapshotRecord.created_at.desc())
        )
        return self._session.execute(stmt).scalars().first()

    def get_snapshot(self, snapshot_id: str) -> PricingSnapshotRecord | None:
        return self._session.get(PricingSnapshotRecord, snapshot_id)

    def create_snapshot(self, snapshot: PricingSnapshotRecord) -> PricingSnapshotRecord:
        self._session.add(snapshot)
        self._session.flush()
        return snapshot
