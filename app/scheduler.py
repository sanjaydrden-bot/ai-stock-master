"""Roz ka automatic schedule (computer ka time IST maana gaya hai). Server ke saath background mein chalta hai.

Shanivaar-Raviwaar aur data/holidays.txt mein likhi tareekhon (YYYY-MM-DD, har line ek) par kuch nahi chalta.
Server der se chalu ho to 20 minute se purana job skip hota hai (purane data par picks na banein).
"""
import threading
import time as _time
import traceback
from datetime import date, datetime

from app import config
from app.data_jobs import is_trading_day, update_daily_prices
from sqlalchemy import select

from app.db import JobLog, SessionLocal
from app.fundamentals import coverage, update_fundamentals
from app.performance import update_outcomes
from app.mdm import run_mdm
from app.panic import run_panic
from app.pick_report import run_pick_report
from app.scanner import morning_note, run_scan

GRACE_MIN = 20

# PC sleep/band hone se chhoote jobs: jaagne par isi kram mein ek-ek karke chalte hain (sirf aaj ke).
# (kab se, naam, JobLog ka job jo "ho gaya" batata hai)
CATCHUP = [("08:00", "Data update"), ("08:30", "Morning report"),
           ("16:30", "Performance update"), ("18:30", "Evening data + performance")]
# Admin se haath se chalaye job bhi "ho gaya" gine jaate hain
NATIVE_LOG = {"Data update": "update_daily_prices", "Morning report": "scan_short_term",
              "Evening data + performance": "update_daily_prices"}


def _morning():
    morning_note()
    run_scan("short_term")
    run_pick_report()


def _evening():
    update_daily_prices(final=True)
    update_outcomes()
    run_pick_report()


JOBS = [
    ("08:00", "Data update", update_daily_prices),
    ("08:30", "Morning report", _morning),
    *([("09:30", "Intraday report", lambda: run_scan("intraday"))] if config.INTRADAY_ENABLED else []),
    *([("10:20", "Market Direction Momentum (paper)", run_mdm)] if config.MDM_ENABLED else []),
    ("11:00", "Panic check (11:00)", run_panic),
    *([("15:15", "BTST provisional", lambda: run_scan("btst", stage="Provisional")),
       ("15:25", "BTST final", lambda: run_scan("btst", stage="Final"))] if config.BTST_ENABLED else []),
    ("15:28", "Panic check (close)", run_panic),
    ("16:30", "Performance update", update_outcomes),
    ("18:30", "Evening data + performance", _evening),
]

state = {"ran": {}, "running": None, "started": False}
WEEKLY_NAME = "Long-term weekly"


def long_term_weekly():
    """Fundamentals download (lamba kaam) + Long-term scan. Hafte mein ek baar."""
    update_fundamentals()
    n, total = coverage()
    if total and n < 0.9 * total:
        raise RuntimeError(f"Fundamentals sirf {n}/{total} stocks ke hain; baad mein dobara try hoga")
    run_scan("long_term")
    with SessionLocal() as s:
        s.add(JobLog(job=WEEKLY_NAME, status="ok", detail="Fundamentals + long-term scan"))
        s.commit()


def weekly_due(now: datetime, last_run: datetime | None) -> bool:
    """Pichhla run 6 din se purana ho, aur market band ho: weekend 10 baje ke baad, ya weekday shaam 7 ke baad."""
    if last_run and (now - last_run).days < 6:
        return False
    return (now.weekday() >= 5 and now.hour >= 10) or (now.weekday() < 5 and now.hour >= 19)


def _last_weekly() -> datetime | None:
    with SessionLocal() as s:
        return s.scalar(select(JobLog.started_at).where(JobLog.job == WEEKLY_NAME, JobLog.status == "ok")
                        .order_by(JobLog.id.desc()).limit(1))


def due_jobs(now: datetime, ran: dict) -> list:
    if not is_trading_day(now.date()):
        return []
    out = []
    mins_now = now.hour * 60 + now.minute
    for hhmm, name, fn in JOBS:
        h, m = map(int, hhmm.split(":"))
        start = h * 60 + m
        if start <= mins_now < start + GRACE_MIN and ran.get(name) != now.date():
            out.append((hhmm, name, fn))
    return out


def _done_today(name: str, since: datetime) -> bool:
    with SessionLocal() as s:
        jobs = [f"auto:{name}", f"catchup:{name}"] + ([NATIVE_LOG[name]] if name in NATIVE_LOG else [])
        return s.scalar(select(JobLog.id).where(JobLog.job.in_(jobs), JobLog.status != "error",
                                                JobLog.started_at >= since).limit(1)) is not None


def catchup_jobs(now: datetime, ran: dict, done=_done_today) -> list:
    """Aaj ke jo jobs apne time par nahi chale (PC so raha tha), unki list, sahi kram mein."""
    if not is_trading_day(now.date()):
        return []
    fns = {name: fn for _, name, fn in JOBS}
    mins_now = now.hour * 60 + now.minute
    out = []
    for hhmm, name in CATCHUP:
        h, m = map(int, hhmm.split(":"))
        if name not in fns or mins_now < h * 60 + m + GRACE_MIN or ran.get(name) == now.date():
            continue
        if not done(name, now.replace(hour=h, minute=m, second=0, microsecond=0)):
            out.append((hhmm, name, fns[name]))
    return out


def _run(name, fn, tag):
    state["running"] = name
    try:
        fn()
        with SessionLocal() as s:
            s.add(JobLog(job=f"{tag}:{name}", status="ok", detail="chal gaya" + (" (chhoota hua, PC jaagne par)" if tag == "catchup" else "")))
            s.commit()
    except Exception as e:
        with SessionLocal() as s:
            s.add(JobLog(job=name, status="error", detail=f"{e}\n{traceback.format_exc()[-800:]}"))
            s.commit()
    finally:
        state["running"] = None


def _loop():
    while True:
        now = datetime.now()
        for hhmm, name, fn in due_jobs(now, state["ran"]):
            state["ran"][name] = now.date()
            _run(name, fn, "auto")
        for hhmm, name, fn in catchup_jobs(datetime.now(), state["ran"]):
            state["ran"][name] = now.date()
            _run(name, fn, "catchup")
        if state["running"] is None and weekly_due(datetime.now(), _last_weekly()):
            state["running"] = WEEKLY_NAME
            try:
                long_term_weekly()
            except Exception as e:
                with SessionLocal() as s:
                    s.add(JobLog(job=WEEKLY_NAME, status="error", detail=f"{e}\n{traceback.format_exc()[-800:]}"))
                    s.commit()
                _time.sleep(3600)  # error ho to ek ghante baad dobara
            finally:
                state["running"] = None
        _time.sleep(20)


def start():
    if not state["started"]:
        state["started"] = True
        threading.Thread(target=_loop, daemon=True).start()
