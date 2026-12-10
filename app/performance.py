"""Performance Tracker: har pick ka result daily candles se tay karta hai.

Ek hi din mein SL aur target dono chhu jaayein to SL maana jaata hai (conservative).
"""
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app import mdm
from app.db import Outcome, PriceDaily, Recommendation, SessionLocal, Stock

MAX_DAYS = {"long_term": 252, "short_term": 63, "btst": 2, "intraday": 1, "mdm": 1}


def evaluate(rec, candles: list) -> dict | None:
    """candles: rec ke baad ke din (intraday ke liye usi din ki candle), purane se naye."""
    limit = MAX_DAYS.get(rec.category, 63)
    days = candles[:limit]
    for c in days:
        if c.low <= rec.stop_loss:
            return {"status": "sl", "exit": rec.stop_loss, "on": c.date}
        if rec.category == "long_term":
            continue  # Long-term mein T1/T2 sirf review point hain: SL ya 252 din tak hold (backtest: target bade winners kaat deta tha)
        if rec.target2 and c.high >= rec.target2:
            return {"status": "target2", "exit": rec.target2, "on": c.date}
        if c.high >= rec.target1:
            return {"status": "target1", "exit": rec.target1, "on": c.date}
    if len(days) >= limit:
        last = days[-1]
        return {"status": "expired", "exit": last.close, "on": last.date}
    return None  # abhi khula hai


def update_outcomes() -> int:
    closed = 0
    with SessionLocal() as s:
        done = {r for (r,) in s.execute(select(Outcome.rec_id))}
        recs = [r for r in s.scalars(select(Recommendation)) if r.id not in done]
        for rec in recs:
            start = rec.created_at.date()
            if rec.category == mdm.CATEGORY:
                # Market Direction Momentum: usi din ke 5-min candles se (long aur short dono)
                if start >= date.today() and datetime.now().time() < mdm.EXIT_AT:
                    continue
                st = s.get(Stock, rec.stock_id)
                try:
                    res = mdm.evaluate(rec, mdm.intraday_candles(st.instrument_key, start))
                except Exception:
                    res = None
                if res:
                    s.add(Outcome(rec_id=rec.id, status=res["status"], exit_price=res["exit"],
                                  return_pct=res["pct"], closed_on=res["on"]))
                    rec.status = res["status"]
                    closed += 1
                continue
            q = select(PriceDaily).where(PriceDaily.stock_id == rec.stock_id)
            q = q.where(PriceDaily.date >= start) if rec.category == "intraday" else q.where(PriceDaily.date > start)
            candles = list(s.scalars(q.order_by(PriceDaily.date)))
            res = evaluate(rec, candles)
            if res:
                s.add(Outcome(rec_id=rec.id, status=res["status"], exit_price=res["exit"],
                              return_pct=round(100 * (res["exit"] / rec.entry - 1), 2), closed_on=res["on"]))
                rec.status = res["status"]
                closed += 1
        s.commit()
    return closed


def summary() -> dict:
    """Category-wise: kitni picks, kitni band, win rate, average return."""
    out = defaultdict(lambda: {"total": 0, "closed": 0, "wins": 0, "ret_sum": 0.0})
    with SessionLocal() as s:
        rows = s.execute(select(Recommendation.category, Outcome.status, Outcome.return_pct)
                         .join(Outcome, Outcome.rec_id == Recommendation.id, isouter=True)).all()
    for cat, status, ret in rows:
        d = out[cat]
        d["total"] += 1
        if status:
            d["closed"] += 1
            d["ret_sum"] += ret
            d["wins"] += 1 if status.startswith("target") else 0
    for d in out.values():
        d["win_rate"] = round(100 * d["wins"] / d["closed"], 1) if d["closed"] else None
        d["avg_return"] = round(d["ret_sum"] / d["closed"], 2) if d["closed"] else None
    return dict(out)
