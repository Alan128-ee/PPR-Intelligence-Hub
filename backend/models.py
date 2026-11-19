from datetime import date

from sqlalchemy import CheckConstraint, Date, ForeignKey, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base


class Source(Base):
    __tablename__ = 'sources'
    __table_args__ = (UniqueConstraint('dataset', 'section_url'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset: Mapped[str] = mapped_column(String(8), index=True)
    name: Mapped[str] = mapped_column(String(150))
    section_url: Mapped[str] = mapped_column(String(2048))
    topic: Mapped[str] = mapped_column(String(20), index=True)
    kind: Mapped[str] = mapped_column(String(20), default='html')
    trust: Mapped[int] = mapped_column(default=0)
    enabled: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(20), default='pending')
    last_checked: Mapped[str | None] = mapped_column(String(40))
    last_success: Mapped[str | None] = mapped_column(String(40))
    access_policy: Mapped[str] = mapped_column(String(180), default='Нужна проверка условий доступа')
    frequency: Mapped[str] = mapped_column(String(20), default='daily')


class Event(Base):
    __tablename__ = 'events'
    __table_args__ = (UniqueConstraint('dataset', 'event_key'), CheckConstraint('score BETWEEN 0 AND 100'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset: Mapped[str] = mapped_column(String(8), index=True)
    event_key: Mapped[str] = mapped_column(String(64))
    topic: Mapped[str] = mapped_column(String(20), index=True)
    publication_date: Mapped[date] = mapped_column(Date(), index=True)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text())
    score: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), default='published', index=True)
    version: Mapped[int] = mapped_column(default=1)
    content_hash: Mapped[str] = mapped_column(String(64))
    data: Mapped[dict] = mapped_column(JSON())


class EventVersion(Base):
    __tablename__ = 'event_versions'
    event_id: Mapped[str] = mapped_column(ForeignKey('events.id', ondelete='CASCADE'), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    snapshot: Mapped[dict] = mapped_column(JSON())


class Setting(Base):
    __tablename__ = 'settings'
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON())
