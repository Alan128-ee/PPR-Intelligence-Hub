from pgvector.sqlalchemy import Vector
from sqlalchemy import Float, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base


class EventEmbedding(Base):
    __tablename__ = 'event_embeddings'
    event_id: Mapped[str] = mapped_column(ForeignKey('events.id', ondelete='CASCADE'), primary_key=True)
    event_version: Mapped[int] = mapped_column(Integer)
    revision: Mapped[str] = mapped_column(String(64))
    embedding: Mapped[list] = mapped_column(Vector(384).with_variant(JSON, 'sqlite'))


class SearchStat(Base):
    __tablename__ = 'search_stats'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created: Mapped[float] = mapped_column(Float, index=True)
    topics: Mapped[list] = mapped_column(JSON)
    period_days: Mapped[int] = mapped_column(Integer)
    results: Mapped[int] = mapped_column(Integer)
    elapsed_ms: Mapped[int] = mapped_column(Integer)
