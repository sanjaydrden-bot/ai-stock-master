"""Upstox API: login aur data. Isme order lagane wala koi code nahi hai (sirf research)."""
import json
import threading
import time
from datetime import date, datetime
from urllib.parse import urlencode

import requests

from app import config

BASE = "https://api.upstox.com/v2"


def login_url() -> str:
    q = urlencode({
        "response_type": "code",
        "client_id": config.UPSTOX_API_KEY,
        "redirect_uri": config.UPSTOX_REDIRECT_URI,
    })
    return f"{BASE}/login/authorization/dialog?{q}"


def exchange_code(code: str) -> dict:
    """Login ke baad mila code dekar us din ka access token lo aur save karo."""
    r = requests.post(
        f"{BASE}/login/authorization/token",
        headers={"Accept": "application/json",
                 "Content-Type": "application/x-www-form-urlencoded"},
        data={
            "code": code,
            "client_id": config.UPSTOX_API_KEY,
            "client_secret": config.UPSTOX_API_SECRET,
            "redirect_uri": config.UPSTOX_REDIRECT_URI,
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    r.raise_for_status()
    data = r.json()
    config.TOKEN_FILE.write_text(json.dumps({
        "access_token": data["access_token"],
        "saved_on": date.today().isoformat(),
        "user": data.get("user_name", ""),
    }))
    return data


def token_status() -> dict:
    """Analytics token (.env) hai to wahi use hoga; warna aaj ka login token."""
    if config.UPSTOX_ANALYTICS_TOKEN:
        return {"ok": True, "msg": "Analytics token set hai (read-only, 1 saal)"}
    if not config.TOKEN_FILE.exists():
        return {"ok": False, "msg": "Upstox login nahi hua"}
    t = json.loads(config.TOKEN_FILE.read_text())
    if t.get("saved_on") != date.today().isoformat():
        return {"ok": False, "msg": "Token purana hai, aaj login karein"}
    return {"ok": True, "msg": f"Logged in ({t.get('user', '')})"}


def _token() -> str:
    st = token_status()
    if not st["ok"]:
        raise RuntimeError(st["msg"])
    if config.UPSTOX_ANALYTICS_TOKEN:
        return config.UPSTOX_ANALYTICS_TOKEN
    return json.loads(config.TOKEN_FILE.read_text())["access_token"]


# Upstox limit: 50/sec, 500/min, 2000 per 30 min. Hum har call ke beech ~0.95 sec rakhte hain
# (≈ 63/min, ≈ 1890 per 30 min) taaki limit kabhi paar na ho.
_rl = {"last": 0.0}
_rl_lock = threading.Lock()
MIN_GAP = 0.95


def _throttle():
    with _rl_lock:
        wait = _rl["last"] + MIN_GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _rl["last"] = time.monotonic()


def _get(path: str, params: dict | None = None) -> dict:
    for attempt in range(5):
        _throttle()
        r = requests.get(
            path if path.startswith("http") else f"{BASE}{path}",
            headers={"Accept": "application/json", "Authorization": f"Bearer {_token()}"},
            params=params, timeout=30,
        )
        if r.status_code == 429:  # rate limit: ruk kar dobara
            time.sleep(60 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()
    return {}


def daily_candles(instrument_key: str, from_date: date, to_date: date) -> list[dict]:
    """Daily OHLCV candles. Upstox ka format: [timestamp, open, high, low, close, volume, oi]."""
    path = f"/historical-candle/{instrument_key}/day/{to_date.isoformat()}/{from_date.isoformat()}"
    data = _get(path)
    return parse_candles(data)


def parse_candles(data: dict) -> list[dict]:
    out = []
    for c in data.get("data", {}).get("candles", []):
        out.append({
            "date": datetime.fromisoformat(c[0]).date(),
            "open": float(c[1]), "high": float(c[2]), "low": float(c[3]),
            "close": float(c[4]), "volume": float(c[5]),
        })
    out.sort(key=lambda x: x["date"])
    return out


def ltp(instrument_keys: list[str]) -> dict:
    return _get("/market-quote/ltp", {"instrument_key": ",".join(instrument_keys)})
