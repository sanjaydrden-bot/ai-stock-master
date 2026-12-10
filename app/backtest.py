"""Backtest: pichhle data par Short-Term aur BTST ke rules chalakar dekho ki picks kaisi rahtin.

- Har din sirf us din tak ka data use hota hai (aage ka data nahi dekha jaata).
- Picks wahi rules se: score, Risk Filter, ek sector se ek, max 2.
- Result wahi Performance Tracker ke rule se: SL pehle, phir T2/T1, warna samay khatam.
Cost (brokerage+STT+slippage) andaze se ghataya gaya hai.
Seemayein: universe aaj ki NSE 500 list hai (survivorship bias,
results thode achhe dikh sakte hain); BTST ki entry din ke close par maani gayi hai.
Long-term (purana fundamentals nahi) aur intraday (minute data nahi) ka backtest nahi hota.
"""
import json
import random
from datetime import datetime
from types import SimpleNamespace

import pandas as pd
from sqlalchemy import select

from app import config, indicators
from app.db import SessionLocal, Stock
from app.performance import MAX_DAYS, evaluate
from app.scanner import load_all_prices
from app.scoring import Pick, score_btst, score_short_term, select_picks

RESULT_FILE = config.DATA_DIR / "backtest.json"
COST = {"short_term": 0.25, "btst": 0.20}  # % round trip: brokerage + STT + slippage (andaza)


def build_panel(prices: dict, stocks: dict) -> pd.DataFrame:
    """Har stock, har din ki features (sirf peechhe ke data se)."""
    frames = []
    for sid, g in prices.items():
        d = indicators.add_daily_indicators(g)
        st = stocks[sid]
        out = pd.DataFrame({
            "stock_id": sid, "symbol": st.symbol, "industry": st.industry, "date": d["date"],
            "open": d["open"], "high": d["high"], "low": d["low"], "close": d["close"],
            "dma20": d["dma20"], "dma50": d["dma50"], "dma200": d["dma200"],
            "dma50_slope": d["dma50"] - d["dma50"].shift(10), "ema20": d["ema20"],
            "rsi14": d["rsi14"], "macd_hist": d["hist"], "adx14": d["adx14"].fillna(0), "atr14": d["atr14"],
            "vol_ratio": d["volume"] / d["vol_avg20"].shift(1),
            "vol_ratio5": d["volume"].rolling(5).mean() / d["vol_avg20"],
            "turnover_cr": (d["close"] * d["volume"]).shift(1).rolling(20).mean() / 1e7,
            "low10": d["low"].rolling(10).min(), "high20": d["high"].rolling(20).max(),
            "ret63": d["close"] / d["close"].shift(63) - 1, "ret21": d["close"] / d["close"].shift(21) - 1,
            "prev_close": d["close"].shift(1),
        })
        out["atr_pct"] = 100 * out["atr14"] / out["close"]
        out["day_change_pct"] = 100 * (out["close"] / out["prev_close"] - 1)
        out["above_dma50"] = out["close"] > out["dma50"]
        out["row"] = range(len(out))
        frames.append(out.dropna(subset=["dma200", "atr14", "ret63", "turnover_cr"]))
    p = pd.concat(frames, ignore_index=True)
    p["rs_pct"] = p.groupby("date")["ret63"].rank(pct=True)
    sec = p.groupby(["date", "industry"])["ret21"].median().groupby(level=0).rank(pct=True)
    p["sector_pct"] = pd.Series(list(zip(p["date"], p["industry"]))).map(sec).fillna(0.5).values
    secd = p.groupby(["date", "industry"])["day_change_pct"].median().groupby(level=0).rank(pct=True)
    p["sector_day_pct"] = pd.Series(list(zip(p["date"], p["industry"]))).map(secd).fillna(0.5).values
    return p


def run_backtest(prices: dict | None = None, stocks: dict | None = None, categories=("short_term",)) -> dict:  # BTST band (4 saal ke test mein edge nahi), isliye sirf Short-term
    if stocks is None:
        with SessionLocal() as s:
            stocks = {x.id: x for x in s.scalars(select(Stock))}
    prices = prices if prices is not None else load_all_prices()
    panel = build_panel(prices, stocks)
    candles = {sid: g.reset_index(drop=True) for sid, g in prices.items()}
    breadth = panel.groupby("date")["above_dma50"].mean()

    trades = {c: [] for c in categories}
    base = {c: [] for c in categories}  # tulna ke liye: har din 5 random stocks, wahi exit rule
    rnd = random.Random(42)
    for dt, day in panel.groupby("date"):
        b = float(breadth.get(dt, 0.5))
        regime = "Bullish" if b >= 0.6 else ("Bearish" if b <= 0.4 else "Sideways")
        for cat in categories:
            cands = []
            for r in day.to_dict("records"):
                sc, bd, lv = score_short_term(r) if cat == "short_term" else score_btst(r, b)
                e, sl, t1, t2, rr = lv
                p = Pick(cat, r["symbol"], r["stock_id"], r["industry"], sc, e, t1, t2, sl, rr, r["turnover_cr"], bd)
                p.row = r["row"]
                cands.append(p)
            for p in rnd.sample(cands, min(5, len(cands))):
                r_ = _outcome(candles, p, cat)
                if r_:
                    base[cat].append({"status": r_["status"], "ret": 100 * (r_["exit"] / p.entry - 1) - COST[cat]})
            picks, _ = select_picks(cands)
            for p in picks:
                res = _outcome(candles, p, cat)
                if res:
                    trades[cat].append({"date": str(dt), "symbol": p.symbol, "score": p.score,
                                        "status": res["status"], "ret": 100 * (res["exit"] / p.entry - 1) - COST[cat],
                                        "regime": regime})
    return summarize(trades, base, panel["date"].min(), panel["date"].max())


def _outcome(candles: dict, p, cat: str):
    g = candles[p.stock_id]
    fut = g.iloc[p.row + 1: p.row + 1 + MAX_DAYS[cat]]
    rec = SimpleNamespace(category=cat, entry=p.entry, stop_loss=p.stop_loss, target1=p.target1, target2=p.target2)
    return evaluate(rec, [SimpleNamespace(**c) for c in fut.to_dict("records")])


def _stats(rows: list) -> dict:
    if not rows:
        return {"n": 0}
    df = pd.DataFrame(rows)
    wins = df["status"].str.startswith("target")
    return {"n": int(len(df)), "win_rate": round(100 * wins.mean(), 1),
            "avg_ret": round(df["ret"].mean(), 2), "avg_win": round(df.loc[wins, "ret"].mean(), 2) if wins.any() else None,
            "avg_loss": round(df.loc[~wins, "ret"].mean(), 2) if (~wins).any() else None,
            "sl_rate": round(100 * (df["status"] == "sl").mean(), 1)}


def summarize(trades: dict, base: dict, start, end) -> dict:
    out = {"run_at": datetime.now().strftime("%d %b %Y %H:%M"), "from": str(start), "to": str(end), "categories": {}}
    for cat, rows in trades.items():
        df = pd.DataFrame(rows)
        c = {"overall": _stats(rows), "baseline": _stats(base.get(cat, [])), "by_score": {}, "by_regime": {}}
        if len(df):
            for lo, hi in [(70, 80), (80, 90), (90, 101)]:
                c["by_score"][f"{lo}-{min(hi, 100)}"] = _stats(df[(df.score >= lo) & (df.score < hi)].to_dict("records"))
            for rg in ("Bullish", "Sideways", "Bearish"):
                c["by_regime"][rg] = _stats(df[df.regime == rg].to_dict("records"))
            c["last_trades"] = df.tail(15).round(2).to_dict("records")
        out["categories"][cat] = c
    RESULT_FILE.write_text(json.dumps(out, default=str))
    return out


def load_result() -> dict | None:
    return json.loads(RESULT_FILE.read_text()) if RESULT_FILE.exists() else None
