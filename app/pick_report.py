"""Roz ki pick report: har khuli Short-term aur Long-term pick ka aaj ka price, entry se badlav,
target/SL se doori, aur kya stock abhi bhi hamari strategy ki sharton par khara utar raha hai.

Shartein "hold" ki hain (entry wali nahi): pullback/RSI jaisi entry shartein kharidne ke baad badalna normal hai.
Short-term: SL se upar, 50 DMA ke upar, 50 DMA > 200 DMA, relative strength top 50%.
Long-term: SL (-20%) se upar, 200 DMA ke upar, aaj ka fundamentals score 70+ (pick ke liye bhi yahi chahiye tha),
relative strength top 50%.
Faisla: saari shartein theek = "khara"; ek kamzor = "dhyan"; do ya zyada kamzor ya SL toota = "kamzor".
"""
import json
from datetime import date

from sqlalchemy import select

from app import fundamentals
from app.db import JobLog, Outcome, PickReport, Recommendation, SessionLocal, Stock
from app.performance import MAX_DAYS
from app.scanner import build_features, load_all_prices
from app.scoring import MIN_SCORE, score_long_term

CATS = ("short_term", "long_term")
VERDICT_TEXT = {"khara": "Strategy par khara", "dhyan": "Dhyan do (ek shart kamzor)",
                "kamzor": "Strategy se bahar (kamzor)", "band": "Band ho gaya"}


def checks_for(rec, f: dict, score_now: float | None) -> list[tuple[str, bool]]:
    c = [("SL se upar", f["close"] > rec.stop_loss)]
    if rec.category == "short_term":
        c += [("Price 50 DMA ke upar", f["close"] > f["dma50"]),
              ("Uptrend (50 DMA > 200 DMA)", f["dma50"] > f["dma200"]),
              ("Relative strength top 50%", f["rs_pct"] > 0.5)]
    else:
        c += [("Price 200 DMA ke upar", f["close"] > f["dma200"]),
              (f"Fundamentals score {MIN_SCORE}+", score_now is not None and score_now >= MIN_SCORE),
              ("Relative strength top 50%", f["rs_pct"] > 0.5)]
    return c


def verdict_of(checks: list[tuple[str, bool]]) -> str:
    if not checks[0][1]:
        return "kamzor"
    bad = sum(1 for _, ok in checks if not ok)
    return "khara" if bad == 0 else ("dhyan" if bad == 1 else "kamzor")


def note_for(rec, close: float) -> str:
    parts = []
    if rec.category == "short_term":
        if rec.target1 and close < rec.target1:
            parts.append(f"T1 tak {100 * (rec.target1 / close - 1):.1f}% baaki")
    else:
        if rec.target1 and close < rec.target1:
            parts.append(f"Review 1 tak {100 * (rec.target1 / close - 1):.1f}% baaki")
        elif rec.target1:
            parts.append("Review 1 paar: business check karke hold/book socho")
    if close > rec.stop_loss:
        parts.append(f"SL se {100 * (close / rec.stop_loss - 1):.1f}% upar")
    days = (date.today() - rec.created_at.date()).days
    parts.append(f"{days} din se (max ~{round(MAX_DAYS[rec.category] * 7 / 5)} din)")
    return " · ".join(parts)


def run_pick_report() -> dict:
    with SessionLocal() as s:
        closed = {r for (r,) in s.execute(select(Outcome.rec_id))}
        recs = [r for r in s.scalars(select(Recommendation).where(Recommendation.category.in_(CATS)))
                if r.id not in closed]
        stocks = {x.id: x for x in s.scalars(select(Stock))}
    if not recs:
        with SessionLocal() as s:
            s.add(JobLog(job="pick_report", status="ok", detail="Koi khuli pick nahi"))
            s.commit()
        return {"reports": 0}
    f = build_features(load_all_prices(), stocks)
    feat = {r["stock_id"]: r for r in f.to_dict("records")} if not f.empty else {}
    fdata, lev_med = {}, {}
    if any(r.category == "long_term" for r in recs):
        fdata = fundamentals.load_parsed()
        import pandas as pd
        tmp = pd.DataFrame([{"industry": stocks[sid].industry, "lev": d.get("leverage")}
                            for sid, d in fdata.items() if sid in stocks])
        lev_med = tmp.dropna().groupby("industry")["lev"].median().to_dict() if not tmp.empty else {}
    n = 0
    with SessionLocal() as s:
        for rec in recs:
            fr = feat.get(rec.stock_id)
            if not fr:
                continue
            score_now = None
            if rec.category == "long_term" and fdata.get(rec.stock_id):
                score_now = score_long_term(fr, fdata[rec.stock_id], lev_med.get(fr["industry"]))[0]
            chk = checks_for(rec, fr, score_now)
            day = fr["date"]
            row = s.scalar(select(PickReport).where(PickReport.rec_id == rec.id, PickReport.date == day))
            row = row or PickReport(rec_id=rec.id, date=day)
            row.close = round(float(fr["close"]), 2)
            row.chg_pct = round(100 * (fr["close"] / rec.entry - 1), 2)
            row.verdict = verdict_of(chk)
            row.checks = json.dumps([[a, bool(b)] for a, b in chk])
            row.score_now = score_now
            row.note = note_for(rec, fr["close"])
            s.add(row)
            n += 1
        s.add(JobLog(job="pick_report", status="ok", detail=f"{n} khuli picks ki report bani"))
        s.commit()
    return {"reports": n}
