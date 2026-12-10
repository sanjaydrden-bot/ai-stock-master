"""Data download jobs: NSE 500 ke daily candles database mein."""
import time
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import func, select

from app import config, live, upstox_client
from app.db import JobLog, PriceDaily, SessionLocal, Stock

FAST_AFTER = 15 * 60 + 35  # market band hone ke baad hi aaj ka candle quote se banta hai


def is_trading_day(d: date) -> bool:
    if d.weekday() >= 5:
        return False
    f = config.DATA_DIR / "holidays.txt"
    if f.exists():
        return d.isoformat() not in {x.strip() for x in f.read_text().splitlines()}
    return True


def prev_trading_day(d: date) -> date:
    d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def save_candles(s, stock_id: int, candles: list[dict]) -> int:
    have = {d for (d,) in s.execute(
        select(PriceDaily.date).where(PriceDaily.stock_id == stock_id))}
    n = 0
    for c in candles:
        if c["date"] in have:
            continue
        s.add(PriceDaily(stock_id=stock_id, **c))
        n += 1
    return n


def update_daily_prices(years: int = 2, pause: float = 0.3, final: bool = False, now: datetime | None = None) -> dict:
    """Har stock ka missing daily data. Tez tarika: market band hone ke baad aaj ka candle 2 quote calls mein
    (sirf un stocks ka jinka kal tak ka data hai). Baaki (gap wale) stocks ka purana tarika, har stock ek call.
    Quote se bane rows (source='quote') agle din asli candle se badal diye jaate hain. (Upstox ka historical API
    aaj ka candle usi din nahi deta, isliye shaam ko bhi aaj ka data quote se hi aata hai.) final ab sirf naam ke liye."""
    now = now or datetime.now()
    today = now.date()
    done, failed, rows, fast_rows, fixed = 0, [], 0, 0, 0
    with SessionLocal() as s:
        stocks = list(s.scalars(select(Stock)))
        # quote se bane purane rows hatao, taaki asli candle aa jaaye
        q = s.query(PriceDaily).filter(PriceDaily.source == "quote")
        q = q.filter(PriceDaily.date < today)
        fixed = q.delete(synchronize_session=False)
        s.commit()
        last = dict(s.execute(select(PriceDaily.stock_id, func.max(PriceDaily.date)).group_by(PriceDaily.stock_id)).all())
        quotes = {}
        if is_trading_day(today) and now.hour * 60 + now.minute >= FAST_AFTER:
            prev = prev_trading_day(today)
            keys = [st.instrument_key for st in stocks if last.get(st.id) == prev]
            if keys:
                try:
                    quotes = live.fetch_quotes(keys)
                except Exception as e:  # tez tarika fail: purana tarika sab ke liye
                    failed.append(f"quotes: {str(e)[:100]}")
        for st in stocks:
            l = last.get(st.id)
            qt = quotes.get(st.instrument_key)
            if qt and qt["volume"] > 0 and l == prev_trading_day(today):
                s.add(PriceDaily(stock_id=st.id, date=today, open=qt["open"], high=qt["high"], low=qt["low"],
                                 close=qt["ltp"], volume=qt["volume"], source="quote"))
                fast_rows += 1
                done += 1
                continue
            start = (l + timedelta(days=1)) if l else today - timedelta(days=365 * years)
            if start > today:
                continue
            try:
                candles = upstox_client.daily_candles(st.instrument_key, start, today)
                rows += save_candles(s, st.id, candles)
                s.commit()
                done += 1
            except Exception as e:  # ek stock fail ho to baaki chalte rahein
                s.rollback()
                failed.append(f"{st.symbol}: {e}")
            time.sleep(pause)
        s.commit()
        s.add(JobLog(job="update_daily_prices", status="ok" if not failed else "partial",
                     detail=f"{done} stocks, {rows + fast_rows} rows ({fast_rows} tez quote se), {fixed} quote rows badle, "
                            f"{len(failed)} failed. " + "; ".join(failed[:20])))
        s.commit()
    return {"stocks": done, "rows": rows + fast_rows, "fast": fast_rows, "fixed": fixed, "failed": failed}


def load_prices(stock_id: int) -> pd.DataFrame:
    with SessionLocal() as s:
        rows = s.execute(select(PriceDaily.date, PriceDaily.open, PriceDaily.high, PriceDaily.low,
                                PriceDaily.close, PriceDaily.volume)
                         .where(PriceDaily.stock_id == stock_id)
                         .order_by(PriceDaily.date)).all()
    return pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
