"""SQLAlchemy declarative ORM base for SignalSense AI."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all future SQLAlchemy ORM models."""
