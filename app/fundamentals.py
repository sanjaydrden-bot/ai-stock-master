"""Fundamentals: Upstox Fundamentals API se download (hafte mein ek baar) aur parse."""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from sqlalchemy import select

from app import upstox_client
from app.db import Fundamental, JobLog, SessionLocal, Stock

ENDPOINTS = {
    "key_ratios": ("key-ratios", None),
    "income": ("income-statement", {"type": "consolidated", "time_period": "yearly"}),
    "balance": ("balance-sheet", {"type": "consolidated"}),
    "cashflow": ("cash-flow", {"type": "consolidated"}),
    "holdings": ("share-holdings", None),
}
_lock = threading.Lock()


def _fetch(isin: str, path: str, params):
    try:
        return upstox_client._get(f"/fundamentals/{isin}/{path}", params).get("data")
    except Exception as ex:
        return {"error": str(ex)[:200]}


def fetch_one(isin: str) -> dict:
    """Ek stock ki 5 calls ek saath (parallel) taaki jaldi ho."""
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = {name: ex.submit(_fetch, isin, path, params) for name, (path, params) in ENDPOINTS.items()}
        return {name: f.result() for name, f in futs.items()}


def update_fundamentals(max_age_days: int = 6, pause: float = 0.0) -> dict:
    """Jin stocks ka data 6 din se purana hai, unka dobara download.
    Ek samay par ek hi download chalta hai (dusra intezaar karta hai).
    Rate limit ki wajah se 500 stocks mein lagbhag 40-45 minute lagte hain."""
    with _lock:
        return _update(max_age_days, pause)


def coverage() -> tuple[int, int]:
    with SessionLocal() as s:
        n = s.query(Fundamental).count()
        total = s.query(Stock).count()
    return n, total


def _update(max_age_days: int, pause: float) -> dict:
    today = date.today()
    done, failed = 0, 0
    with SessionLocal() as s:
        have = {f.stock_id: f for f in s.scalars(select(Fundamental))}
        for st in list(s.scalars(select(Stock))):
            f = have.get(st.id)
            if f and (today - f.fetched_on).days < max_age_days:
                continue
            raw = fetch_one(st.isin)
            if all(isinstance(v, dict) and "error" in v for v in raw.values()):
                failed += 1
                continue
            if f:
                f.raw, f.fetched_on = json.dumps(raw), today
            else:
                s.add(Fundamental(stock_id=st.id, fetched_on=today, raw=json.dumps(raw)))
            s.commit()
            done += 1
            time.sleep(pause)
        s.add(JobLog(job="update_fundamentals", status="ok", detail=f"{done} stocks updated, {failed} failed"))
        s.commit()
    return {"done": done, "failed": failed}


# ---------------- Parsing ----------------
def _num(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    m = re.search(r"-?\d+(\.\d+)?", str(x).replace(",", ""))
    return float(m.group()) if m else None


def _series(items: list, category: str) -> list[float]:
    """category ki history: purane se naye (values)."""
    for it in items or []:
        if it.get("category") == category:
            hist = it.get("history") or []
            return [_num(h.get("value")) for h in reversed(hist)]
    return []


def _cagr(vals: list[float]):
    vals = [v for v in vals if v is not None]
    if len(vals) < 2 or vals[0] <= 0 or vals[-1] <= 0:
        return None
    n = len(vals) - 1
    return (vals[-1] / vals[0]) ** (1 / n) - 1


def parse(raw: dict) -> dict:
    """Raw JSON se scoring ke liye features. Jo na mile wo None."""
    f = {}
    kr = raw.get("key_ratios") if isinstance(raw.get("key_ratios"), list) else []
    for r in kr:
        key = {"P/E": "pe", "P/B": "pb", "ROA": "roa", "ROE": "roe", "ROCE": "roce",
               "EV/EBITDA": "ev_ebitda", "Quick Ratio": "quick"}.get(r.get("name"))
        if key:
            f[key] = _num(r.get("company_value"))
            f["sector_" + key] = _num(r.get("sector_value"))

    inc = (raw.get("income") or {}).get("income_statement") if isinstance(raw.get("income"), dict) else None
    rev, op, np_ = _series(inc, "revenue"), _series(inc, "operating_profit"), _series(inc, "net_profit")
    f["rev_cagr"], f["np_cagr"] = _cagr(rev), _cagr(np_)
    f["np_last_growth"] = (np_[-1] / np_[-2] - 1) if len(np_) >= 2 and np_[-2] and np_[-2] > 0 else None
    margins = [o / r for o, r in zip(op, rev) if o is not None and r]
    f["op_margin"] = margins[-1] if margins else None
    f["op_margin_avg"] = sum(margins) / len(margins) if margins else None
    f["net_profit"] = np_[-1] if np_ else None
    f["years"] = len(rev)

    bal = (raw.get("balance") or {}).get("history") if isinstance(raw.get("balance"), dict) else None
    if bal:
        b = bal[0]
        a, l = _num(b.get("total_asset")), _num(b.get("total_liability"))
        f["leverage"] = l / a if a else None

    cf = (raw.get("cashflow") or {}).get("cash_flow") if isinstance(raw.get("cashflow"), dict) else None
    cfo = _series(cf, "operating")
    f["cfo_positive_all"] = bool(cfo) and all(v is not None and v > 0 for v in cfo)
    f["cfo_to_np"] = (cfo[-1] / np_[-1]) if cfo and np_ and np_[-1] and np_[-1] > 0 else None

    hold = raw.get("holdings") if isinstance(raw.get("holdings"), list) else []
    prom = _series(hold, "promoters")
    parts = [x for x in (_series(hold, c) for c in ("fii", "mutual_funds", "other_dii")) if x]
    inst = [sum(v for v in vals if v is not None) for vals in zip(*parts)] if parts else []
    f["promoter"] = prom[-1] if prom else None
    f["promoter_chg"] = (prom[-1] - prom[0]) if len(prom) >= 2 else None
    f["inst_chg"] = (inst[-1] - inst[0]) if len(inst) >= 2 else None
    return f


def load_parsed() -> dict[int, dict]:
    with SessionLocal() as s:
        rows = list(s.scalars(select(Fundamental)))
    out = {}
    for r in rows:
        try:
            out[r.stock_id] = parse(json.loads(r.raw))
        except Exception:
            continue
    return out
