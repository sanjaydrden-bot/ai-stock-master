"""Gemini: sirf explanation aur summary likhne ke liye. Numbers kabhi Gemini se nahi aate.
Gemini fail ho to system template wala reason use karta hai, kaam nahi rukta."""
import os
import re

import requests

from app import config

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
last_error = {"msg": ""}
LIST_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_models_cache: list = []


def _version(name: str) -> tuple:
    m = re.search(r"gemini-(\d+)(?:\.(\d+))?", name)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)


def pick_model(names: list[str]) -> list[str]:
    """generateContent wale 'flash' models mein se sabse naya, stable pehle (preview/lite/image/tts nahi)."""
    bad = ("lite", "image", "tts", "audio", "live", "embedding", "thinking", "exp")
    good = [n for n in names if "flash" in n and not any(b in n for b in bad)]
    stable = [n for n in good if "preview" not in n]
    return sorted(stable, key=_version, reverse=True) + sorted(set(good) - set(stable), key=_version, reverse=True)


def models() -> list[str]:
    if os.getenv("GEMINI_MODEL"):
        return [os.getenv("GEMINI_MODEL")]
    if not _models_cache:
        try:
            r = requests.get(LIST_URL, headers={"x-goog-api-key": config.GEMINI_API_KEY},
                             params={"pageSize": 200}, timeout=20)
            r.raise_for_status()
            names = [m["name"].split("/", 1)[1] for m in r.json().get("models", [])
                     if "generateContent" in m.get("supportedGenerationMethods", [])]
            _models_cache.extend(pick_model(names)[:3])
        except Exception as ex:
            last_error["msg"] = f"Model list nahi mili: {type(ex).__name__}: {str(ex)[:200]}"
    return _models_cache or ["gemini-flash-latest"]

STYLE = ("Tum ek Indian stock research assistant ho. Hinglish (Roman script) mein, saaf aur chhota likho. "
         "Sirf diye gaye numbers use karo, koi naya number, target ya news mat banao. "
         "Buy/sell ki salah mat do; ise research note ki tarah likho. "
         "Sirf saada text likho: markdown, *, #, bullet ya heading mat use karo.")


def generate(prompt: str, max_words: int = 80) -> str | None:
    if not config.GEMINI_API_KEY:
        last_error["msg"] = "GEMINI_API_KEY .env mein nahi mili"
        return None
    body = {"contents": [{"parts": [{"text": f"{STYLE}\nZyada se zyada {max_words} shabd.\n\n{prompt}"}]}],
            "generationConfig": {"temperature": 0.3}}
    for model in models():
        try:
            r = requests.post(URL.format(model=model), json=body, timeout=60,
                              headers={"x-goog-api-key": config.GEMINI_API_KEY})
            if r.status_code != 200:
                last_error["msg"] = f"{model}: HTTP {r.status_code} {r.text[:300]}"
                continue  # agla model try karo
            parts = r.json()["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts).strip()
            text = re.sub(r"[*#]+", "", text).replace("\n", " ").strip()
            if text:
                last_error["msg"] = ""
                return text
        except Exception as ex:
            last_error["msg"] = f"{model}: {type(ex).__name__}: {str(ex)[:200]}"
            continue
    return None


def pick_reason(category_name: str, symbol: str, industry: str, score: float, breakdown: dict,
                entry: float, sl: float, t1: float, t2: float, rr: float, regime: str,
                facts: str = "") -> str | None:
    parts = ", ".join(f"{k}: {v:g}" for k, v in breakdown.items())
    prompt = (f"{category_name} research pick: {symbol} ({industry}). Score {score}/100. "
              f"Score breakdown: {parts}. Entry {entry}, Stop loss {sl}, Target1 {t1}, Target2 {t2}, "
              f"Risk-reward 1:{rr:.1f}. Market regime: {regime}. "
              + (f"Fundamentals: {facts}. " if facts else "") +
"2-3 line mein batao ye stock kyun select hua aur sabse bada risk kya hai.")
    return generate(prompt, 70)


def market_summary(regime: str, breadth: float, top_sectors: list, weak_sectors: list, data_date) -> str | None:
    prompt = (f"Data date {data_date}. Market regime: {regime}; {breadth:.0%} NSE 500 stocks 50 DMA ke upar. "
              f"Sabse mazboot sectors (1 mahina): {', '.join(top_sectors)}. Kamzor sectors: {', '.join(weak_sectors)}. "
              "Ek chhota morning market note likho: market ka mood, kahan dhyan dena hai, kya savdhani rakhni hai.")
    return generate(prompt, 90)
