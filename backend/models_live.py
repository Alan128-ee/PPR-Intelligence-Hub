from sqlalchemy import Boolean, Float, JSON, String
from sqlalchemy.orm import Mapped, mapped_column
from backend.db import Base


class LiveBudget(Base):
    __tablename__ = 'live_budget'
    id: Mapped[int] = mapped_column(primary_key=True)
    charged_micro: Mapped[int] = mapped_column(default=0)
    sealed: Mapped[bool] = mapped_column(Boolean, default=False)


class LiveCall(Base):
    __tablename__ = 'live_calls'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(24))
    kind: Mapped[str] = mapped_column(String(32))
    reserved_micro: Mapped[int]
    charged_micro: Mapped[int]
    created: Mapped[float] = mapped_column(Float)
    elapsed_ms: Mapped[int] = mapped_column(default=0)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    usage: Mapped[dict] = mapped_column(JSON, default=dict)
