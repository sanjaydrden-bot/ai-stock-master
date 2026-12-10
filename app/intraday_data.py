"""Intraday backtest ke liye 5-minute candles (Upstox v3 historical). Sirf research ke liye.

Sabse liquid 200 stocks, pichhle ~8 mahine. Har stock ki file: data/intraday/<SYMBOL>.csv.gz
Upstox: 1-15 minute data ek request mein max 1 mahina, isliye har stock ki ~9 requests.
Beech mein ruk jaaye to dobara chalane par jo file ban chuki hai wo skip hoti hai.
"""
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import func, select

from app import config, upstox_client
from app.db import JobLog, PriceDaily, SessionLocal, Stock

V3 = "https://api.upstox.com/v3/historical-candle"
DIR = config.DATA_DIR / "intraday"


def top_liquid(n: int = 200) -> list[Stock]:
    with SessionLocal() as s:
        last = s.scalar(select(func.max(PriceDaily.date)))
        start = last - timedelta(days=45)
        rows = s.execute(select(PriceDaily.stock_id, func.avg(PriceDaily.close * PriceDaily.volume))
                         .where(PriceDaily.date >= start).group_by(PriceDaily.stock_id)).all()
        ids = [sid for sid, _ in sorted(rows, key=lambda x: -(x[1] or 0))[:n]]
        stocks = {x.id: x for x in s.scalars(select(Stock).where(Stock.id.in_(ids)))}
    return [stocks[i] for i in ids if i in stocks]


def windows(months: int = 8, end: date | None = None) -> list[tuple[date, date]]:
    end = end or date.today() - timedelta(days=1)
    out = []
    for _ in range(months + 1):
        start = end - timedelta(days=27)
        out.append((start, end))
        end = start - timedelta(days=1)
    return out


def parse(data: dict) -> pd.DataFrame:
    c = (data.get("data") or {}).get("candles") or []
    df = pd.DataFrame([x[:6] for x in c], columns=["ts", "open", "high", "low", "close", "volume"])
    return df


def download(n: int = 200, months: int = 8) -> dict:
    DIR.mkdir(exist_ok=True)
    done, failed = 0, []
    for st in top_liquid(n):
        f = DIR / f"{st.symbol}.csv.gz"
        if f.exists():
            continue
        parts = []
        try:
            for a, b in windows(months):
                url = f"{V3}/{st.instrument_key}/minutes/5/{b.isoformat()}/{a.isoformat()}"
                parts.append(parse(upstox_client._get(url)))
            df = pd.concat(parts, ignore_index=True).drop_duplicates("ts").sort_values("ts")
            df.to_csv(f, index=False, compression="gzip")
            done += 1
        except Exception as ex:
            failed.append(f"{st.symbol}: {str(ex)[:80]}")
    with SessionLocal() as s:
        s.add(JobLog(job="intraday_data", status="ok" if not failed else "partial",
                     detail=f"{done} stocks saved, {len(failed)} failed. " + "; ".join(failed[:10])))
        s.commit()
    return {"done": done, "failed": failed}


def progress() -> int:
    return len(list(DIR.glob("*.csv.gz"))) if DIR.exists() else 0


# ---------- Ek baar ka purana data (Jan 2022 - Mar 2026), sirf Market Direction ke lambe backtest ke liye ----------
HIST_DIR = config.DATA_DIR / "intraday_hist"
HIST_FROM, HIST_TO = date(2022, 1, 1), date(2026, 3, 19)  # 20 Mar 2026 se aage ka data pehle se hai


def hist_windows() -> list[tuple[date, date]]:
    out, end = [], HIST_TO
    while end >= HIST_FROM:
        start = max(HIST_FROM, end - timedelta(days=27))
        out.append((start, end))
        end = start - timedelta(days=1)
    return out


def download_hist(n: int = 200) -> dict:
    """~11,000 requests, lagbhag 2.5-3 ghante. Beech mein ruke to dobara chalane par bane hue stocks skip."""
    HIST_DIR.mkdir(exist_ok=True)
    done, failed = 0, []
    for st in top_liquid(n):
        f = HIST_DIR / f"{st.symbol}.csv.gz"
        if f.exists():
            continue
        parts = []
        try:
            for a, b in hist_windows():
                url = f"{V3}/{st.instrument_key}/minutes/5/{b.isoformat()}/{a.isoformat()}"
                parts.append(parse(upstox_client._get(url)))
            df = pd.concat(parts, ignore_index=True).drop_duplicates("ts").sort_values("ts")
            df.to_csv(f, index=False, compression="gzip")
            done += 1
        except Exception as ex:
            failed.append(f"{st.symbol}: {str(ex)[:80]}")
    with SessionLocal() as s:
        s.add(JobLog(job="intraday_hist", status="ok" if not failed else "partial",
                     detail=f"{done} stocks saved (2022-2026), {len(failed)} failed. " + "; ".join(failed[:10])))
        s.commit()
    return {"done": done, "failed": failed}


def hist_progress() -> int:
    return len(list(HIST_DIR.glob("*.csv.gz"))) if HIST_DIR.exists() else 0
