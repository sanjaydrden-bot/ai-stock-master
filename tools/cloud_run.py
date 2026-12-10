"""GitHub Actions par roz ke jobs chalata hai, phir dashboard ke pages 'site/' folder mein banata hai.

Upyog:  python -m tools.cloud_run <mode>
mode:   morning  - 8:00 data update + morning report (Short-term picks) + pick report
        panic    - 11:00 / 15:28 panic check
        close    - 15:35 ke baad aaj ka data (quote se) + pick report
        evening  - 18:30 data + performance + pick report
        weekly   - fundamentals + Long-term scan (hafte mein ek baar)
        export   - sirf pages banao
Chhutti / weekend par (weekly aur export ke alawa) kuch nahi chalta, sirf pages bante hain.
"""
import os
import re
import sys
import traceback
from datetime import datetime
from pathlib import Path

os.environ["ASM_NO_SCHEDULER"] = "1"          # cloud par background scheduler nahi chahiye
os.environ["DASHBOARD_PASSWORD"] = "change-me"  # server ka login band; page ka password StatiCrypt lagata hai

from app.data_jobs import is_trading_day, update_daily_prices  # noqa: E402
from app.db import JobLog, SessionLocal  # noqa: E402
from app.panic import run_panic  # noqa: E402
from app.performance import update_outcomes  # noqa: E402
from app.pick_report import run_pick_report  # noqa: E402
from app.scanner import morning_note, run_scan  # noqa: E402

SITE = Path("site")
PAGES = {"/": "index.html", "/picks/short_term": "short_term.html",
         "/picks/long_term": "long_term.html", "/performance": "performance.html"}


def _log(job: str, status: str, detail: str):
    with SessionLocal() as s:
        s.add(JobLog(job=f"cloud:{job}", status=status, detail=detail[:900]))
        s.commit()


def run(mode: str) -> None:
    from app.scheduler import long_term_weekly
    steps = {
        "morning": [update_daily_prices, morning_note, lambda: run_scan("short_term"), run_pick_report],
        "panic": [run_panic],
        "close": [update_daily_prices, run_pick_report],
        "evening": [lambda: update_daily_prices(final=True), update_outcomes, run_pick_report],
        "weekly": [long_term_weekly],
        "export": [],
    }[mode]
    if mode not in ("weekly", "export") and not is_trading_day(datetime.now().date()):
        print("Aaj market band (weekend/chhutti): sirf pages banenge")
        steps = []
    errors = []
    for fn in steps:
        try:
            fn()
        except Exception as e:
            errors.append(f"{getattr(fn, '__name__', 'step')}: {e}")
            traceback.print_exc()
    _log(mode, "ok" if not errors else "error", "GitHub par chala" + ("; " + " | ".join(errors) if errors else ""))
    if errors:
        print("GALTIYAN:", errors)


def _rewrite(html: str) -> str:
    for path, fname in PAGES.items():
        html = html.replace(f"href='{path}'", f"href='{fname}'").replace(f'href="{path}"', f'href="{fname}"')
        html = re.sub(rf"href='{re.escape(path)}#", f"href='{fname}#", html)
    html = re.sub(r"<script>setTimeout\(function\(\)\{location\.reload\(\)\},\d+\)</script>", "", html)
    # sirf computer par chalne wale links hatao
    html = re.sub(r" · <a href='/backtest'>Backtest</a>", "", html)
    html = re.sub(r" · <a href='/admin'>Admin</a>", "", html)
    stamp = datetime.now().strftime("%d %b %Y, %I:%M %p")
    html = html.replace("</main>", f"<p class='muted' style='font-size:12px'>Aakhri update: {stamp} (GitHub par apne aap)</p></main>", 1)
    return html


def export() -> None:
    from fastapi.testclient import TestClient
    from app.server import app
    SITE.mkdir(exist_ok=True)
    c = TestClient(app)
    for path, fname in PAGES.items():
        r = c.get(path)
        (SITE / fname).write_text(_rewrite(r.text), encoding="utf-8")
        print("page:", fname, r.status_code, len(r.text))


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "export"
    if mode != "export":
        run(mode)
    export()
