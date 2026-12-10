"""Scoring rules (blueprint ke weights ke hisaab se). Har function 0-100 score aur breakdown deta hai.

Sab numbers Python nikalta hai; AI sirf baad mein reason likhega.
"""
from dataclasses import dataclass, field


def _lin(x, lo, hi, pts):
    """x lo par 0 points, hi par poore points, beech mein seedhi line."""
    if x is None:
        return 0.0
    if hi == lo:
        return pts if x >= hi else 0.0
    f = (x - lo) / (hi - lo)
    return round(max(0.0, min(1.0, f)) * pts, 2)


@dataclass
class Pick:
    category: str
    symbol: str
    stock_id: int
    industry: str
    score: float
    entry: float
    target1: float
    target2: float
    stop_loss: float
    rr: float
    turnover_cr: float
    breakdown: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)


def short_term_levels(f: dict) -> tuple:
    """Backtest se tay: SL 2.5 ATR neeche, T1 5 ATR upar (T2 7 ATR). Risk-reward 1:2."""
    entry = f["close"]
    atr = f["atr14"]
    sl = entry - 2.5 * atr
    t1 = entry + 5 * atr
    t2 = entry + 7 * atr
    rr = (t1 - entry) / (entry - sl) if entry > sl else 0.0
    return entry, sl, t1, t2, rr


ST_RULES = [  # (naam, shart) -- "Pullback in leader" strategy (backtest: Sep25-Nov26, train aur test dono mein edge)
    ("Price 200 DMA ke upar", lambda f: f["close"] > f["dma200"]),
    ("50 DMA > 200 DMA (uptrend)", lambda f: f["dma50"] > f["dma200"]),
    ("Price 50 DMA ke upar", lambda f: f["close"] > f["dma50"]),
    ("Relative strength top 30%", lambda f: f["rs_pct"] > 0.7),
    ("20 DMA tak pullback", lambda f: f["close"] <= 1.01 * f["dma20"]),
    ("RSI 40-55 (thanda hua)", lambda f: 40 <= f["rsi14"] <= 55),
]


def score_short_term(f: dict) -> tuple[float, dict, tuple]:
    """Short-term (2 hafte - 3 mahine): mazboot stock (leader) jo uptrend mein 20 DMA tak wapas aaya ho.
    Saari shartein poori: score 70-100 (jitna gehra pullback, utna zyada; 50 DMA ke upar rehte hue).
    Koi shart adhoori: score 60 se kam (sirf near-miss record ke liye)."""
    b = {name: (1 if fn(f) else 0) for name, fn in ST_RULES}
    met = sum(b.values())
    if met == len(ST_RULES):
        ext20 = f["close"] / f["dma20"] - 1  # 20 DMA se doori (+1% se neeche)
        score = 70 + min(29.9, (0.01 - ext20) * 300)  # 10% gehra pullback tak ranking alag rahe
    else:
        score = 60 * met / len(ST_RULES) - 0.1
    return round(score, 1), b, short_term_levels(f)


def btst_levels(f: dict):
    entry = f["close"]
    atr = f["atr14"]
    # SL: aaj ka low, lekin 0.5 ATR se zyada door nahi; kam se kam 0.3 ATR neeche
    sl = min(max(f["low"], entry - 0.5 * atr), entry - 0.3 * atr)
    t1 = entry + 0.8 * atr
    t2 = entry + 1.5 * atr
    rr = (t1 - entry) / (entry - sl) if entry > sl else 0.0
    return entry, sl, t1, t2, rr


def score_btst(f: dict, market_breadth: float) -> tuple[float, dict, tuple]:
    """BTST (1-2 din). Weights: closing 20, volume 15, setup 20, sector 15, delivery 10, market 10, overnight 10."""
    b = {}
    rng = f["high"] - f["low"]
    close_pos = (f["close"] - f["low"]) / rng if rng > 0 else 0.5
    b["Closing strength"] = _lin(close_pos, 0.5, 0.9, 20)
    b["Volume strength"] = _lin(f["vol_ratio"], 1.0, 2.0, 15)
    setup = 0
    setup += 5 if f["close"] > f["ema20"] else 0
    setup += 5 if f["close"] > f["dma50"] else 0
    setup += 5 if f["close"] >= 0.98 * f["high20"] else 0
    setup += 5 if f["macd_hist"] > 0 else 0
    b["Technical setup"] = setup
    b["Sector strength"] = round(15 * f["sector_day_pct"], 2)
    # Delivery data abhi connect nahi hai: neutral 5 points (note ke saath)
    b["Delivery trend"] = f.get("delivery_score", 5.0)
    b["Market trend"] = round(10 * market_breadth, 2)
    on = 10
    if f["day_change_pct"] > 6:
        on -= 5  # bahut bhaag chuka, agle din profit booking ka risk
    if f["atr_pct"] > 4:
        on -= 5  # bahut volatile
    b["Overnight risk"] = max(on, 0)
    return round(sum(b.values()), 1), b, btst_levels(f)


# ---------------- Risk Filter ----------------
MIN_SCORE = 70
MIN_RR = 1.5
MIN_TURNOVER_CR = 10.0  # 20 din ka average rozana turnover, crore mein


MIN_RR_BY_CAT = {"intraday": 1.2}  # intraday ke chhote target ke liye thoda kam


def risk_check(p: Pick) -> list[str]:
    """Rejection reasons ki list. Khaali list = pass."""
    reasons = []
    if p.score < MIN_SCORE:
        reasons.append(f"Score {p.score} < {MIN_SCORE}")
    min_rr = MIN_RR_BY_CAT.get(p.category, MIN_RR)
    if p.rr < min_rr - 1e-9:
        reasons.append(f"Risk-reward {p.rr:.2f} < {min_rr}")
    if p.turnover_cr < MIN_TURNOVER_CR:
        reasons.append(f"Liquidity kam: turnover {p.turnover_cr:.1f} cr < {MIN_TURNOVER_CR} cr")
    return reasons


def select_picks(cands: list[Pick], max_picks: int = 2) -> tuple[list[Pick], list[tuple[Pick, str]]]:
    """Score ke hisaab se sort, Risk Filter, aur ek sector se sirf 1 pick."""
    picks, rejected, sectors = [], [], set()
    for p in sorted(cands, key=lambda x: x.score, reverse=True):
        reasons = risk_check(p)
        if not reasons and p.industry in sectors:
            reasons.append(f"Sector limit: {p.industry} se pehle hi pick hai")
        if not reasons and len(picks) >= max_picks:
            reasons.append("Max 2 picks pure ho gaye")
        if reasons:
            rejected.append((p, "; ".join(reasons)))
        else:
            picks.append(p)
            sectors.add(p.industry)
    return picks, rejected


# ---------------- Intraday (sirf long/buy side) ----------------
def intraday_levels(f: dict):
    entry = f["close"]  # live LTP
    atr = f["atr14"]
    sl = min(max(f["low"], f.get("vwap", entry), entry - 0.6 * atr), entry - 0.3 * atr)
    t1 = entry + 0.6 * atr
    t2 = entry + 1.0 * atr
    rr = (t1 - entry) / (entry - sl) if entry > sl else 0.0
    return entry, sl, t1, t2, rr


def score_intraday(f: dict) -> tuple[float, dict, tuple]:
    """Intraday. Weights: liquidity 20, momentum 20, VWAP/price action 20, volume 15, volatility 10, RR 15."""
    b = {}
    b["Liquidity"] = _lin(f["turnover_cr"], 10, 50, 20)
    chg = 100 * (f["close"] / f["prev_close"] - 1)
    mom = _lin(chg, 0.3, 2.5, 14) + (6 if f["close"] > f["open"] else 0)
    if chg > 6:
        mom = 5  # bahut bhaag chuka, chase karna risky
    b["Momentum"] = round(mom, 2)
    rng = f["high"] - f["low"]
    pos = (f["close"] - f["low"]) / rng if rng > 0 else 0.5
    b["VWAP / price action"] = (10 if f["close"] > f.get("vwap", f["close"]) else 0) + _lin(pos, 0.5, 0.9, 10)
    b["Volume"] = _lin(f["vol_ratio"], 1.0, 2.5, 15)
    ap = f["atr_pct"]
    b["Volatility"] = 10 if 1.5 <= ap <= 4 else (5 if 1.0 <= ap <= 5 else 0)
    lv = intraday_levels(f)
    b["Risk-reward"] = _lin(lv[4], 1.2, 2.0, 15)
    return round(sum(b.values()), 1), b, lv


# ---------------- Long-Term (1-5 saal) ----------------
FINANCIAL_INDUSTRIES = {"Financial Services"}


def long_term_fair_value(price: float, fd: dict):
    """Rough fair value: sector P/E par company ka price, growth ke hisaab se thoda upar-neeche.
    Ye sirf ek andaza hai, exact value nahi."""
    pe, spe = fd.get("pe"), fd.get("sector_pe")
    if not pe or not spe or pe <= 0 or spe <= 0:
        return None
    g = fd.get("np_cagr")
    adj = 1.0 if g is None else min(1.3, max(0.8, (1 + g) / 1.12))
    fv = price * (spe * adj) / pe
    return max(price * 0.5, min(price * 1.6, fv))


def long_term_levels(f: dict, fv):
    entry = f["close"]
    # Backtest (2022-26): fixed SL -20% se sabse bura nuksaan bandha rehta hai; purana min(15%, 200DMA-5%) SL -50% tak chala jaata tha.
    # T1/T2 sirf "review point" hain (exit nahi): fixed target bade winners kaat deta tha.
    sl = entry * 0.80
    t1 = fv if fv and fv > entry * 1.15 else entry * 1.25
    t2 = max(t1 * 1.15, entry * 1.5)
    rr = (t1 - entry) / (entry - sl) if entry > sl else 0.0
    return entry, sl, t1, t2, rr


def score_long_term(f: dict, fd: dict, lev_median: float | None) -> tuple[float, dict, tuple, object]:
    """Weights: business quality 25, growth 20, financial health 20, management 15, valuation 10, momentum 10."""
    b = {}
    fin = f.get("industry") in FINANCIAL_INDUSTRIES
    roce, sroce = fd.get("roce"), fd.get("sector_roce")
    q = _lin((roce / sroce) if roce is not None and sroce else None, 0.8, 1.3, 10)
    q += _lin(fd.get("roe"), 10, 22, 10)
    om, oma = fd.get("op_margin"), fd.get("op_margin_avg")
    q += 5 if om is not None and oma is not None and om >= oma * 0.98 else 0
    b["Business quality"] = round(q, 2)

    rc, nc = fd.get("rev_cagr"), fd.get("np_cagr")
    b["Growth potential"] = round(_lin(None if rc is None else 100 * rc, 5, 20, 10)
                                  + _lin(None if nc is None else 100 * nc, 5, 25, 10), 2)

    h = 0.0
    if fin:
        h += 6  # bank/NBFC mein cash flow ka matlab alag hota hai: neutral
    else:
        h += _lin(fd.get("cfo_to_np"), 0.6, 1.1, 8)
        h += 4 if fd.get("cfo_positive_all") else 0
    lev = fd.get("leverage")
    if lev is not None and lev_median is not None:
        h += 8 if lev <= lev_median else (4 if lev <= lev_median + 0.10 else 0)
    b["Financial health"] = round(h, 2)

    m = _lin(fd.get("promoter"), 30, 60, 6)
    pc = fd.get("promoter_chg")
    m += 5 if pc is not None and pc >= 0 else (3 if pc is not None and pc > -1 else 0)
    ic = fd.get("inst_chg")
    m += 4 if ic is not None and ic >= 0 else 0
    b["Management quality"] = round(m, 2)

    pe, spe = fd.get("pe"), fd.get("sector_pe")
    v = 0.0
    if pe and spe and pe > 0:
        v += _lin(spe / pe, 0.7, 1.3, 6)
        if nc and nc > 0:
            v += _lin(-(pe / (100 * nc)), -2.5, -1.0, 4)  # PEG: 2.5 par 0, 1.0 par poore
    b["Valuation"] = round(v, 2)
    b["Momentum"] = round((5 if f["close"] > f["dma200"] else 0) + 5 * f["rs_pct"], 2)

    fv = long_term_fair_value(f["close"], fd)
    return round(sum(b.values()), 1), b, long_term_levels(f, fv), fv
