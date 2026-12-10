# AI Stock Master

NSE 500 ke liye personal stock research system. Ye sirf research karta hai, koi trade nahi lagata.

## Abhi kya bana hai (Phase 1)

- Database (computer par SQLite, server par baad mein PostgreSQL)
- Upstox login (roz subah ek baar)
- NSE 500 list database mein daalna
- Har stock ka 2 saal ka daily price data download, uske baad roz sirf naya din
- Technical indicators: DMA 20/50/100/200, EMA 9/20, RSI, MACD, ATR, ADX, VWAP, volume ratio
- Chhota control page: http://127.0.0.1:8000

## Pehli baar setup (Windows)

1. `setup.bat` par double-click karein. Ye Python packages install karega aur `.env` file bana dega.
2. `.env` file Notepad mein kholein aur ye bharein:
   - `UPSTOX_API_KEY` aur `UPSTOX_API_SECRET` (Upstox Developer app se)
   - `GEMINI_API_KEY`
   - `DASHBOARD_PASSWORD`
3. Upstox Developer app mein Redirect URL ye daalein: `http://127.0.0.1:8000/upstox/callback`
4. Nifty 500 list download karein (niftyindices.com par Nifty 500 ka "Index Constituent" CSV) aur use
   `data\ind_nifty500list.csv` naam se rakhein.

## Roz chalane ke liye

1. `run_server.bat` par double-click karein. Browser apne aap khulega.
2. **Login with Upstox** dabayein.
3. Pehli baar: **NSE 500 list load karo**, phir **Price data download karo**.
   Pehli download mein 500 stocks ka data aane mein lagbhag 5-10 minute lagenge.

## Safety

- `.env` file aur `data\token.json` kabhi GitHub par nahi jayenge (`.gitignore` mein hain).
- Is code mein order lagane wala koi function nahi hai.

## Tests

`.venv\Scripts\python -m pytest -q`

## Phase 2 aur 3 (bana hua)

- Scanner + scoring: Short-Term, Intraday (live), BTST (live, 3:15 provisional / 3:25 final)
- Risk Filter: score 70+, risk-reward, liquidity (10 cr+), ek sector se ek pick, Bearish market mein 80+
- Gemini se Hinglish reason aur morning market note (Gemini na chale to template reason)
- Automatic schedule (server khula hona chahiye): 8:00 data, 8:30 morning, 9:30 intraday,
  3:15 / 3:25 BTST, 4:30 performance, 6:30 shaam data + performance.
  Chhutti ke din `data\holidays.txt` mein likhein (har line ek tareekh, jaise 2026-12-25).
- Dashboard: Home, Short-Term, Intraday, BTST, Rejected, Performance, Admin (mobile friendly)
- Password: `.env` mein `DASHBOARD_PASSWORD` set karein to login maangega.

## Aage

Long-term (fundamentals), backtest, delivery data, cloud server par daalna.
