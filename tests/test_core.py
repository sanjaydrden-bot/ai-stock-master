import os
import tempfile
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

os.environ["ASM_NO_SCHEDULER"] = "1"
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.db")

from app import indicators, upstox_client  # noqa: E402
from app.db import PriceDaily, SessionLocal, Stock, init_db  # noqa: E402
from app.data_jobs import load_prices, save_candles  # noqa: E402


def sample(n=300):
    rng = np.random.default_rng(1)
    close = 100 + np.cumsum(rng.normal(0.2, 1.5, n))
    return pd.DataFrame({
        "date": [date(2025, 1, 1) + timedelta(days=i) for i in range(n)],
        "open": close - 0.5, "high": close + 1.5, "low": close - 1.5,
        "close": close, "volume": rng.integers(1e5, 5e5, n).astype(float),
    })


def test_rsi_bounds_and_trend():
    up = pd.Series(np.arange(1, 60, dtype=float))
    assert indicators.rsi(up).iloc[-1] == 100.0
    r = indicators.rsi(sample()["close"]).dropna()
    assert r.between(0, 100).all()


def test_sma_matches_manual():
    s = pd.Series([1.0, 2, 3, 4, 5])
    assert indicators.sma(s, 5).iloc[-1] == 3.0


def test_add_daily_indicators_columns():
    df = indicators.add_daily_indicators(sample())
    for c in ["dma20", "dma200", "rsi14", "macd", "signal", "atr14", "adx14", "vol_ratio"]:
        assert c in df.columns
    assert df["dma200"].notna().sum() == 101
    assert df["adx14"].dropna().between(0, 100).all()


def test_vwap():
    df = pd.DataFrame({"high": [11.0, 12], "low": [9.0, 10], "close": [10.0, 11], "volume": [100.0, 300]})
    v = indicators.vwap(df)
    assert abs(v.iloc[-1] - (10 * 100 + 11 * 300) / 400) < 1e-9


def test_parse_candles_sorted():
    data = {"data": {"candles": [
        ["2026-11-26T00:00:00+05:30", 10, 12, 9, 11, 1000, 0],
        ["2026-11-25T00:00:00+05:30", 9, 11, 8, 10, 900, 0]]}}
    out = upstox_client.parse_candles(data)
    assert [c["date"] for c in out] == [date(2026, 11, 25), date(2026, 11, 26)]
    assert out[1]["close"] == 11.0


def test_save_candles_no_duplicates():
    init_db()
    with SessionLocal() as s:
        st = Stock(symbol="TEST", name="Test", isin="INE000000001", instrument_key="NSE_EQ|INE000000001")
        s.add(st)
        s.commit()
        c = [{"date": date(2026, 1, 1), "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 10}]
        assert save_candles(s, st.id, c) == 1
        s.commit()
        assert save_candles(s, st.id, c) == 0
        s.commit()
        assert len(load_prices(st.id)) == 1


def _feat(**kw):
    f = dict(close=100, open=98, high=101, low=97, dma20=97, dma50=94, dma200=85, dma50_slope=1,
             ema20=97, rsi14=62, macd_hist=0.5, adx14=25, atr14=2.0, atr_pct=2.0, vol_ratio=1.8,
             vol_ratio5=1.4, turnover_cr=50, low10=96, high20=101, rs_pct=0.9, sector_pct=0.8,
             sector_day_pct=0.8, day_change_pct=2.0)
    f.update(kw)
    return f


def test_short_term_pullback_scores_high():
    from app.scoring import score_short_term
    sc, b, lv = score_short_term(_feat(close=96.0, rsi14=48))  # 20 DMA (97) ke neeche, 50 DMA (94) ke upar
    assert sc >= 70 and all(b.values())
    deeper, *_ = score_short_term(_feat(close=95.0, rsi14=46))
    assert deeper > sc  # gehra pullback = zyada score
    entry, sl, t1, t2, rr = lv
    assert sl < entry < t1 < t2 and abs(rr - 2.0) < 1e-9


def test_short_term_extended_stock_not_picked():
    from app.scoring import score_short_term
    sc, b, _ = score_short_term(_feat())  # 20 DMA se 3% upar, RSI 62: bhaaga hua
    assert sc < 70


def test_short_term_weak_stock_scores_low():
    from app.scoring import score_short_term
    sc, _, _ = score_short_term(_feat(close=80, dma20=85, dma50=90, dma200=95, dma50_slope=-1,
                                      rsi14=35, macd_hist=-1, rs_pct=0.1, sector_pct=0.1, vol_ratio5=0.6))
    assert sc < 40


def test_btst_overnight_penalty():
    from app.scoring import score_btst
    a, _, _ = score_btst(_feat(), 0.7)
    b, bb, _ = score_btst(_feat(day_change_pct=8, atr_pct=5), 0.7)
    assert bb["Overnight risk"] == 0 and b < a


def test_select_picks_rules():
    from app.scoring import Pick, select_picks
    mk = lambda sym, sc, ind, rr=2.0, to=50: Pick("short_term", sym, 1, ind, sc, 100, 106, 110, 97, rr, to)
    picks, rej = select_picks([mk("A", 90, "IT"), mk("B", 88, "IT"), mk("C", 85, "Bank"),
                               mk("D", 84, "Auto"), mk("E", 95, "FMCG", rr=1.0), mk("F", 92, "Pharma", to=2)])
    assert [p.symbol for p in picks] == ["A", "C"]
    why = dict((p.symbol, w) for p, w in rej)
    assert "Risk-reward" in why["E"] and "Liquidity" in why["F"] and "Sector" in why["B"] and "Max 2" in why["D"]


def test_full_scan_pipeline():
    from app.db import Recommendation, Stock
    from app.scanner import run_scan
    init_db()
    rng = np.random.default_rng(7)
    with SessionLocal() as s:
        for i in range(12):
            st = Stock(symbol=f"S{i}", name=f"S{i}", industry=f"Ind{i % 4}", isin=f"INE9{i:08d}",
                       instrument_key=f"NSE_EQ|INE9{i:08d}")
            s.add(st)
            s.flush()
            drift = 0.4 if i < 4 else -0.1
            close = 200 + np.cumsum(rng.normal(drift, 2, 260))
            for k in range(260):
                c = float(close[k])
                s.add(PriceDaily(stock_id=st.id, date=date(2025, 1, 1) + timedelta(days=k), open=c - 1,
                                 high=c + 2, low=c - 2, close=c + 1.5, volume=float(2e6 * (1 + (k > 250)))))
        s.commit()
    res = run_scan("short_term", use_ai=False)
    assert res["ok"] and res["scanned"] >= 12
    assert len(res["picks"]) <= 2
    with SessionLocal() as s:
        assert s.query(Recommendation).count() <= 2


def test_levels_sane():
    from app.scoring import btst_levels, short_term_levels
    e, sl, t1, t2, rr = short_term_levels(_feat(low10=99.5))
    assert abs((e - sl) - 5.0) < 1e-9  # 2.5 ATR
    e, sl, t1, t2, rr = btst_levels(_feat(low=90))
    assert sl == e - 1.0 and rr >= 1.5  # 0.5 ATR cap


def test_parse_quotes_uses_instrument_token():
    from app.live import parse_quotes
    data = {"data": {"NSE_EQ:ABC": {"instrument_token": "NSE_EQ|INE1", "last_price": 105.0, "net_change": 5.0,
                                     "volume": 1000, "average_price": 103.0,
                                     "ohlc": {"open": 101, "high": 106, "low": 100, "close": 100}}}}
    q = parse_quotes(data)["NSE_EQ|INE1"]
    assert q["prev_close"] == 100.0 and q["vwap"] == 103.0 and q["ltp"] == 105.0


def test_intraday_score_and_levels():
    from app.scoring import score_intraday
    f = _feat(close=102, open=100.5, high=102.3, low=100.2, prev_close=100, vwap=101.2, vol_ratio=2.2)
    sc, b, (e_, sl, t1, t2, rr) = score_intraday(f)
    assert sl < e_ < t1 < t2 and sc >= 70


def test_scheduler_due_jobs():
    from app import scheduler
    fri = datetime(2026, 11, 27, 8, 35)
    names = [n for _, n, _ in scheduler.due_jobs(fri, {})]
    assert names == ["Morning report"]
    assert scheduler.due_jobs(fri, {"Morning report": fri.date()}) == []
    assert scheduler.due_jobs(datetime(2026, 11, 28, 8, 35), {}) == []  # Saturday
    assert scheduler.due_jobs(datetime(2026, 11, 27, 8, 55), {}) == []  # grace ke baad


def test_performance_evaluate():
    from types import SimpleNamespace as N
    from app.performance import evaluate
    rec = N(category="btst", entry=100, stop_loss=98, target1=102, target2=104)
    c = lambda d, h, l, cl: N(date=d, high=h, low=l, close=cl)
    assert evaluate(rec, [c(1, 103, 99, 102.5)])["status"] == "target1"
    assert evaluate(rec, [c(1, 103, 97, 99)])["status"] == "sl"  # dono chhue: SL
    assert evaluate(rec, [c(1, 101, 99, 100.5), c(2, 101, 99.5, 100.8)])["status"] == "expired"
    assert evaluate(rec, [c(1, 101, 99, 100.5)]) is None


def test_live_scan_and_pages():
    from fastapi.testclient import TestClient
    from app.db import Stock
    from app.performance import update_outcomes
    from app.scanner import run_scan
    from app.server import app
    with SessionLocal() as s:
        stocks = list(s.query(Stock).filter(Stock.symbol.like("S%")))
        quotes = {}
        for st in stocks:
            last = s.query(PriceDaily).filter_by(stock_id=st.id).order_by(PriceDaily.date.desc()).first()
            quotes[st.instrument_key] = {"open": last.close, "high": last.close * 1.03, "low": last.close * 0.995,
                                         "ltp": last.close * 1.025, "volume": 3e6, "vwap": last.close * 1.01,
                                         "prev_close": last.close}
    for cat in ("intraday", "btst"):
        res = run_scan(cat, use_ai=False, quotes=quotes)
        assert res["ok"] and res["scanned"] >= 12 and res["picks"] == []  # dono default band
    update_outcomes()
    c = TestClient(app)
    for u in ["/", "/picks/short_term", "/picks/intraday", "/picks/btst", "/rejections", "/performance", "/admin"]:
        r = c.get(u)
        assert r.status_code == 200, u


def test_pick_gemini_model():
    from app.ai import pick_model
    names = ["gemini-2.5-flash", "gemini-3.8-flash", "gemini-3.8-flash-lite", "gemini-4.0-flash-preview",
             "gemini-3.8-pro", "gemini-3.8-flash-image"]
    assert pick_model(names)[0] == "gemini-3.8-flash"


RAW_FUND = {
    "key_ratios": [{"name": "P/E", "company_value": "18", "sector_value": "24"},
                   {"name": "ROE", "company_value": "21%", "sector_value": "15%"},
                   {"name": "ROCE", "company_value": "26%", "sector_value": "18%"}],
    "income": {"income_statement": [
        {"category": "revenue", "history": [{"value": 1500, "period": "Mar 2026"}, {"value": 1300, "period": "Mar 2025"},
                                            {"value": 1100, "period": "Mar 2024"}, {"value": 1000, "period": "Mar 2023"}]},
        {"category": "operating_profit", "history": [{"value": 330}, {"value": 280}, {"value": 230}, {"value": 200}]},
        {"category": "net_profit", "history": [{"value": 200}, {"value": 160}, {"value": 130}, {"value": 100}]}]},
    "balance": {"history": [{"total_asset": 3000, "total_liability": 900}]},
    "cashflow": {"cash_flow": [{"category": "operating", "history": [{"value": 220}, {"value": 170}, {"value": 120}, {"value": 90}]}]},
    "holdings": [{"category": "promoters", "history": [{"value": 55.0}, {"value": 54.5}, {"value": 54.5}, {"value": 54.0}]},
                 {"category": "fii", "history": [{"value": 15.0}, {"value": 14.0}]},
                 {"category": "mutual_funds", "history": [{"value": 8.0}, {"value": 7.0}]}],
}


def test_fundamentals_parse():
    from app.fundamentals import parse
    f = parse(RAW_FUND)
    assert f["pe"] == 18 and f["sector_pe"] == 24 and f["roce"] == 26
    assert abs(f["np_cagr"] - (2 ** (1 / 3) - 1)) < 1e-9
    assert f["promoter"] == 55.0 and f["promoter_chg"] == 1.0 and f["inst_chg"] == 2.0
    assert abs(f["leverage"] - 0.3) < 1e-9 and f["cfo_positive_all"] and f["years"] == 4


def test_fundamentals_parse_handles_missing():
    from app.fundamentals import parse
    f = parse({"key_ratios": {"error": "x"}, "income": {"error": "x"}})
    assert f["rev_cagr"] is None and f.get("pe") is None


def test_long_term_score():
    from app.fundamentals import parse
    from app.scoring import score_long_term
    fd = parse(RAW_FUND)
    sc, b, (e_, sl, t1, t2, rr), fv = score_long_term(_feat(industry="IT"), fd, 0.4)
    assert sc >= 70 and fv > e_ and sl < e_ < t1 < t2 and rr >= 1.5
    bad = parse({**RAW_FUND, "key_ratios": [{"name": "P/E", "company_value": "80", "sector_value": "20"},
                                            {"name": "ROE", "company_value": "5%"}]})
    sc2, *_ = score_long_term(_feat(industry="IT"), bad, 0.4)
    assert sc2 < sc


def test_weekly_due():
    from app.scheduler import weekly_due
    sat = datetime(2026, 11, 28, 11, 0)
    assert weekly_due(sat, None)
    assert not weekly_due(sat, datetime(2026, 11, 25, 20, 0))
    assert not weekly_due(datetime(2026, 11, 27, 12, 0), None)  # market ke time nahi
    assert weekly_due(datetime(2026, 11, 27, 19, 30), datetime(2026, 11, 20, 19, 0))


def test_long_term_scan_pipeline():
    import json
    from app.db import Fundamental, Stock
    from app.scanner import run_scan
    with SessionLocal() as s:
        for st in s.query(Stock).filter(Stock.symbol.like("S%")):
            s.add(Fundamental(stock_id=st.id, fetched_on=date.today(), raw=json.dumps(RAW_FUND)))
        s.commit()
    res = run_scan("long_term", use_ai=False)
    assert res["ok"] and len(res["picks"]) <= 2


def test_backtest_runs():
    from app.backtest import run_backtest
    res = run_backtest()
    assert "short_term" in res["categories"] and "btst" not in res["categories"]
    from fastapi.testclient import TestClient
    from app.server import app
    assert TestClient(app).get("/backtest").status_code == 200


def test_btst_paused_by_default():
    from app import config
    from app.db import Recommendation
    from app.scanner import run_scan
    assert config.BTST_ENABLED is False
    with SessionLocal() as s:
        stocks = list(s.query(Stock).filter(Stock.symbol.like("S%")))
        quotes = {}
        for st in stocks:
            last = s.query(PriceDaily).filter_by(stock_id=st.id).order_by(PriceDaily.date.desc()).first()
            quotes[st.instrument_key] = {"open": last.close, "high": last.close * 1.03, "low": last.close * 0.995,
                                         "ltp": last.close * 1.025, "volume": 3e6, "vwap": last.close * 1.01,
                                         "prev_close": last.close}
    res = run_scan("btst", use_ai=False, quotes=quotes)
    assert res["ok"] and res["picks"] == []


def test_intraday_windows_and_parse():
    from app.intraday_data import parse, windows
    w = windows(8, date(2026, 11, 26))
    assert len(w) == 9 and w[0][1] == date(2026, 11, 26) and all((b - a).days == 27 for a, b in w)
    assert all(w[i][0] - timedelta(days=1) == w[i + 1][1] for i in range(len(w) - 1))
    df = parse({"data": {"candles": [["2026-11-26T09:15:00+05:30", 1, 2, 0.5, 1.5, 100, 0]]}})
    assert list(df.columns) == ["ts", "open", "high", "low", "close", "volume"] and len(df) == 1


# ---------- Market Direction Momentum ----------
from types import SimpleNamespace  # noqa: E402

from app import mdm  # noqa: E402


def _q(ltp, vwap, prev):
    return {"open": prev, "high": ltp, "low": ltp, "ltp": ltp, "volume": 1, "vwap": vwap, "prev_close": prev}


def _stats(n):
    return {f"K{i}": {"stock_id": i, "symbol": f"S{i}", "atr": 2.0, "turnover_cr": 50} for i in range(n)}


def test_mdm_long_day_picks_top_gainers_above_vwap():
    st = _stats(10)
    q = {f"K{i}": _q(100 + i, 99, 100) for i in range(10)}  # sab VWAP ke upar, market +4.5%
    q["K9"] = _q(109, 110, 100)  # sabse zyada badha lekin VWAP ke neeche -> nahi
    sig = mdm.signals(q, st)
    assert sig["side"] == 1
    assert [p["symbol"] for p in sig["picks"]] == ["S8", "S7"]
    p = sig["picks"][0]
    assert p["sl"] == p["entry"] - 1.0 and p["target"] == p["entry"] + 2.0


def test_mdm_short_day_and_no_trade_day(monkeypatch):
    monkeypatch.setattr(mdm, "SHORT_ENABLED", True)
    st = _stats(10)
    q = {f"K{i}": _q(100 - i, 101, 100) for i in range(10)}
    sig = mdm.signals(q, st)
    assert sig["side"] == -1 and [p["symbol"] for p in sig["picks"]] == ["S9", "S8"]
    assert sig["picks"][0]["sl"] > sig["picks"][0]["entry"] > sig["picks"][0]["target"]
    flat = {f"K{i}": _q(100.1, 100, 100) for i in range(10)}  # breadth 100% lekin market sirf +0.1%
    assert mdm.signals(flat, st)["side"] == 0
    low_turn = {k: {**v, "turnover_cr": 5} for k, v in st.items()}
    assert mdm.signals(q, low_turn)["picks"] == []


def test_mdm_evaluate_long_short_and_exit():
    t0 = datetime(2026, 11, 27, 10, 20)
    bars = lambda ohlc: [{"ts": t0 + timedelta(minutes=5 * i), "open": o, "high": h, "low": l, "close": c}
                         for i, (o, h, l, c) in enumerate(ohlc)]
    long_rec = SimpleNamespace(entry=100.0, stop_loss=99.0, target1=102.0, created_at=t0)
    r = mdm.evaluate(long_rec, bars([(100, 101, 99.5, 100.5), (100.5, 102.5, 100, 102)]))
    assert r["status"] == "target1" and r["pct"] == 2.0
    short_rec = SimpleNamespace(entry=100.0, stop_loss=101.0, target1=98.0, created_at=t0)
    r = mdm.evaluate(short_rec, bars([(100, 101.5, 99.5, 101)]))
    assert r["status"] == "sl" and r["pct"] == -1.0
    r = mdm.evaluate(short_rec, bars([(97, 97.5, 96, 96.5)]))  # gap neeche: open par target
    assert r["status"] == "target1" and r["pct"] == 3.0
    flat = bars([(100, 100.2, 99.8, 100)] * 59 + [(99.5, 99.6, 99.4, 99.5)])  # 15:15 wali candle ka open
    r = mdm.evaluate(short_rec, flat)
    assert r["status"] == "expired" and r["pct"] == 0.5


def test_short_term_only_on_bullish_day(monkeypatch):
    from app import config, scanner
    from app.scanner import run_scan
    monkeypatch.setattr(config, "SHORT_TERM_BULLISH_ONLY", True)
    monkeypatch.setattr(scanner, "market_regime", lambda f: ("Sideways", 0.5))
    assert run_scan("short_term", use_ai=False)["picks"] == []
    monkeypatch.setattr(scanner, "market_regime", lambda f: ("Bullish", 0.7))
    assert len(run_scan("short_term", use_ai=False)["picks"]) <= 2
    monkeypatch.setattr(config, "SHORT_TERM_BULLISH_ONLY", False)
    monkeypatch.setattr(scanner, "market_regime", lambda f: ("Bearish", 0.2))
    assert len(run_scan("short_term", use_ai=False)["picks"]) <= 2


def test_long_term_fixed_sl_and_no_target_exit():
    from types import SimpleNamespace as N
    from app.performance import evaluate
    from app.scoring import long_term_levels
    e, sl, t1, t2, rr = long_term_levels({"close": 100.0, "dma200": 40.0}, None)
    assert abs(sl - 80.0) < 1e-9 and t1 > e  # dma200 door ho tab bhi SL -20% par
    rec = N(category="long_term", entry=100, stop_loss=80, target1=125, target2=150)
    c = lambda d, h, l, cl: N(date=d, high=h, low=l, close=cl)
    assert evaluate(rec, [c(1, 160, 99, 150)]) is None  # target chhua par exit nahi
    assert evaluate(rec, [c(1, 160, 99, 150), c(2, 150, 79, 85)])["status"] == "sl"
    rec2 = N(category="long_term", entry=100, stop_loss=80, target1=125, target2=150)
    assert evaluate(rec2, [c(i, 130, 99, 120) for i in range(252)])["status"] == "expired"


def test_panic_levels_and_measure():
    from app import panic
    assert panic.level_of(0.002, 0.05) == ""
    assert panic.level_of(-0.016, 0.10) == "Giravat" and panic.level_of(-0.005, 0.45) == "Giravat"
    assert panic.level_of(-0.031, 0.20) == "Panic" and panic.level_of(-0.01, 0.65) == "Panic"
    keys = [f"K{i}" for i in range(100)]
    quotes = {k: {"ltp": 96.0 if i < 70 else 100.0, "prev_close": 100.0} for i, k in enumerate(keys)}
    m = panic.measure(quotes, keys)
    assert m["level"] == "Panic" and abs(m["share"] - 0.7) < 1e-9 and m["mret"] < -0.028
    assert panic.measure({}, keys)["mret"] is None


def test_panic_alert_saved_and_shown(monkeypatch):
    from app import panic
    from app.db import MarketNote
    from fastapi.testclient import TestClient
    from app.server import app
    keys = [f"K{i}" for i in range(80)]
    monkeypatch.setattr(panic, "daily_stats", lambda: {k: {} for k in keys})
    monkeypatch.setattr(panic.live, "fetch_quotes", lambda ks: {k: {"ltp": 95.0, "prev_close": 100.0} for k in ks})
    assert panic.run_panic()["level"] == "Panic"
    with SessionLocal() as s:
        assert s.query(MarketNote).filter(MarketNote.kind == "panic").count() == 1
    assert "Panic alert" in TestClient(app).get("/").text
    monkeypatch.setattr(panic.live, "fetch_quotes", lambda ks: {k: {"ltp": 98.4, "prev_close": 100.0} for k in ks})
    assert panic.run_panic()["level"] == "Giravat"  # kam level din ka bura alert nahi hatata
    with SessionLocal() as s:
        assert s.query(MarketNote).filter(MarketNote.kind == "panic", MarketNote.regime == "Panic").count() == 1



def test_mdm_short_off_by_default():
    assert mdm.SHORT_ENABLED is False
    st = _stats(10)
    q = {f"K{i}": _q(100 - i, 101, 100) for i in range(10)}
    sig = mdm.signals(q, st)
    assert sig["side"] == -1 and sig["picks"] == []  # kamzor din dikhta hai par SHORT pick nahi
    up = {f"K{i}": _q(100 + i, 99, 100) for i in range(10)}
    assert len(mdm.signals(up, st)["picks"]) == 2  # LONG pehle jaisa


def test_mdm_job_off_by_default():
    from app import config, scheduler
    assert config.MDM_ENABLED is False
    assert all("Market Direction" not in name for _, name, _ in scheduler.JOBS)
    assert any("Panic" in name for _, name, _ in scheduler.JOBS)  # market chetavni chalti rehti hai


def test_nav_without_intraday_and_options():
    from fastapi.testclient import TestClient
    from app import scheduler
    from app.server import app, NAV
    names = [n for _, n in NAV]
    assert "Options" not in names and "Intraday" not in names and "Market Direction" not in names
    assert all("Options" not in n for _, n, _ in scheduler.JOBS)
    c = TestClient(app)
    assert c.get("/options").status_code == 404
    home = c.get("/").text
    assert "<h3>Intraday</h3>" not in home and "<h3>Market Direction Momentum</h3>" not in home


def test_btst_removed_from_dashboard_and_schedule():
    from fastapi.testclient import TestClient
    from app import config, scheduler
    from app.server import app, NAV
    assert config.BTST_ENABLED is False
    assert all("BTST" not in name and "Intraday" not in name for _, name, _ in scheduler.JOBS)
    assert "BTST" not in [n for _, n in NAV]
    c = TestClient(app)
    assert "<h3>BTST</h3>" not in c.get("/").text
    assert "BTST scan" not in c.get("/admin").text


def test_cleanup_old_removes_only_btst_intraday_mdm():
    from app.db import JobLog, Outcome, Recommendation, Rejection
    from app.server import cleanup_old
    with SessionLocal() as s:
        st = s.query(Stock).first()
        recs = []
        for cat in ("btst", "intraday", "mdm", "short_term", "long_term"):
            r = Recommendation(category=cat, stock_id=st.id, entry=100, target1=110, target2=None, stop_loss=95, score=80, reason="x")
            s.add(r); recs.append(r)
            s.add(Rejection(category=cat, stock_id=st.id, score=60, reason="x"))
        s.add(JobLog(job="scan_btst_final", status="ok", detail="x")); s.add(JobLog(job="scan_short_term", status="ok", detail="x"))
        s.flush()
        s.add(Outcome(rec_id=recs[0].id, status="sl", exit_price=95, return_pct=-5, closed_on=date.today()))
        s.commit()
        keep_before = s.query(Recommendation).filter(Recommendation.category.in_(("short_term", "long_term"))).count()
    res = cleanup_old()
    assert res["picks"] >= 3 and res["results"] >= 1
    with SessionLocal() as s:
        assert s.query(Recommendation).filter(Recommendation.category.in_(("btst", "intraday", "mdm"))).count() == 0
        assert s.query(Rejection).filter(Rejection.category.in_(("btst", "intraday", "mdm"))).count() == 0
        assert s.query(Recommendation).filter(Recommendation.category.in_(("short_term", "long_term"))).count() == keep_before
        assert s.query(Rejection).filter(Rejection.category == "short_term").count() >= 1
        assert s.query(JobLog).filter(JobLog.job == "scan_short_term").count() >= 1


def test_rejected_not_in_menu():
    from app.server import NAV
    assert "Rejected" not in [n for _, n in NAV]


def test_picks_page_window_label():
    from fastapi.testclient import TestClient
    from app.server import app
    c = TestClient(app)
    assert "pichhle 1 saal ki picks" in c.get("/picks/long_term").text
    assert "pichhle 60 din ki picks" in c.get("/picks/short_term").text


def test_catchup_after_sleep():
    from datetime import datetime
    from app import scheduler
    mon = datetime(2026, 11, 30, 16, 55)
    names = [n for _, n, _ in scheduler.catchup_jobs(mon, {}, done=lambda name, since: False)]
    assert names == ["Data update", "Morning report", "Performance update"]  # sahi kram, 18:30 abhi nahi
    names = [n for _, n, _ in scheduler.catchup_jobs(mon, {}, done=lambda name, since: name == "Data update")]
    assert names[0] == "Morning report"
    assert scheduler.catchup_jobs(datetime(2026, 11, 29, 16, 40), {}, done=lambda *a: False) == []  # Raviwaar
    assert scheduler.catchup_jobs(datetime(2026, 11, 30, 8, 10), {}, done=lambda *a: False) == []  # abhi normal window


def test_fast_price_update(monkeypatch):
    from datetime import date, datetime
    from app import data_jobs
    from app.db import PriceDaily
    with SessionLocal() as s:
        st = Stock(symbol="FASTX", name="Fast", industry="", isin="INFAST000001", instrument_key="NSE_EQ|INFAST000001")
        s.add(st); s.commit(); sid = st.id
        s.add(PriceDaily(stock_id=sid, date=date(2026, 11, 27), open=1, high=1, low=1, close=1, volume=1)); s.commit()
    monkeypatch.setattr(data_jobs.live, "fetch_quotes", lambda keys: {"NSE_EQ|INFAST000001": {"open": 10, "high": 12, "low": 9, "ltp": 11, "volume": 500}})
    monkeypatch.setattr(data_jobs.upstox_client, "daily_candles", lambda *a: [])
    monkeypatch.setattr(data_jobs.time, "sleep", lambda x: None)
    r = data_jobs.update_daily_prices(now=datetime(2026, 11, 30, 16, 20))
    with SessionLocal() as s:
        row = s.query(PriceDaily).filter_by(stock_id=sid, date=date(2026, 11, 30)).one()
        assert row.close == 11 and row.source == "quote"
    assert r["fast"] >= 1
    # shaam final run: historical mein aaj ka candle nahi hota, quote row bani rehti hai
    data_jobs.update_daily_prices(final=True, now=datetime(2026, 11, 30, 18, 30))
    with SessionLocal() as s:
        assert s.query(PriceDaily).filter_by(stock_id=sid, date=date(2026, 11, 30)).one().source == "quote"
    # agle din: quote row hata kar asli candle
    monkeypatch.setattr(data_jobs.upstox_client, "daily_candles", lambda key, a, b: [dict(date=date(2026, 11, 30), open=10, high=12, low=9, close=10.8, volume=600)] if key.endswith("FAST000001") else [])
    data_jobs.update_daily_prices(now=datetime(2026, 12, 1, 8, 0))
    with SessionLocal() as s:
        row = s.query(PriceDaily).filter_by(stock_id=sid, date=date(2026, 11, 30)).one()
        assert row.close == 10.8 and row.source == "upstox"
    assert data_jobs.prev_trading_day(date(2026, 11, 30)) == date(2026, 11, 27)


def test_purge_options(monkeypatch, tmp_path):
    from sqlalchemy import text
    from app import config
    from app.server import purge_options
    from app.db import JobLog
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    (tmp_path / "options_hist").mkdir(); (tmp_path / "options_hist" / "20250102.csv.gz").write_text("x")
    (tmp_path / "options_hist_all.csv.gz").write_text("x"); (tmp_path / "app").mkdir(); (tmp_path / "app" / "options.py").write_text("x")
    with SessionLocal() as s:
        s.execute(text("CREATE TABLE IF NOT EXISTS option_snapshots (id INTEGER)")); s.execute(text("INSERT INTO option_snapshots VALUES (1)"))
        s.add(JobLog(job="options_snapshot", status="ok", detail="")); s.commit()
    r = purge_options()
    assert r["files"] == 3 and r["snapshots"] == 1 and r["logs"] >= 1
    assert not (tmp_path / "options_hist").exists() and not (tmp_path / "app" / "options.py").exists()
    with SessionLocal() as s:
        assert s.execute(text("SELECT name FROM sqlite_master WHERE name='option_snapshots'")).first() is None


def test_pick_report_checks_and_verdict():
    from types import SimpleNamespace
    from app import pick_report as pr
    rec = SimpleNamespace(category="short_term", stop_loss=90, entry=100, target1=120,
                          created_at=datetime(2026, 11, 20, 8, 30))
    f = dict(close=105, dma50=100, dma200=95, rs_pct=0.8)
    c = pr.checks_for(rec, f, None)
    assert all(ok for _, ok in c) and pr.verdict_of(c) == "khara"
    assert pr.verdict_of(pr.checks_for(rec, dict(f, rs_pct=0.3), None)) == "dhyan"
    assert pr.verdict_of(pr.checks_for(rec, dict(f, close=89), None)) == "kamzor"  # SL toota
    lt = SimpleNamespace(category="long_term", stop_loss=80, entry=100, target1=130, created_at=datetime(2026, 11, 1))
    c = pr.checks_for(lt, dict(f, close=99), 65)
    assert pr.verdict_of(c) == "dhyan" and any("score" in n and not ok for n, ok in c)
    assert "T1 tak" in pr.note_for(rec, 105) and "SL se" in pr.note_for(rec, 105)


def test_pick_report_run_and_card(monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from app import pick_report as pr
    from app.db import PickReport, Recommendation
    from app.server import app
    with SessionLocal() as s:
        st = Stock(symbol="REPX", name="Rep", industry="IT", isin="INREPX000001", instrument_key="NSE_EQ|INREPX000001")
        s.add(st); s.commit()
        rec = Recommendation(category="short_term", stock_id=st.id, entry=100, target1=120, target2=130, stop_loss=90,
                             score=80, reason="test", created_at=datetime.now() - timedelta(days=3))
        s.add(rec); s.commit(); rid, sid = rec.id, st.id
    feat = pd.DataFrame([dict(stock_id=sid, symbol="REPX", industry="IT", date=date.today(), close=104.0,
                              dma50=100.0, dma200=95.0, rs_pct=0.8)])
    monkeypatch.setattr(pr, "load_all_prices", lambda: {})
    monkeypatch.setattr(pr, "build_features", lambda p, st: feat)
    assert pr.run_pick_report()["reports"] >= 1
    pr.run_pick_report()  # dobara chalane par duplicate nahi
    with SessionLocal() as s:
        rows = s.query(PickReport).filter_by(rec_id=rid).all()
        assert len(rows) == 1 and rows[0].chg_pct == 4.0 and rows[0].verdict == "khara"
        assert json.loads(rows[0].checks)[0] == ["SL se upar", True]
    home = TestClient(app).get("/").text
    assert "REPX" in home and "+4.00%" in home and "Strategy par khara" not in home  # Home par sirf ek line
    assert "Strategy par khara" in TestClient(app).get("/picks/short_term").text


def test_live_prices_on_dashboard(monkeypatch):
    from fastapi.testclient import TestClient
    from app import server
    from app.db import Recommendation
    with SessionLocal() as s:
        st = Stock(symbol="LIVEX", name="Live", industry="IT", isin="INLIVE000001", instrument_key="NSE_EQ|INLIVE000001")
        s.add(st); s.commit()
        s.add(Recommendation(category="short_term", stock_id=st.id, entry=100, target1=120, target2=130, stop_loss=90,
                             score=80, reason="t", created_at=datetime.now() - timedelta(days=2))); s.commit()
    calls = []
    def fq(keys):
        calls.append(keys); return {"NSE_EQ|INLIVE000001": {"ltp": 110.0, "prev_close": 105.0, "open": 1, "high": 1, "low": 1, "volume": 1, "vwap": 1}}
    monkeypatch.setattr(server.live, "fetch_quotes", fq)
    monkeypatch.setattr(server, "market_live", lambda now=None: True)
    server._live_cache.update(t=0, keys=(), data={})
    c = TestClient(server.app)
    home = c.get("/").text
    assert "₹110.00" in home and "+10.00%" in home and "location.reload" in home
    assert "Live ₹110.00" in c.get("/picks/short_term").text
    assert len(calls) == 1  # 60 sec cache: dusre page par dobara call nahi
    monkeypatch.setattr(server, "market_live", lambda now=None: False)
    server._live_cache.update(t=0, keys=(), data={})
    assert "location.reload" not in c.get("/").text  # market band: live nahi
