"""Live market quotes (Upstox full market quote, ek call mein 500 tak instruments)."""
from datetime import datetime

from app import upstox_client

MARKET_OPEN_MIN = 9 * 60 + 15
MARKET_MINUTES = 375  # 9:15 se 3:30


def parse_quotes(data: dict) -> dict:
    """Upstox response ko {instrument_key: {...}} mein badlo. Response ke keys 'NSE_EQ:SYMBOL' hote hain,
    asli instrument key 'instrument_token' field mein hoti hai."""
    out = {}
    for v in (data.get("data") or {}).values():
        key = v.get("instrument_token")
        ohlc = v.get("ohlc") or {}
        ltp = v.get("last_price")
        if not key or ltp is None:
            continue
        net = v.get("net_change") or 0.0
        out[key] = {
            "open": float(ohlc.get("open") or ltp),
            "high": float(ohlc.get("high") or ltp),
            "low": float(ohlc.get("low") or ltp),
            "ltp": float(ltp),
            "volume": float(v.get("volume") or 0),
            "vwap": float(v.get("average_price") or ltp),
            "prev_close": float(ltp) - float(net),
        }
    return out


def fetch_quotes(keys: list[str]) -> dict:
    out = {}
    for i in range(0, len(keys), 450):
        data = upstox_client._get("/market-quote/quotes", {"instrument_key": ",".join(keys[i:i + 450])})
        out.update(parse_quotes(data))
    return out


def day_fraction(now: datetime | None = None) -> float:
    """Market ka kitna hissa beet chuka (volume projection ke liye). Shuruaati minute zyada bhaari hote hain,
    isliye kam se kam 8% maana."""
    now = now or datetime.now()
    mins = now.hour * 60 + now.minute - MARKET_OPEN_MIN
    return min(1.0, max(0.08, mins / MARKET_MINUTES))
