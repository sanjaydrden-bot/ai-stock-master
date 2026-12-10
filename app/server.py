"""AI Stock Master dashboard (mobile friendly). Chalane ke liye: run_server.bat, phir http://127.0.0.1:8000"""
import hashlib
import json
import os
import html
import threading
from datetime import date, datetime, time, timedelta

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select

from app import ai, config, scheduler, upstox_client
from app.data_jobs import update_daily_prices
from app.db import (JobLog, MarketNote, Outcome, PickReport, PriceDaily, Recommendation, Rejection, SessionLocal, Stock,
                    init_db)
from app import backtest, intraday_data, live, mdm, pick_report
from app.fundamentals import coverage, update_fundamentals
from app.performance import summary, update_outcomes
from app.scanner import CATEGORY_NAMES, morning_note, run_scan
from app.universe import load_universe

app = FastAPI(title="AI Stock Master")
init_db()
if not os.getenv("ASM_NO_SCHEDULER"):
    scheduler.start()
_bg = {"name": None}
COOKIE = "asm_auth"


def _auth_on() -> bool:
    return bool(config.DASHBOARD_PASSWORD) and config.DASHBOARD_PASSWORD != "change-me"


def _token() -> str:
    return hashlib.sha256(("asm:" + config.DASHBOARD_PASSWORD).encode()).hexdigest()


@app.middleware("http")
async def auth(request: Request, call_next):
    if _auth_on() and request.url.path not in ("/login",) and request.cookies.get(COOKIE) != _token():
        return RedirectResponse("/login")
    return await call_next(request)


def e(x) -> str:
    return html.escape(str(x))


NAV = [("/", "Home"), ("/picks/short_term", "Short-Term"), ("/picks/long_term", "Long-Term")]
HIDDEN_HOME = {"intraday", "mdm", "btst"}  # intraday aur BTST band (Nov 2026): menu, Home, Rejected, Performance, Backtest se hata diye; purane pages seedhe URL se khul sakte hain


def page(body: str, active: str = "/") -> HTMLResponse:
    nav = "".join(f"<a class='{'on' if u == active else ''}' href='{u}'>{n}</a>" for u, n in NAV)
    return HTMLResponse(f"""<!doctype html><html><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width,initial-scale=1'><title>AI Stock Master</title>
<style>
:root{{--b:#1f5fd1;--g:#0a7a3e;--r:#b3261e;--m:#666}}
body{{font-family:system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f5f6f8;color:#1b1b1b}}
header{{background:#11284d;color:#fff;padding:12px 16px}} header b{{font-size:18px}}
nav{{display:flex;gap:6px;overflow-x:auto;padding:8px 12px;background:#fff;border-bottom:1px solid #e3e3e3}}
nav a{{white-space:nowrap;padding:6px 10px;border-radius:16px;color:#333;text-decoration:none;font-size:14px}}
nav a.on{{background:var(--b);color:#fff}}
main{{max-width:900px;margin:0 auto;padding:12px}}
.card{{background:#fff;border:1px solid #e3e3e3;border-radius:12px;padding:14px;margin:10px 0}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}}
.pick h3{{margin:0 0 4px;font-size:17px}} .muted{{color:var(--m);font-size:13px}}
.lv{{display:grid;grid-template-columns:repeat(4,1fr);gap:4px;margin:8px 0;font-size:13px}}
.lv div{{background:#f2f4f7;border-radius:6px;padding:6px;text-align:center}} .lv b{{display:block;font-size:14px}}
.tag{{display:inline-block;font-size:12px;padding:2px 8px;border-radius:10px;background:#e8eefb;color:var(--b)}}
.ok{{color:var(--g)}} .bad{{color:var(--r)}}
table{{width:100%;border-collapse:collapse;font-size:13px}} td,th{{padding:6px;border-bottom:1px solid #eee;text-align:left}}
a.btn,button{{display:inline-block;padding:9px 14px;background:var(--b);color:#fff;border-radius:8px;border:0;
text-decoration:none;margin:4px 4px 0 0;font-size:14px}}
.disc{{font-size:12px;color:var(--m);margin:16px 0}}
.cols{{display:grid;grid-template-columns:1fr 1fr;gap:10px}} @media(max-width:700px){{.cols{{grid-template-columns:1fr}}}}
a.row{{display:flex;justify-content:space-between;gap:8px;padding:9px 2px;border-bottom:1px solid #eee;color:inherit;text-decoration:none;font-size:14px}}
a.row:last-child{{border-bottom:0}}
</style></head><body><header><b>AI Stock Master</b> <span class='muted' style='color:#c9d6ee'>sirf research</span></header>
<nav>{nav}</nav><main>{body}
<p class='disc'>Ye system ka research output hai, financial advice nahi. Har pick paper tracking ke liye hai.</p></main></body></html>""")


def _day_start(d: date | None = None) -> datetime:
    return datetime.combine(d or date.today(), time.min)


_live_cache = {"t": 0.0, "keys": (), "data": {}}


def market_live(now: datetime | None = None) -> bool:
    from app.data_jobs import is_trading_day
    now = now or datetime.now()
    m = now.hour * 60 + now.minute
    return is_trading_day(now.date()) and 9 * 60 + 15 <= m <= 15 * 60 + 30


def live_prices(keys: list[str]) -> dict:
    """Chuni hui stocks ka live bhaav (Upstox, ek call). 60 second cache; galti par khaali (page phir bhi khulta hai)."""
    import time as _t
    keys = tuple(sorted(set(k for k in keys if k)))
    if not keys or not market_live():
        return {}
    c = _live_cache
    if set(keys) <= set(c["keys"]) and _t.time() - c["t"] < 60:
        return {k: v for k, v in c["data"].items() if k in keys}
    try:
        data = live.fetch_quotes(list(keys))
    except Exception:
        data = {}
    c.update(t=_t.time(), keys=keys, data=data)
    return data


def live_line(r: Recommendation, q: dict | None) -> str:
    if not q:
        return ""
    ch = 100 * (q["ltp"] / r.entry - 1)
    day = 100 * (q["ltp"] / q["prev_close"] - 1) if q.get("prev_close") else 0.0
    return (f"<div style='margin-top:8px;font-size:15px'><span style='color:#c62828'>●</span> <b>Live ₹{q['ltp']:,.2f}</b> "
            f"<b class='{'ok' if ch >= 0 else 'bad'}'>{ch:+.2f}%</b> <span class='muted'>entry se · aaj {day:+.2f}% · "
            f"{datetime.now():%H:%M}</span></div>")


AUTO_REFRESH = "<script>setTimeout(function(){location.reload()},60000)</script>"


VERDICT_STYLE = {"khara": ("#0a7a3e", "#e3f5ea", "✅"), "dhyan": ("#8a6100", "#fff4d6", "⚠️"),
                 "kamzor": ("#b3261e", "#fbe7e6", "❌")}


def reports_for(rec_ids: list[int], n: int = 7) -> dict[int, list]:
    """rec_id -> roz ki reports (naya pehle)."""
    out = {}
    if not rec_ids:
        return out
    with SessionLocal() as s:
        for rp in s.scalars(select(PickReport).where(PickReport.rec_id.in_(rec_ids))
                            .order_by(PickReport.rec_id, PickReport.date.desc())):
            lst = out.setdefault(rp.rec_id, [])
            if len(lst) < n:
                lst.append(rp)
    return out


def report_html(reps: list | None) -> str:
    if not reps:
        return "<div class='muted' style='margin-top:8px'>Roz ki report: agle trading din se (shaam 6:30 ke data ke baad) yahan dikhegi.</div>"
    import json as _json
    last = reps[0]
    col, bg, ic = VERDICT_STYLE.get(last.verdict, ("#333", "#f2f4f7", ""))
    chk = "".join(f"<li>{'✅' if ok else '❌'} {e(nm)}</li>" for nm, ok in _json.loads(last.checks or "[]"))
    sc = f" · Aaj ka score {last.score_now:.0f}" if last.score_now is not None else ""
    hist = "".join(f"<tr><td>{x.date:%d %b}</td><td>{x.close:,.2f}</td><td class='{'ok' if x.chg_pct >= 0 else 'bad'}'>{x.chg_pct:+.2f}%</td>"
                   f"<td>{VERDICT_STYLE.get(x.verdict, ('', '', x.verdict))[2]}</td></tr>" for x in reps)
    return (f"<div style='margin-top:10px;border-top:1px dashed #ddd;padding-top:8px'>"
            f"<div style='font-size:13px;color:#666'>Roz ki report · {last.date:%d %b}</div>"
            f"<div style='font-size:16px;margin:2px 0'><b>₹{last.close:,.2f}</b> "
            f"<b class='{'ok' if last.chg_pct >= 0 else 'bad'}'>{last.chg_pct:+.2f}%</b> <span class='muted'>entry se</span></div>"
            f"<div style='background:{bg};color:{col};border-radius:8px;padding:6px 8px;font-size:14px'><b>{ic} {e(pick_report.VERDICT_TEXT.get(last.verdict, last.verdict))}</b>{sc}</div>"
            f"<div class='muted' style='margin:4px 0'>{e(last.note)}</div>"
            f"<ul style='margin:4px 0 6px 18px;padding:0;font-size:13px'>{chk}</ul>"
            f"<details><summary class='muted'>Pichhle din</summary><table>{hist}</table></details></div>")


def pick_card(r: Recommendation, st: Stock, out: Outcome | None = None, reps: list | None = None,
              q: dict | None = None) -> str:
    res = ""
    if out:
        cls = "ok" if out.status.startswith("target") else ("bad" if out.status == "sl" else "")
        res = f"<div class='{cls}'><b>Result: {e(out.status)} ({out.return_pct:+.2f}%)</b> on {out.closed_on}</div>"
    way = ""
    if r.category == mdm.CATEGORY:
        sd = mdm.side_of(r)
        way = f" <span class='tag' style='background:{'#e3f5ea;color:#0a7a3e' if sd > 0 else '#fbe7e6;color:#b3261e'}'>{'LONG' if sd > 0 else 'SHORT'}</span> <span class='tag'>Paper</span>"
    return f"""<div class='card pick' id='r{r.id}'><span class='tag'>{e(CATEGORY_NAMES.get(r.category, r.category))}</span>{way}
<h3>{e(st.symbol)} <span class='muted'>{e(st.industry)}</span></h3>
<div class='muted'>Score {r.score}/100 · {r.created_at:%d %b %H:%M}</div>
<div class='lv'><div>Entry<b>{r.entry}</b></div><div>{'Review 1' if r.category == 'long_term' else 'T1'}<b>{r.target1}</b></div><div>{'Review 2' if r.category == 'long_term' else 'T2'}<b>{r.target2 if r.target2 else '-'}</b></div>
<div>SL<b class='bad'>{r.stop_loss}</b></div></div><div style='font-size:14px'>{e(r.reason)}</div>{res}{"" if out else live_line(r, q)}{"" if out or r.category not in pick_report.CATS else report_html(reps)}</div>"""


@app.get("/login")
def login_form():
    return HTMLResponse("""<!doctype html><meta name='viewport' content='width=device-width,initial-scale=1'>
<form method='post' style='max-width:320px;margin:80px auto;font-family:system-ui'>
<h2>AI Stock Master</h2><input type='password' name='password' placeholder='Password'
style='width:100%;padding:10px;font-size:16px'><button style='margin-top:10px;padding:10px 16px'>Login</button></form>""")


@app.post("/login")
def login(password: str = Form("")):
    if password == config.DASHBOARD_PASSWORD:
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(COOKIE, _token(), max_age=60 * 60 * 24 * 30, httponly=True, samesite="lax")
        return resp
    return RedirectResponse("/login", status_code=303)


@app.get("/")
def home():
    """Home: sirf do column (Short-term | Long-term), har pick ek line mein. Poori detail aur roz ki report andar wale page par."""
    with SessionLocal() as s:
        note = s.scalar(select(MarketNote).where(MarketNote.kind != "panic").order_by(MarketNote.id.desc()).limit(1))
        panic_note = s.scalar(select(MarketNote).where(MarketNote.kind == "panic", MarketNote.created_at >= _day_start())
                              .order_by(MarketNote.id.desc()).limit(1))
        done_ids = {x for (x,) in s.execute(select(Outcome.rec_id))}
        rows = [(r, stk) for r, stk in s.execute(
            select(Recommendation, Stock).join(Stock, Stock.id == Recommendation.stock_id)
            .where(Recommendation.category.in_(pick_report.CATS),
                   Recommendation.created_at >= _day_start(date.today() - timedelta(days=370)))
            .order_by(Recommendation.created_at.desc(), Recommendation.score.desc())).all() if r.id not in done_ids]
        last_day = s.scalar(select(func.max(PriceDaily.date)))
    reps = reports_for([r.id for r, _ in rows], n=1)
    lq = live_prices([stk.instrument_key for _, stk in rows])
    tok = upstox_client.token_status()
    top = "" if tok["ok"] else f"<div class='card bad'><b>Upstox:</b> {e(tok['msg'])}</div>"
    if panic_note:
        col = "#c62828" if panic_note.regime == "Panic" else "#e0a800"
        top += (f"<div class='card' style='border:2px solid {col}'><b style='color:{col}'>{e(panic_note.regime)} alert</b> "
                f"<span class='muted'>({panic_note.created_at:%H:%M})</span><p>{e(panic_note.text)}</p></div>")
    if note:
        top += (f"<div class='muted' style='margin:6px 2px'>Market: <b>{e(note.regime)}</b> "
                f"({note.breadth:.0%} stocks 50 DMA ke upar) · Aakhri data: {last_day or '-'}</div>")
    cols = ""
    for cat in ("short_term", "long_term"):
        lines = ""
        for r, stk in rows:
            if r.category != cat:
                continue
            rp = (reps.get(r.id) or [None])[0]
            new_tag = " <span class='tag'>Nayi</span>" if r.created_at >= _day_start() else ""
            q = lq.get(stk.instrument_key)
            if q:
                ch = 100 * (q["ltp"] / r.entry - 1)
                ic = VERDICT_STYLE.get(rp.verdict, ("", "", ""))[2] if rp else ""
                right = (f"<span style='color:#c62828'>●</span> ₹{q['ltp']:,.2f} "
                         f"<b class='{'ok' if ch >= 0 else 'bad'}'>{ch:+.2f}%</b> {ic}")
            elif rp:
                ic = VERDICT_STYLE.get(rp.verdict, ("", "", ""))[2]
                right = f"₹{rp.close:,.2f} <b class='{'ok' if rp.chg_pct >= 0 else 'bad'}'>{rp.chg_pct:+.2f}%</b> {ic}"
            else:
                right = f"<span class='muted'>Entry ₹{r.entry:,.2f}</span>"
            lines += (f"<a class='row' href='/picks/{cat}#r{r.id}'><span><b>{e(stk.symbol)}</b>{new_tag}</span>"
                      f"<span>{right}</span></a>")
        if not lines:
            lines = "<div class='muted' style='padding:8px 0'>" + (
                "Abhi koi pick nahi. Short-term sirf Bullish market (60%+ stocks 50 DMA ke upar) mein pick deta hai."
                if cat == "short_term" else "Abhi koi pick nahi.") + "</div>"
        cols += (f"<div class='card'><h3 style='margin:0 0 6px'>{CATEGORY_NAMES[cat]} "
                 f"<a href='/picks/{cat}' style='font-size:13px;float:right'>Poori detail →</a></h3>{lines}</div>")
    return page(f"""{top}<div class='cols'>{cols}</div>
<div class='muted' style='margin-top:6px'>✅ strategy par khara · ⚠️ dhyan do · ❌ strategy se bahar. Stock par click karke poori report dekho.
{"<br><span style='color:#c62828'>●</span> Live bhaav (market time mein har minute taaza). Entry se %. Strategy ka faisla roz ke closing se." if lq else ""}</div>{AUTO_REFRESH if lq else ""}
<div class='muted' style='margin-top:10px'><a href='/performance'>Performance</a> · <a href='/backtest'>Backtest</a> · <a href='/admin'>Admin</a></div>""")


@app.get("/picks/{category}")
def picks(category: str):
    if category not in CATEGORY_NAMES:
        return page("<p class='bad'>Galat category</p>")
    days = 365 if category == "long_term" else 60  # Long-term pick 1 saal tak hold hoti hai, isliye window lambi
    with SessionLocal() as s:
        rows = s.execute(select(Recommendation, Stock, Outcome).join(Stock, Stock.id == Recommendation.stock_id)
                         .join(Outcome, Outcome.rec_id == Recommendation.id, isouter=True)
                         .where(Recommendation.category == category,
                                Recommendation.created_at >= _day_start(date.today() - timedelta(days=days)))
                         .order_by(Recommendation.created_at.desc()).limit(60)).all()
    reps = reports_for([r.id for r, _, _ in rows])
    lq = live_prices([st.instrument_key for r, st, o in rows if not o])
    cards = "".join(pick_card(r, st, o, reps.get(r.id), lq.get(st.instrument_key)) for r, st, o in rows) or "<div class='card muted'>Abhi koi pick nahi</div>"
    if lq:
        cards += AUTO_REFRESH
    return page(f"<h2>{CATEGORY_NAMES[category]} <span class='muted' style='font-size:14px'>(pichhle {'1 saal' if days == 365 else f'{days} din'} ki picks)</span></h2><div class='grid'>{cards}</div>", f"/picks/{category}")


@app.get("/rejections")
def rejections():
    with SessionLocal() as s:
        rows = s.execute(select(Rejection, Stock).join(Stock, Stock.id == Rejection.stock_id)
                         .where(Rejection.created_at >= _day_start(date.today() - timedelta(days=7)),
                                Rejection.category.not_in(HIDDEN_HOME))
                         .order_by(Rejection.created_at.desc(), Rejection.score.desc()).limit(100)).all()
    trs = "".join(f"<tr><td>{r.created_at:%d %b}</td><td>{e(CATEGORY_NAMES.get(r.category, r.category))}</td>"
                  f"<td><b>{e(st.symbol)}</b></td><td>{r.score}</td><td>{e(r.reason)}</td></tr>" for r, st in rows)
    return page(f"<h2>Reject hue stocks (7 din)</h2><div class='card'><table><tr><th>Din</th><th>Type</th><th>Stock</th>"
                f"<th>Score</th><th>Kyun</th></tr>{trs}</table></div>", "/rejections")


@app.get("/performance")
def performance():
    sm = summary()

    def pct(v, sign=False):
        return "-" if v is None else (f"{v:+.2f}%" if sign else f"{v}%")

    trs = "".join(f"<tr><td>{e(CATEGORY_NAMES.get(c, c))}</td><td>{d['total']}</td><td>{d['closed']}</td>"
                  f"<td>{pct(d['win_rate'])}</td><td>{pct(d['avg_return'], True)}</td></tr>" for c, d in sm.items() if c not in HIDDEN_HOME)
    return page(f"""<h2>Performance</h2><div class='card'><table><tr><th>Type</th><th>Kul picks</th><th>Band hue</th>
<th>Win rate</th><th>Avg return</th></tr>{trs or "<tr><td colspan=5>Abhi koi data nahi</td></tr>"}</table>
<p class='muted'>Win = Target 1 ya 2 hit. Ek din mein SL aur target dono chhu jaayein to SL maana jaata hai.
Kam se kam 2-3 mahine ka data aane tak in numbers par bharosa na karein.</p></div>""", "/performance")


def _run_bg(name, fn):
    if _bg["name"]:
        return
    def run():
        _bg["name"] = name
        try:
            fn()
        except Exception as ex:
            with SessionLocal() as s:
                s.add(JobLog(job=name, status="error", detail=str(ex)[:800]))
                s.commit()
        finally:
            _bg["name"] = None
    threading.Thread(target=run, daemon=True).start()


HIDDEN_ACTIONS = {"intraday", "btst", "mdm", "cleanup-old", "options-delete"}  # band; URL se ab bhi chalte hain


def purge_options() -> dict:
    """Ek baar (Dishu, 1 Dec 2026): options par kabhi kaam nahi karna. Options ka saara data (purana NSE data, merged file,
    F&O stock list, roz ke snapshots ki table, unke logs) aur options ka code hataata hai. Short/Long-term ko nahi chhoota."""
    import shutil
    from sqlalchemy import text
    d = config.DATA_DIR
    files = 0
    if (d / "options_hist").exists():
        files += len(list((d / "options_hist").iterdir()))
        shutil.rmtree(d / "options_hist")
    for f in [d / "options_hist_all.csv.gz", d / "fno_stocks.json",
              config.BASE_DIR / "app" / "options.py", config.BASE_DIR / "app" / "options_hist.py"]:
        if f.exists():
            f.unlink()
            files += 1
    with SessionLocal() as s:
        snaps = s.execute(text("SELECT COUNT(*) FROM option_snapshots")).scalar() if s.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='option_snapshots'")).first() else 0
        s.execute(text("DROP TABLE IF EXISTS option_snapshots"))
        logs = s.query(JobLog).filter(JobLog.job.like("options%") | JobLog.job.like("%Options data snapshot")).delete(synchronize_session=False)
        s.add(JobLog(job="options_delete", status="ok", detail=f"Options hataye: {files} files, {snaps} snapshots, {logs} logs"))
        s.commit()
    return {"files": files, "snapshots": snaps, "logs": logs}


def cleanup_old() -> dict:
    """Ek baar: database se BTST/Intraday/Market Direction ke picks, rejections, results aur scan logs hataata hai.
    5-min price data files aur Short-term/Long-term records ko haath nahi lagata."""
    cats = ("btst", "intraday", "mdm")
    with SessionLocal() as s:
        ids = [i for (i,) in s.execute(select(Recommendation.id).where(Recommendation.category.in_(cats)))]
        n_out = s.query(Outcome).filter(Outcome.rec_id.in_(ids)).delete(synchronize_session=False) if ids else 0
        n_rec = s.query(Recommendation).filter(Recommendation.category.in_(cats)).delete(synchronize_session=False)
        n_rej = s.query(Rejection).filter(Rejection.category.in_(cats)).delete(synchronize_session=False)
        n_log = s.query(JobLog).filter(JobLog.job.like("scan_btst%") | JobLog.job.like("scan_intraday%")
                                       | (JobLog.job == "scan_mdm")).delete(synchronize_session=False)
        res = {"picks": n_rec, "results": n_out, "rejections": n_rej, "logs": n_log}
        s.add(JobLog(job="cleanup_old", status="ok",
                     detail=f"BTST/Intraday/MDM records hata diye: {n_rec} picks, {n_out} results, {n_rej} rejections, {n_log} logs"))
        s.commit()
    return res

ACTIONS = {
    "update-prices": ("Price data download", update_daily_prices),
    "pick-report": ("Picks ki roz ki report (abhi banao)", pick_report.run_pick_report),
    "options-delete": ("Options ka saara data aur code hatao (ek baar)", lambda: purge_options()),
    "morning": ("Morning report", lambda: (morning_note(), run_scan("short_term"), pick_report.run_pick_report())),
    "intraday": ("Intraday scan (live)", lambda: run_scan("intraday")),
    "btst": ("BTST scan (live)", lambda: run_scan("btst", stage="Final")),
    "mdm": ("Market Direction check (live)", mdm.run_mdm),
    "cleanup-old": ("BTST/Intraday/MDM records hatao (ek baar)", cleanup_old),
    "performance": ("Performance update", update_outcomes),
    "fundamentals": ("Fundamentals download (lamba)", update_fundamentals),
    "long-term": ("Long-term scan", lambda: run_scan("long_term")),
    "backtest": ("Backtest (2 saal)", backtest.run_backtest),
    "intraday-data": ("Intraday 5-min data download (research, ~30 min)", intraday_data.download),
    "intraday-hist": ("Purana 5-min data 2022-2026 (ek baar, ~3 ghante)", intraday_data.download_hist),
    "load-universe": ("NSE 500 list load", load_universe),
}


@app.get("/admin")
def admin():
    with SessionLocal() as s:
        n_stocks = s.scalar(select(func.count(Stock.id)))
        n_rows = s.scalar(select(func.count(PriceDaily.id)))
        logs = list(s.scalars(select(JobLog).order_by(JobLog.id.desc()).limit(15)))
    btns = "".join(f"<a class='btn' href='/run/{k}'>{n}</a>" for k, (n, _) in ACTIONS.items() if k not in HIDDEN_ACTIONS)
    trs = "".join(f"<tr><td>{l.started_at:%d %b %H:%M}</td><td>{e(l.job)}</td>"
                  f"<td class='{'bad' if l.status == 'error' else ''}'>{e(l.status)}</td><td>{e(l.detail[:200])}</td></tr>" for l in logs)
    running = _bg["name"] or scheduler.state["running"]
    fn_, ft_ = coverage()
    return page(f"""<h2>Admin</h2><div class='card'>NSE 500 stocks: {n_stocks} · Daily rows: {n_rows} · Fundamentals: {fn_}/{ft_} · Intraday files: {intraday_data.progress()}/200 · Purana data (2022-26): {intraday_data.hist_progress()}/200
{f"<p><b>Chal raha hai: {e(running)}</b> (page refresh karte rahein)</p>" if running else ""}
<div>{btns}<a class='btn' href='/gemini-test'>Gemini test</a></div></div>
<div class='card'><b>Job log</b><table>{trs}</table></div>""", "/admin")


@app.get("/gemini-test")
def gemini_test():
    txt = ai.generate("Sirf itna likho: Gemini connected hai.", 10)
    if txt:
        return page(f"<div class='card ok'><b>Gemini chal raha hai:</b> {e(txt)}</div>", "/admin")
    return page(f"<div class='card bad'><b>Gemini nahi chala:</b> {e(ai.last_error['msg'])}</div>", "/admin")


@app.get("/run/{key}")
def run_action(key: str):
    if key in ACTIONS:
        name, fn = ACTIONS[key]
        _run_bg(name, fn)
    return RedirectResponse("/admin")


@app.get("/debug/fundamentals/{isin}")
def debug_fundamentals(isin: str):
    """Fundamentals API ka raw jawab (format samajhne ke liye). Isme koi secret nahi hota."""
    import json
    out = {}
    for name, path, params in [
        ("key_ratios", f"/fundamentals/{isin}/key-ratios", None),
        ("income_yearly", f"/fundamentals/{isin}/income-statement", {"type": "consolidated", "time_period": "yearly"}),
        ("balance_sheet", f"/fundamentals/{isin}/balance-sheet", {"type": "consolidated"}),
        ("cash_flow", f"/fundamentals/{isin}/cash-flow", {"type": "consolidated"}),
        ("share_holdings", f"/fundamentals/{isin}/share-holdings", None),
        ("profile", f"/fundamentals/{isin}/profile", None),
    ]:
        try:
            out[name] = upstox_client._get(path, params)
        except Exception as ex:
            out[name] = {"error": str(ex)[:300]}
    return HTMLResponse("<pre>" + html.escape(json.dumps(out, indent=1)[:60000]) + "</pre>")


@app.get("/backtest")
def backtest_page():
    res = backtest.load_result()
    running = _bg["name"] == "Backtest (2 saal)"
    head = ("<p><b>Backtest chal raha hai...</b> 2-5 minute, page refresh karte rahein.</p>" if running
            else "<a class='btn' href='/run/backtest'>Backtest chalao</a>")
    if not res:
        return page(f"<h2>Backtest</h2><div class='card'>Abhi tak backtest nahi chala. {head}</div>", "/backtest")

    def row(name, st):
        if not st or not st.get("n"):
            return f"<tr><td>{e(name)}</td><td colspan=6>-</td></tr>"
        f = lambda v, s="%": "-" if v is None else f"{v}{s}"
        return (f"<tr><td>{e(name)}</td><td>{st['n']}</td><td>{f(st['win_rate'])}</td><td>{f(st['avg_ret'])}</td>"
                f"<td>{f(st['avg_win'])}</td><td>{f(st['avg_loss'])}</td><td>{f(st['sl_rate'])}</td></tr>")

    th = "<tr><th></th><th>Trades</th><th>Win rate</th><th>Avg return</th><th>Avg jeet</th><th>Avg haar</th><th>SL hit</th></tr>"
    body = ""
    for cat, c in res["categories"].items():
        if cat in HIDDEN_HOME:
            continue
        rows = row("Hamari picks", c["overall"]) + row("Random 5 stocks/din (tulna)", c.get("baseline"))
        rows += "".join(row(f"Score {k}", v) for k, v in c.get("by_score", {}).items())
        rows += "".join(row(f"Market {k}", v) for k, v in c.get("by_regime", {}).items())
        body += f"<div class='card'><h3>{e(CATEGORY_NAMES.get(cat, cat))}</h3><table>{th}{rows}</table></div>"
    return page(f"""<h2>Backtest</h2><div class='card'>Period: {e(res['from'])} se {e(res['to'])} · Chala: {e(res['run_at'])}<br>{head}
<p class='muted'>Har trade se cost ghataya gaya: Short-term 0.25%. Universe aaj ki NSE 500 list hai, isliye results thode achhe dikh sakte hain.
Entry din ke close par maani gayi. Ek din mein SL aur target dono chhu jaayein to SL maana gaya.
Achhi strategy ka matlab: hamari picks ka avg return random stocks se saaf zyada ho.</p></div>{body}""", "/backtest")


@app.get("/mdm")
def mdm_page():
    with SessionLocal() as s:
        rows = s.execute(select(Recommendation, Stock, Outcome).join(Stock, Stock.id == Recommendation.stock_id)
                         .join(Outcome, Outcome.rec_id == Recommendation.id, isouter=True)
                         .where(Recommendation.category == mdm.CATEGORY)
                         .order_by(Recommendation.created_at.desc()).limit(200)).all()
        logs = list(s.scalars(select(JobLog).where(JobLog.job == "scan_mdm").order_by(JobLog.id.desc()).limit(10)))
    closed = [o.return_pct for _, _, o in rows if o]
    n = len(closed)
    if n:
        wins = sum(1 for x in closed if x > 0)
        gross = sum(closed) / n
        days = len({r.created_at.date() for r, _, o in rows if o})
        stat = (f"<b>{n}</b> paper trades ({days} din) · Jeet {100 * wins / n:.0f}% · Avg {gross:+.2f}% "
                f"· Cost ({mdm.COST_PCT}%) ghatakar <b class='{'ok' if gross - mdm.COST_PCT > 0 else 'bad'}'>"
                f"{gross - mdm.COST_PCT:+.2f}%</b> per trade")
    else:
        stat = "Abhi koi paper trade band nahi hua."
    trs = "".join(f"<tr><td>{l.started_at:%d %b %H:%M}</td><td class='{'bad' if l.status == 'error' else ''}'>"
                  f"{e(l.status)}</td><td>{e(l.detail[:220])}</td></tr>" for l in logs)
    cards = "".join(pick_card(r, st, o) for r, st, o in rows[:60]) or "<div class='card muted'>Abhi koi paper pick nahi</div>"
    return page(f"""<h2>Market Direction Momentum <span class='tag'>{'Paper tracking' if config.MDM_ENABLED else 'BAND'}</span></h2>
{'' if config.MDM_ENABLED else "<div class='card' style='border:2px solid #e0a800'><b>Intraday abhi band hai.</b> Roz ka 10:20 ka automatic check scheduler se hata diya gaya hai (backtest mein edge bahut patla mila). Purana data safe hai. Wapas chalu karne ke liye .env mein MDM_ENABLED=1 likhein.</div>"}
<div class='card'><b>Rule (roz 10:20 baje, 10:15 wali candle ke baad):</b><br>
· Mazboot din: 60%+ stocks VWAP ke upar aur market average +0.3% ya zyada → 2 sabse zyada badhe stocks <b class='ok'>LONG</b><br>
· Kamzor din: 60%+ stocks VWAP ke neeche aur market average -0.3% ya kam → <b class='bad'>SHORT abhi band</b> (4 saal ke backtest mein SHORT side lagbhag zero thi), aaj koi trade nahi<br>
· Baaki din koi trade nahi · SL 0.5 ATR, target 1 ATR, warna 3:15 par exit<br>
<span class='muted'>Backtest 2022-2026 (4 saal, cost 0.12% ke baad), sirf LONG: 314 trades, win ~46%, +0.26% per trade, PF 1.35; har saal positive
lekin edge ghat raha hai (2022 +0.5%, 2025-26 +0.1%). Isliye 1-2 mahine paper tracking. Result 5-min candles se 3:15 ke baad (4:30 ke job mein) aata hai.</span></div>
<div class='card'>{stat}</div>
<div class='card'><b>Roz ka check</b><table>{trs or "<tr><td>Abhi tak nahi chala</td></tr>"}</table>
<a class='btn' href='/run/mdm'>Abhi check karo</a> <span class='muted'>10:20-10:28 ke bahar sirf preview, paper pick save nahi hota.</span></div>
<div class='grid'>{cards}</div>""", "/mdm")
