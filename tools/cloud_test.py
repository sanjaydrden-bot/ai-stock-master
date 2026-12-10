"""GitHub par chalne wala chhota test: kya Upstox yahan (cloud computer) se data deta hai?"""
import sys
from datetime import date, timedelta
from app import upstox_client, live

import os
t = os.getenv("UPSTOX_ANALYTICS_TOKEN", "")
print("TOKEN CHECK: lambai", len(t), "| = ya naam shamil:", ("=" in t[:30]) or ("UPSTOX" in t),
      "| quotes:", t[:1] in "\"'" if t else None, "| khali jagah/newline:", t != t.strip() or "\n" in t,
      "| JWT jaisa (3 hisse):", t.strip().count(".") == 2)
ok = True
try:
    q = live.fetch_quotes(["NSE_INDEX|Nifty 50", "NSE_EQ|INE002A01018"])
    for k, v in q.items():
        print("QUOTE OK", k, "ltp", v["ltp"])
    if not q:
        ok = False
        print("QUOTE: khali jawab")
except Exception as e:
    ok = False
    print("QUOTE FAIL:", str(e)[:300])
try:
    c = upstox_client.daily_candles("NSE_EQ|INE002A01018", date.today() - timedelta(days=10), date.today())
    print("CANDLES OK", len(c), "din, aakhri:", c[-1] if c else None)
    if not c:
        ok = False
except Exception as e:
    ok = False
    print("CANDLES FAIL:", str(e)[:300])
print("NATEEJA:", "PASS - Upstox cloud se chal raha hai" if ok else "FAIL")
sys.exit(0 if ok else 1)
