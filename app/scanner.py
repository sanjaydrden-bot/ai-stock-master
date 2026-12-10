"""NSE 500 scanner: indicators, scoring, Risk Filter, Gemini reason aur picks save.

Daily data database se aata hai. Intraday (9:30) aur BTST (3:15/3:25) ke liye aaj ka live quote
ek 'adhoori candle' ki tarah jod diya jaata hai.
"""
from datetime import date, datetime, time

import pandas as pd
from sqlalchemy import delete, select

from app import ai, config, fundamentals, indicators, live
from app.db import JobLog, MarketNote, PriceDaily, Recommendation, Rejection, SessionLocal, Stock
from app.scoring import Pick, score_btst, score_intraday, score_long_term, score_short_term, select_picks

CATEGORY_NAMES = {"long_term": "Long-Term", "short_term": "Short-Term", "intraday": "Intraday", "btst": "BTST",
                  "mdm": "Market Direction Momentum"}
LIVE_CATEGORIES = {"intraday", "btst"}


def load_all_prices(min_rows: int = 210) -> dict[int, pd.DataFrame]:
    with SessionLocal() as s:
        rows = s.execute(select(PriceDaily.stock_id, PriceDaily.date, PriceDaily.open, PriceDaily.high,
                                PriceDaily.low, PriceDaily.close, PriceDaily.volume)
                         .order_by(PriceDaily.stock_id, PriceDaily.date)).all()
    df = pd.DataFrame(rows, columns=["stock_id", "date", "open", "high", "low", "close", "volume"])
    out = {}
    for sid, g in df.groupby("stock_id"):
        if len(g) >= min_rows:
            out[int(sid)] = g.drop(columns="stock_id").reset_index(drop=True)
    return out


def _append_live(g: pd.DataFrame, q: dict, frac: float, today: date) -> pd.DataFrame:
    """Aaj ki live candle jodo. Volume ko poore din ke hisaab se project karo."""
    row = {"date": today, "open": q["open"], "high": q["high"], "low": q["low"], "close": q["ltp"],
           "volume": q["volume"] / frac}
    if len(g) and g["date"].iloc[-1] == today:
        g = g.iloc[:-1]
    return pd.concat([g, pd.DataFrame([row])], ignore_index=True)


def build_features(prices: dict[int, pd.DataFrame], stocks: dict, quotes: dict | None = None,
                   frac: float = 1.0) -> pd.DataFrame:
    """Har stock ki aakhri din ki features ki ek table."""
    recs = []
    today = date.today()
    for sid, g in prices.items():
        st = stocks[sid]
        q = None
        if quotes is not None:
            q = quotes.get(st.instrument_key)
            if q is None:
                continue
            g = _append_live(g, q, frac, today)
        d = indicators.add_daily_indicators(g)
        last, prev = d.iloc[-1], d.iloc[-2]
        if pd.isna(last["dma200"]) or pd.isna(last["atr14"]):
            continue
        rec = {
            "stock_id": sid, "symbol": st.symbol, "industry": st.industry, "date": last["date"],
            "open": last["open"], "high": last["high"], "low": last["low"], "close": last["close"],
            "dma20": last["dma20"], "dma50": last["dma50"], "dma200": last["dma200"],
            "dma50_slope": last["dma50"] - d["dma50"].iloc[-11],
            "ema20": last["ema20"],
            "rsi14": last["rsi14"], "macd_hist": last["hist"],
            "adx14": last["adx14"] if pd.notna(last["adx14"]) else 0,
            "atr14": prev["atr14"] if q is not None else last["atr14"],
            "vol_ratio": last["volume"] / prev["vol_avg20"],
            "vol_ratio5": d["volume"].iloc[-5:].mean() / last["vol_avg20"],
            "turnover_cr": (d["close"] * d["volume"]).iloc[-21:-1].mean() / 1e7,
            "low10": d["low"].iloc[-10:].min(),
            "high20": d["high"].iloc[-21:-1].max() if q is not None else d["high"].iloc[-20:].max(),
            "ret63": last["close"] / d["close"].iloc[-64] - 1,
            "ret21": last["close"] / d["close"].iloc[-22] - 1,
            "prev_close": q["prev_close"] if q is not None else prev["close"],
            "above_dma50": bool(last["close"] > last["dma50"]),
        }
        rec["atr_pct"] = 100 * rec["atr14"] / rec["close"]
        rec["day_change_pct"] = 100 * (rec["close"] / rec["prev_close"] - 1)
        if q is not None:
            rec["vwap"] = q["vwap"]
        recs.append(rec)
    f = pd.DataFrame(recs)
    if f.empty:
        return f
    f["rs_pct"] = f["ret63"].rank(pct=True)
    sec = f.groupby("industry")["ret21"].median().rank(pct=True)
    f["sector_pct"] = f["industry"].map(sec).fillna(0.5)
    sec_day = f.groupby("industry")["day_change_pct"].median().rank(pct=True)
    f["sector_day_pct"] = f["industry"].map(sec_day).fillna(0.5)
    return f


def market_regime(f: pd.DataFrame) -> tuple[str, float]:
    """Breadth: kitne % stocks 50 DMA ke upar hain."""
    breadth = float(f["above_dma50"].mean()) if not f.empty else 0.5
    if breadth >= 0.6:
        return "Bullish", breadth
    if breadth <= 0.4:
        return "Bearish", breadth
    return "Sideways", breadth


def _template_reason(p: Pick) -> str:
    top = sorted(p.breakdown.items(), key=lambda kv: kv[1], reverse=True)[:3]
    parts = ", ".join(f"{k} {v:g}" for k, v in top)
    return f"Score {p.score}/100. Sabse mazboot: {parts}. Risk-reward 1:{p.rr:.1f}."


def run_scan(category: str, stage: str = "", use_ai: bool = True, quotes: dict | None = None) -> dict:
    """category: short_term / intraday / btst. stage: BTST ke liye 'Provisional' ya 'Final'."""
    with SessionLocal() as s:
        stocks = {x.id: x for x in s.scalars(select(Stock))}
    prices = load_all_prices()
    frac = 1.0
    if category in LIVE_CATEGORIES:
        if quotes is None:
            keys = [stocks[sid].instrument_key for sid in prices]
            quotes = live.fetch_quotes(keys)
        frac = live.day_fraction()
    f = build_features(prices, stocks, quotes if category in LIVE_CATEGORIES else None, frac)
    if f.empty:
        return {"ok": False, "msg": "Data kam hai: kam se kam 210 din ka price data (aur live quotes) chahiye."}
    regime, breadth = market_regime(f)

    fdata, lev_med = {}, {}
    if category == "long_term":
        fdata = fundamentals.load_parsed()
        if not fdata:
            return {"ok": False, "msg": "Fundamentals data nahi hai. Pehle 'Fundamentals download' chalayein."}
        tmp = pd.DataFrame([{"industry": stocks[sid].industry, "lev": d.get("leverage")}
                            for sid, d in fdata.items() if sid in stocks])
        lev_med = tmp.dropna().groupby("industry")["lev"].median().to_dict()

    cands = []
    facts = {}
    for r in f.to_dict("records"):
        notes = []
        if category == "long_term":
            fd = fdata.get(r["stock_id"])
            if not fd or (fd.get("years") or 0) < 3:
                continue
            sc, b, lv, fv = score_long_term(r, fd, lev_med.get(r["industry"]))
            pct = lambda x: "-" if x is None else f"{100 * x:.1f}%"
            facts[r["symbol"]] = (f"ROE {fd.get('roe')}%, ROCE {fd.get('roce')}% (sector {fd.get('sector_roce')}%), "
                                  f"P/E {fd.get('pe')} (sector {fd.get('sector_pe')}), "
                                  f"revenue CAGR {pct(fd.get('rev_cagr'))}, profit CAGR {pct(fd.get('np_cagr'))}, "
                                  f"promoter {fd.get('promoter')}%")
            if fv:
                notes.append(f"Andazan fair value ~{fv:.0f} (sector P/E aur growth par, sirf rough estimate).")
            notes.append(facts[r["symbol"]] + ".")
            notes.append("T1/T2 exit nahi, sirf review point (business theek ho to hold). SL fixed -20%.")
        elif category == "short_term":
            sc, b, lv = score_short_term(r)
            if sc >= 70:
                notes.append("Strategy: uptrend wale mazboot stock mein 20 DMA tak pullback.")
        elif category == "intraday":
            sc, b, lv = score_intraday(r)
        else:
            sc, b, lv = score_btst(r, breadth)
            notes.append("Delivery data abhi connect nahi, neutral 5 points diye.")
        if category == "intraday":
            notes.append("Experimental: intraday rules ka backtest abhi nahi hua.")
        entry, sl, t1, t2, rr = lv
        cands.append(Pick(category, r["symbol"], r["stock_id"], r["industry"], sc,
                          round(entry, 2), round(t1, 2), round(t2, 2), round(sl, 2), round(rr, 2),
                          round(r["turnover_cr"], 1), b, notes))
    picks, rejected = select_picks(cands)
    if category == "btst" and not config.BTST_ENABLED:
        rejected = [(p, "BTST abhi band: backtest mein edge nahi mila (sirf watchlist)") for p in picks] + rejected
        picks = []
    if category == "intraday" and not config.INTRADAY_ENABLED:
        rejected = [(p, "Intraday abhi band: backtest mein edge nahi mila (sirf watchlist)") for p in picks] + rejected
        picks = []
    if category == "short_term" and config.SHORT_TERM_BULLISH_ONLY and regime != "Bullish":
        why = f"Market {regime} ({breadth:.0%} stocks 50 DMA ke upar): Short-term sirf Bullish (60%+) din par, backtest ke hisaab se"
        rejected = [(p, why) for p in picks] + rejected
        picks = []
    # Bearish market mein Long-term ke liye cut-off upar (Short-term pullback rule par backtest mein ye filter
    # nuksaan karta tha, isliye wahan nahi)
    if regime == "Bearish" and category == "long_term":
        keep = []
        for p in picks:
            if p.score < 80:
                rejected.append((p, f"Bearish market: score {p.score} < 80"))
            else:
                keep.append(p)
        picks = keep
    rejected = [(p, why) for p, why in rejected if p.score >= 60]

    cname = CATEGORY_NAMES[category]
    day_start = datetime.combine(date.today(), time.min)
    with SessionLocal() as s:
        s.execute(delete(Recommendation).where(Recommendation.category == category,
                                               Recommendation.created_at >= day_start))
        s.execute(delete(Rejection).where(Rejection.category == category,
                                          Rejection.created_at >= day_start))
        saved = []
        for p in picks:
            reason = _template_reason(p)
            if p.notes:
                reason += " Note: " + " ".join(p.notes)
            rec = Recommendation(category=category, stock_id=p.stock_id, entry=p.entry,
                                 target1=p.target1, target2=p.target2, stop_loss=p.stop_loss,
                                 score=p.score, reason=(f"[{stage}] " if stage else "") + reason)
            s.add(rec)
            saved.append((rec, p))
        for p, why in rejected[:50]:
            s.add(Rejection(category=category, stock_id=p.stock_id, score=p.score, reason=why))
        s.add(JobLog(job=f"scan_{category}" + (f"_{stage.lower()}" if stage else ""), status="ok",
                     detail=f"{len(f)} stocks, {len(picks)} picks, {regime} ({breadth:.0%} > 50DMA), data {f['date'].max()}"))
        s.commit()
        ids = [(rec.id, p) for rec, p in saved]
    # Picks pehle save ho gaye; ab Gemini ka reason (dheema ho sakta hai) baad mein jodo
    if use_ai:
        for rec_id, p in ids:
            txt = ai.pick_reason(cname, p.symbol, p.industry, p.score, p.breakdown,
                                 p.entry, p.stop_loss, p.target1, p.target2, p.rr, regime,
                                 facts.get(p.symbol, ""))
            if txt:
                if p.notes:
                    txt += " Note: " + " ".join(p.notes)
                with SessionLocal() as s:
                    rec = s.get(Recommendation, rec_id)
                    if rec:
                        rec.reason = (f"[{stage}] " if stage else "") + txt
                        s.commit()
    return {"ok": True, "picks": picks, "regime": regime, "breadth": breadth,
            "scanned": len(f), "data_date": f["date"].max(), "features": f}


def morning_note(use_ai: bool = True) -> str:
    """8:30 ka market note: regime, breadth, mazboot/kamzor sectors."""
    with SessionLocal() as s:
        stocks = {x.id: x for x in s.scalars(select(Stock))}
    f = build_features(load_all_prices(), stocks)
    if f.empty:
        return ""
    regime, breadth = market_regime(f)
    sec = f.groupby("industry")["ret21"].median().sort_values(ascending=False)
    top = [f"{k} ({v:+.1%})" for k, v in sec.head(3).items()]
    weak = [f"{k} ({v:+.1%})" for k, v in sec.tail(3).items()]
    text = None
    if use_ai:
        text = ai.market_summary(regime, breadth, top, weak, f["date"].max())
    if not text:
        text = (f"Market {regime}: {breadth:.0%} stocks 50 DMA ke upar. "
                f"Mazboot sectors: {', '.join(top)}. Kamzor: {', '.join(weak)}.")
    with SessionLocal() as s:
        s.add(MarketNote(kind="morning", regime=regime, breadth=breadth, text=text))
        s.commit()
    return text
