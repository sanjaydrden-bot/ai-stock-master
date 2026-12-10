"""Panic-day alert (sirf dashboard par chetavni, koi trade/order nahi).

Purane data (Jan 2022 - Nov 2026, ~200 liquid stocks, 1208 din) se tay hue 2 level:
  * GIRAVAT : market average <= -1.5%  YA  40%+ stocks -2% se zyada neeche   (~19 din/saal)
  * PANIC   : market average <= -3%    YA  60%+ stocks -2% se zyada neeche   (~3-6 din/saal)
Aise dino ke baad 1-5 din mein aksar bounce aaya (PANIC ke baad 5 din mein 80-90% baar +ve), lekin ye ek bull market
ka data hai, guarantee nahi. 11:00 tak -1.5% wale dino mein baaki din bhi aur ~0.2% gira: usi din girte market mein
jaldbazi mein naya pick lena theek nahi raha.
"""
from datetime import datetime, time

from sqlalchemy import delete, select

from app import live
from app.db import JobLog, MarketNote, SessionLocal
from app.mdm import daily_stats

KIND = "panic"
GIRAVAT_RET, GIRAVAT_SHARE = -0.015, 0.40
PANIC_RET, PANIC_SHARE = -0.03, 0.60
DOWN_PCT = -0.02
RANK = {"": 0, "Giravat": 1, "Panic": 2}


def level_of(mret: float, share_down: float) -> str:
    """mret: market ka average return (jaise -0.021), share_down: -2% se zyada neeche stocks ka hissa (0-1)."""
    if mret <= PANIC_RET or share_down >= PANIC_SHARE:
        return "Panic"
    if mret <= GIRAVAT_RET or share_down >= GIRAVAT_SHARE:
        return "Giravat"
    return ""


def measure(quotes: dict, keys) -> dict:
    rets = [q["ltp"] / q["prev_close"] - 1 for k in keys if (q := quotes.get(k)) and q.get("prev_close")]
    rets = [r for r in rets if abs(r) < 0.25]
    if len(rets) < 50:
        return {"n": len(rets), "mret": None, "share": None, "level": ""}
    mret = sum(rets) / len(rets)
    share = sum(r <= DOWN_PCT for r in rets) / len(rets)
    return {"n": len(rets), "mret": mret, "share": share, "level": level_of(mret, share)}


def message(m: dict, now: datetime) -> str:
    head = "PANIC" if m["level"] == "Panic" else "GIRAVAT"
    return (f"{head}: {now:%H:%M} tak market average {100 * m['mret']:+.2f}%, {m['share']:.0%} stocks -2% se zyada neeche. "
            "Naye pick jaldbazi mein mat lo. Purane data mein aise din ke 1-5 din baad aksar bounce aaya, "
            "par ye guarantee nahi (data sirf ek bull market ka hai). Sirf chetavni, koi trade nahi.")


def run_panic(now: datetime | None = None) -> dict:
    now = now or datetime.now()
    stats = daily_stats()
    quotes = live.fetch_quotes(list(stats))
    m = measure(quotes, stats)
    with SessionLocal() as s:
        if m["mret"] is None:
            s.add(JobLog(job="scan_panic", status="error", detail="Live quotes nahi mile"))
            s.commit()
            return {"ok": False, **m}
        detail = f"{now:%H:%M} market {100 * m['mret']:+.2f}%, {m['share']:.0%} stocks -2% neeche, {m['n']} stocks -> {m['level'] or 'normal'}"
        s.add(JobLog(job="scan_panic", status="ok", detail=detail))
        if m["level"]:
            day_start = datetime.combine(now.date(), time.min)
            old = s.scalars(select(MarketNote).where(MarketNote.kind == KIND, MarketNote.created_at >= day_start)).all()
            if all(RANK[m["level"]] >= RANK.get(o.regime, 0) for o in old):  # din ka sabse bura level rakho
                s.execute(delete(MarketNote).where(MarketNote.kind == KIND, MarketNote.created_at >= day_start))
                s.add(MarketNote(kind=KIND, regime=m["level"], breadth=m["share"], text=message(m, now), created_at=now))
        s.commit()
    return {"ok": True, **m}
