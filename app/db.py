"""Database tables. Computer par SQLite, server par PostgreSQL (sirf DATABASE_URL badlega)."""
from datetime import datetime

from sqlalchemy import (Date, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint, create_engine)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app.config import DATABASE_URL

engine = create_engine(DATABASE_URL, future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Stock(Base):
    __tablename__ = "stocks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    industry: Mapped[str] = mapped_column(String(120), default="")
    isin: Mapped[str] = mapped_column(String(20), unique=True)
    instrument_key: Mapped[str] = mapped_column(String(40))  # e.g. NSE_EQ|INE002A01018


class PriceDaily(Base):
    __tablename__ = "prices_daily"
    __table_args__ = (UniqueConstraint("stock_id", "date"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"), index=True)
    date: Mapped[datetime] = mapped_column(Date, index=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(20), default="upstox")
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Recommendation(Base):
    __tablename__ = "recommendations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    category: Mapped[str] = mapped_column(String(20))  # long_term / short_term / intraday / btst
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"))
    entry: Mapped[float] = mapped_column(Float)
    target1: Mapped[float] = mapped_column(Float)
    target2: Mapped[float] = mapped_column(Float, nullable=True)
    stop_loss: Mapped[float] = mapped_column(Float)
    score: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open")  # open/target/sl/expired


class Rejection(Base):
    __tablename__ = "rejections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    category: Mapped[str] = mapped_column(String(20))
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"))
    score: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text)


class JobLog(Base):
    __tablename__ = "job_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    job: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20))
    detail: Mapped[str] = mapped_column(Text, default="")


class Outcome(Base):
    """Har recommendation ka result (Performance Tracker)."""
    __tablename__ = "outcomes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rec_id: Mapped[int] = mapped_column(ForeignKey("recommendations.id"), unique=True)
    status: Mapped[str] = mapped_column(String(20))  # target1 / target2 / sl / expired
    exit_price: Mapped[float] = mapped_column(Float)
    return_pct: Mapped[float] = mapped_column(Float)
    closed_on: Mapped[datetime] = mapped_column(Date)


class Fundamental(Base):
    """Upstox Fundamentals API ka raw JSON (hafte mein ek baar)."""
    __tablename__ = "fundamentals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id"), unique=True)
    fetched_on: Mapped[datetime] = mapped_column(Date)
    raw: Mapped[str] = mapped_column(Text)


class MarketNote(Base):
    __tablename__ = "market_notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    kind: Mapped[str] = mapped_column(String(20))  # morning / closing
    regime: Mapped[str] = mapped_column(String(20), default="")
    breadth: Mapped[float] = mapped_column(Float, default=0)
    text: Mapped[str] = mapped_column(Text, default="")


class PickReport(Base):
    """Har khuli Short/Long-term pick ki roz ki report: price, entry se badlav, aur strategy par khari hai ya nahi."""
    __tablename__ = "pick_reports"
    __table_args__ = (UniqueConstraint("rec_id", "date"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rec_id: Mapped[int] = mapped_column(ForeignKey("recommendations.id"), index=True)
    date: Mapped[datetime] = mapped_column(Date)
    close: Mapped[float] = mapped_column(Float)
    chg_pct: Mapped[float] = mapped_column(Float)       # entry se %
    verdict: Mapped[str] = mapped_column(String(12))    # khara / dhyan / kamzor / band
    checks: Mapped[str] = mapped_column(Text, default="")  # JSON: [[naam, pass], ...]
    score_now: Mapped[float] = mapped_column(Float, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")


def init_db() -> None:
    Base.metadata.create_all(engine)
