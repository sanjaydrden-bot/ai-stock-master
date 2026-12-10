"""NSE 500 list ko database mein daalna.

List niftyindices.com se ek baar haath se download karni hai (ind_nifty500list.csv)
aur data/ folder mein rakhni hai. Columns: Company Name, Industry, Symbol, Series, ISIN Code.
"""
import pandas as pd
import requests
from sqlalchemy import select

from app import config
from app.db import SessionLocal, Stock


NIFTY500_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"


def download_universe() -> None:
    """niftyindices.com ki public Nifty 500 list ek baar download karo."""
    r = requests.get(NIFTY500_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    if not r.text.startswith("Company Name"):
        raise RuntimeError("Nifty 500 list sahi format mein nahi aayi")
    config.UNIVERSE_CSV.write_text(r.text, encoding="utf-8")


def load_universe(csv_path=None) -> int:
    csv_path = csv_path or config.UNIVERSE_CSV
    if not csv_path.exists() and csv_path == config.UNIVERSE_CSV:
        try:
            download_universe()
        except Exception:
            pass
    if not csv_path.exists():
        raise FileNotFoundError(
            f"{csv_path.name} nahi mili. niftyindices.com se Nifty 500 list download karke data/ mein rakhein.")
    df = pd.read_csv(csv_path)
    df.columns = [c.strip() for c in df.columns]
    added = 0
    with SessionLocal() as s:
        existing = {x.isin for x in s.scalars(select(Stock))}
        for _, r in df.iterrows():
            isin = str(r["ISIN Code"]).strip()
            if isin in existing:
                continue
            s.add(Stock(
                symbol=str(r["Symbol"]).strip(),
                name=str(r["Company Name"]).strip(),
                industry=str(r.get("Industry", "")).strip(),
                isin=isin,
                instrument_key=f"NSE_EQ|{isin}",
            ))
            added += 1
        s.commit()
    return added
