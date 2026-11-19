from sqlalchemy import JSON, Date, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base


class Job(Base):
    __tablename__ = 'jobs'
    __table_args__ = (UniqueConstraint('dataset', 'kind', 'idempotency_key'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset: Mapped[str] = mapped_column(String(8), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), index=True)
    stage: Mapped[str] = mapped_column(String(24))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    paid: Mapped[bool] = mapped_column(default=False)
    cancellation_requested: Mapped[bool] = mapped_column(default=False)
    created: Mapped[float] = mapped_column(Float)
    updated: Mapped[float] = mapped_column(Float)
    lease_until: Mapped[float | None] = mapped_column(Float)
    lease_token: Mapped[str | None] = mapped_column(String(36))
    progress: Mapped[int | None] = mapped_column(Integer)
    counts: Mapped[dict] = mapped_column(JSON, default=dict)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    checkpoint: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    errors: Mapped[list] = mapped_column(JSON, default=list)


class Coverage(Base):
    __tablename__ = 'coverage'
    source_id: Mapped[str] = mapped_column(ForeignKey('sources.id'), primary_key=True)
    date_from = mapped_column(Date, primary_key=True)
    date_to = mapped_column(Date, primary_key=True)
    dataset: Mapped[str] = mapped_column(String(8), index=True)
    topic: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    checked: Mapped[int] = mapped_column(Integer)
    cursor: Mapped[int] = mapped_column(Integer)
    updated: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(200))


class Article(Base):
    __tablename__ = 'articles'
    __table_args__ = (UniqueConstraint('dataset', 'canonical_url'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey('sources.id'), index=True)
    dataset: Mapped[str] = mapped_column(String(8))
    canonical_url: Mapped[str] = mapped_column(String(2048))
    title: Mapped[str] = mapped_column(String(200))
    published_at = mapped_column(Date, nullable=False)
    fetched_at: Mapped[float] = mapped_column(Float)
    content_hash: Mapped[str] = mapped_column(String(64))
    excerpt: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20))
