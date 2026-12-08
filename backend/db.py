"""Database tables and connection for the grip backend.

Postgres holds the records (what was scanned, which designs came from it, and
every approval). STL files stay on disk; rows store their paths.

Connection string comes from DATABASE_URL; the default matches docker-compose.yml.
"""
import os
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, create_engine, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

DEFAULT_URL = "postgresql+psycopg://grip:grip@localhost:5432/grip"


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_URL)


class Base(DeclarativeBase):
    pass


class Scan(Base):
    """One upload from the iOS app: a quick capture or a 3D sweep, kept as sent."""
    __tablename__ = "scans"
    __table_args__ = (CheckConstraint("kind IN ('capture', 'sweep')", name="scans_kind_valid"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))            # "capture" or "sweep"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    data: Mapped[dict] = mapped_column(JSONB)

    grips: Mapped[list["Grip"]] = relationship(back_populates="scan")


class Grip(Base):
    """A design generated from a scan: generator settings plus what the build reported."""
    __tablename__ = "grips"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    scan_id: Mapped[str] = mapped_column(ForeignKey("scans.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    settings: Mapped[dict] = mapped_column(JSONB)
    # none_as_null: a missing summary is SQL NULL, not the JSON value null
    summary: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))  # notes, problems, methods, length
    stl_path: Mapped[str | None] = mapped_column(String(512))   # None if it failed the checks

    scan: Mapped[Scan] = relationship(back_populates="grips")
    approvals: Mapped[list["Approval"]] = relationship(
        back_populates="grip", order_by="Approval.approved_at")


class Approval(Base):
    """Each time a design is approved. The newest one is what gets printed;
    older ones stay as history instead of being overwritten."""
    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(primary_key=True)
    grip_id: Mapped[str] = mapped_column(ForeignKey("grips.id"), index=True)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    settings: Mapped[dict] = mapped_column(JSONB)
    stl_path: Mapped[str] = mapped_column(String(512))

    grip: Mapped[Grip] = relationship(back_populates="approvals")


def make_engine(url: str | None = None):
    return create_engine(url or database_url())


def make_session_factory(url: str | None = None) -> sessionmaker:
    return sessionmaker(make_engine(url), expire_on_commit=False)
