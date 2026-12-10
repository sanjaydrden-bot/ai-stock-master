"""Settings .env file se padhe jaate hain."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

load_dotenv(BASE_DIR / ".env")

UPSTOX_ANALYTICS_TOKEN = os.getenv("UPSTOX_ANALYTICS_TOKEN", "").strip()
UPSTOX_API_KEY = os.getenv("UPSTOX_API_KEY", "")
UPSTOX_API_SECRET = os.getenv("UPSTOX_API_SECRET", "")
UPSTOX_REDIRECT_URI = os.getenv("UPSTOX_REDIRECT_URI", "http://127.0.0.1:8000/upstox/callback")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD", "change-me")

_db = os.getenv("DATABASE_URL", "sqlite:///data/stockmaster.db")
if _db.startswith("sqlite:///") and not _db.startswith("sqlite:////"):
    # relative sqlite path ko project folder se jodo
    _db = "sqlite:///" + str(BASE_DIR / _db.replace("sqlite:///", ""))
DATABASE_URL = _db

TOKEN_FILE = DATA_DIR / "token.json"
UNIVERSE_CSV = DATA_DIR / "ind_nifty500list.csv"

# Backtest (Sep 2025 - Nov 2026) mein BTST rules ka koi edge nahi mila (cost ke baad), isliye default band.
# Chalu karne ke liye .env mein BTST_ENABLED=1 likhein.
BTST_ENABLED = os.getenv("BTST_ENABLED", "0") == "1"

# Intraday backtest (Mar-Nov 2026, 5-min data, 193 liquid stocks): current rule aur 8 alternative rules mein
# koi bhi train aur test dono hisson mein cost (0.12%) ke baad bharosemand edge nahi de saka. Isliye default band.
INTRADAY_ENABLED = os.getenv("INTRADAY_ENABLED", "0") == "1"

# Short-term "pullback in leader" backtest (Dec 2022 - Nov 2026): strategy sirf Bullish market (50 DMA ke upar >=60% stocks)
# mein dono periods mein random se behtar rahi; Sideways/Bearish mein bharosemand nahi. Isliye default: sirf Bullish din par pick.
# Band karne ke liye .env mein SHORT_TERM_BULLISH_ONLY=0 likhein.
SHORT_TERM_BULLISH_ONLY = os.getenv("SHORT_TERM_BULLISH_ONLY", "1") == "1"

# Intraday/day trading band (Nov 2026): 130+ versions ke backtest mein cost ke baad koi bharosemand edge nahi mila; MDM LONG ka edge
# bhi 2025-26 mein sirf +0.1%/trade reh gaya. Isliye MDM ka roz ka 10:20 check scheduler se hata diya (data aur code safe).
# Wapas chalu karne ke liye .env mein MDM_ENABLED=1 likhein.
MDM_ENABLED = os.getenv("MDM_ENABLED", "0") == "1"

