from datetime import date

from sqlalchemy import Date, Float, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base


class Digest(Base):
    __tablename__ = 'digests'
    __table_args__ = (UniqueConstraint('dataset', 'signature', 'version'), UniqueConstraint('dataset', 'snapshot_hash'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset: Mapped[str] = mapped_column(String(8), index=True)
    signature: Mapped[str] = mapped_column(String(64))
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    date_from: Mapped[date] = mapped_column(Date, index=True)
    date_to: Mapped[date] = mapped_column(Date, index=True)
    version: Mapped[int] = mapped_column()
    created: Mapped[float] = mapped_column(Float)
    snapshot: Mapped[dict] = mapped_column(JSON)
    assets: Mapped[dict] = mapped_column(JSON, default=dict)
