import uuid
from datetime import datetime

from sqlalchemy import LargeBinary, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    logo_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    subscription_tier: Mapped[str] = mapped_column(String(50), default="open_core", server_default="open_core")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    website: Mapped[str | None] = mapped_column(String(255), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", server_default="UTC")
    preferences: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    operational_defaults: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    logo_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    logo_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(server_default=func.now(), onupdate=func.now(), nullable=True)

    users: Mapped[list["User"]] = relationship(back_populates="organization")
    drones: Mapped[list["Drone"]] = relationship(back_populates="organization")
    missions: Mapped[list["Mission"]] = relationship(back_populates="organization")
    geofences: Mapped[list["Geofence"]] = relationship(back_populates="organization")
