"""Market Direction Momentum (long + short milakar) - SIRF PAPER TRACKING.

Backtest (Mar-Nov 2026, 5-min data, 199 liquid stocks, cost 0.12% ke baad):
March-July +0.36% per trade, August-November +0.25% per trade (~108 trades, 54 din). 14 mein se 11 setting
variants dono hisson mein plus. 10:30 ya 11:00 ki entry fail hui, isliye faisla 10:20 tak hi.

Rule (10:15 wali 5-min candle band hone par, yaani 10:20 baje):
  * Mazboot din: >=60% stocks VWAP ke upar AUR market average >= +0.3%
      -> aaj ke 2 sabse zyada badhe stocks (VWAP ke upar) LONG
  * Kamzor din: >=60% stocks VWAP ke neeche AUR market average <= -0.3%
      -> aaj ke 2 sabse zyada gire stocks (VWAP ke neeche) SHORT
  * Baaki din: koi trade nahi
  * SL 0.5 ATR, target 1 ATR, warna 3:15 par exit
Universe: sabse liquid 200 stocks, 20 din ka average turnover >= 10 crore.
"""
from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, select

from app import indicators, live, upstox_client
from app.db import JobLog, PriceDaily, Recommendation, SessionLocal, Stock

CATEGORY = "mdm"
NAME = "Market Direction Momentum"
BREADTH, MRET, TOP, SL_ATR, TG_ATR = 0.60, 0.003, 2, 0.5, 1.0
# 4 saal (2022-26) ke backtest mein SHORT side lagbhag zero thi (+0.03%/trade, cost ke baad) aur LONG +0.26%/trade.
# Isliye default: sirf LONG. SHORT wapas chalu karne ke liye SHORT_ENABLED = True.
SHORT_ENABLED = False
MIN_TURNOVER_CR = 10
ENTRY_FROM, ENTRY_UNTIL, EXIT_AT = time(10, 20), time(10, 28), time(15, 15)
COST_PCT = 0.12
V3 = "https://api.upstox.com/v3/historical-candle"


def side_of(rec) -> int:
    """Short pick mein target entry se neeche hota hai."""
    return -1 if rec.target1 < rec.entry else 1


def daily_stats(n: int = 200) -> dict:
    """Pichhle dinon (aaj chhodkar) se har liquid stock ka ATR14 aur 20 din ka turnover."""
    import pandas as pd

    from app.intraday_data import top_liquid
    today = date.today()
    out = {}
    stocks = top_liquid(n)
    with SessionLocal() as s:
        for st in stocks:
            rows = s.execute(select(PriceDaily.date, PriceDaily.high, PriceDaily.low, PriceDaily.close,
                                    PriceDaily.volume).where(PriceDaily.stock_id == st.id, PriceDaily.date < today)
                             .order_by(PriceDaily.date.desc()).limit(60)).all()
            if len(rows) < 30:
                continue
            g = pd.DataFrame(rows[::-1], columns=["date", "high", "low", "close", "volume"])
            atr = indicators.atr(g).iloc[-1]
            turn = (g["close"] * g["volume"]).iloc[-20:].mean() / 1e7
            if pd.notna(atr):
                out[st.instrument_key] = {"stock_id": st.id, "symbol": st.symbol, "atr": float(atr),
                                          "turnover_cr": float(turn)}
    return out


def signals(quotes: dict, stats: dict) -> dict:
    """Pure logic (test ho sakta hai). quotes: live.parse_quotes ka output. stats: daily_stats ka output."""
    rows = []
    for key, st in stats.items():
        q = quotes.get(key)
        if not q or not q["prev_close"]:
            continue
        rows.append({**st, "key": key, "ltp": q["ltp"], "vwap": q["vwap"],
                     "ret": q["ltp"] / q["prev_close"] - 1})
    if not rows:
        return {"breadth": None, "mret": None, "side": 0, "picks": [], "n": 0}
    breadth = sum(r["ltp"] > r["vwap"] for r in rows) / len(rows)
    mret = sum(r["ret"] for r in rows) / len(rows)
    side = 1 if (breadth >= BREADTH and mret >= MRET) else -1 if (breadth <= 1 - BREADTH and mret <= -MRET) else 0
    picks = []
    if side and (side > 0 or SHORT_ENABLED):
        ok = [r for r in rows if r["turnover_cr"] >= MIN_TURNOVER_CR and
              (r["ltp"] > r["vwap"] if side > 0 else r["ltp"] < r["vwap"])]
        ok.sort(key=lambda r: -side * r["ret"])
        for r in ok[:TOP]:
            e = r["ltp"]
            picks.append({**r, "side": side, "entry": round(e, 2),
                          "sl": round(e - side * SL_ATR * r["atr"], 2),
                          "target": round(e + side * TG_ATR * r["atr"], 2)})
    return {"breadth": breadth, "mret": mret, "side": side, "picks": picks, "n": len(rows)}


def _log(status: str, detail: str):
    with SessionLocal() as s:
        s.add(JobLog(job="scan_mdm", status=status, detail=detail))
        s.commit()


def run_mdm(now: datetime | None = None, force: bool = False) -> dict:
    """10:20 ka job. Window (10:20-10:28) ke bahar sirf preview dikhata hai, paper pick save nahi karta
    (der se entry backtest mein fail hui thi)."""
    now = now or datetime.now()
    in_window = ENTRY_FROM <= now.time() <= ENTRY_UNTIL
    stats = daily_stats()
    quotes = live.fetch_quotes(list(stats))
    sig = signals(quotes, stats)
    if sig["breadth"] is None:
        _log("error", "Live quotes nahi mile")
        return {"ok": False, "msg": "Live quotes nahi mile"}
    mood = ("MAZBOOT din (LONG)" if sig["side"] > 0 else ("KAMZOR din (SHORT)" if SHORT_ENABLED else "KAMZOR din: SHORT band, aaj koi trade nahi") if sig["side"] < 0
            else "Saaf disha nahi: aaj koi trade nahi")
    summary = (f"{now:%H:%M} · {sig['n']} stocks · {sig['breadth']:.0%} VWAP ke upar · "
               f"market average {100 * sig['mret']:+.2f}% → {mood}")
    save = in_window or force
    if not save:
        names = ", ".join(p["symbol"] for p in sig["picks"]) or "-"
        _log("preview", summary + f" · Preview (10:20-10:28 ke bahar, save nahi): {names}")
        return {"ok": True, "saved": False, **sig, "summary": summary}
    day_start = datetime.combine(now.date(), time.min)
    with SessionLocal() as s:
        s.execute(delete(Recommendation).where(Recommendation.category == CATEGORY,
                                               Recommendation.created_at >= day_start))
        for p in sig["picks"]:
            way = "LONG (khareed)" if p["side"] > 0 else "SHORT (pehle becho, intraday MIS)"
            reason = (f"{way}. Aaj {100 * p['ret']:+.2f}% (sabse {'mazboot' if p['side'] > 0 else 'kamzor'}), "
                      f"VWAP {p['vwap']:.2f} ke {'upar' if p['side'] > 0 else 'neeche'}. Market: {summary}. "
                      f"SL 0.5 ATR, target 1 ATR, warna 3:15 par exit. SIRF PAPER TRACKING.")
            s.add(Recommendation(category=CATEGORY, stock_id=p["stock_id"], entry=p["entry"], target1=p["target"],
                                 target2=None, stop_loss=p["sl"], score=round(100 * sig["breadth"], 1),
                                 reason=reason, created_at=now))
        s.add(JobLog(job="scan_mdm", status="ok", detail=summary + f" · {len(sig['picks'])} paper picks"))
        s.commit()
    return {"ok": True, "saved": True, **sig, "summary": summary}


# ---------- Result (paper) : usi din ke 5-min candles se ----------

def intraday_candles(instrument_key: str, d: date) -> list[dict]:
    if d == date.today():
        url = f"{V3}/intraday/{instrument_key}/minutes/5"
    else:
        url = f"{V3}/{instrument_key}/minutes/5/{d.isoformat()}/{d.isoformat()}"
    data = upstox_client._get(url)
    out = []
    for c in (data.get("data") or {}).get("candles") or []:
        ts = datetime.fromisoformat(c[0]).replace(tzinfo=None)
        out.append({"ts": ts, "open": float(c[1]), "high": float(c[2]), "low": float(c[3]), "close": float(c[4])})
    out.sort(key=lambda x: x["ts"])
    return out


def evaluate(rec, candles: list[dict]) -> dict | None:
    """Backtest jaisa hi: entry ke baad ki candles, gap par open price, SL pehle, 3:15 par exit.
    return_pct cost se pehle (gross) hai."""
    side, e, sl, tg = side_of(rec), rec.entry, rec.stop_loss, rec.target1
    start = rec.created_at.replace(second=0, microsecond=0)
    exit_dt = datetime.combine(start.date(), EXIT_AT)
    bars = [c for c in candles if start <= c["ts"] < exit_dt]
    pct = lambda px: round(100 * side * (px / e - 1), 2)
    for c in bars:
        o, h, l = c["open"], c["high"], c["low"]
        if side > 0:
            if o <= sl or l <= sl:
                px = o if o <= sl else sl
                return {"status": "sl", "exit": px, "on": start.date(), "pct": pct(px)}
            if o >= tg or h >= tg:
                px = o if o >= tg else tg
                return {"status": "target1", "exit": px, "on": start.date(), "pct": pct(px)}
        else:
            if o >= sl or h >= sl:
                px = o if o >= sl else sl
                return {"status": "sl", "exit": px, "on": start.date(), "pct": pct(px)}
            if o <= tg or l <= tg:
                px = o if o <= tg else tg
                return {"status": "target1", "exit": px, "on": start.date(), "pct": pct(px)}
    last = [c for c in candles if c["ts"] >= exit_dt]
    if last:
        px = last[0]["open"]
        return {"status": "expired", "exit": px, "on": start.date(), "pct": pct(px)}
    if datetime.now() > exit_dt + timedelta(hours=1) and bars:
        px = bars[-1]["close"]
        return {"status": "expired", "exit": px, "on": start.date(), "pct": pct(px)}
    return None  # din abhi khatam nahi hua
