"""Daily equity close price fetcher with batching and graceful fallback."""

from __future__ import annotations

import time
from typing import Dict, List, Optional
import requests


def _fetch_single_chart_price(ticker: str, session: requests.Session, timeout: int = 12) -> Optional[float]:
    """Fallback fetch via Yahoo v8 chart endpoint for a single ticker."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=5d&interval=1d"
    try:
        resp = session.get(url, timeout=timeout)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        result = (((payload or {}).get("chart") or {}).get("result") or [None])[0]
        if not isinstance(result, dict):
            return None
        meta = result.get("meta") or {}
        price = meta.get("regularMarketPrice") or meta.get("previousClose")
        if price is not None and float(price) > 0:
            return round(float(price), 4)
        closes = ((((result.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or [])
        valid_closes = [float(c) for c in closes if c is not None and float(c) > 0]
        if valid_closes:
            return round(valid_closes[-1], 4)
    except Exception:
        return None
    return None


def fetch_latest_prices(tickers: List[str]) -> Dict[str, Optional[float]]:
    """Fetch latest available daily close / market prices for a list of US equity tickers."""
    clean_tickers = sorted({t.strip().upper() for t in tickers if t and t.strip()})
    prices: Dict[str, Optional[float]] = {t: None for t in clean_tickers}
    if not clean_tickers:
        return prices

    try:
        import yfinance as yf  # type: ignore

        df = yf.download(
            tickers=clean_tickers,
            period="5d",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=False,
        )
        if df is not None and not df.empty:
            if len(clean_tickers) == 1:
                t = clean_tickers[0]
                if "Close" in df.columns:
                    series = df["Close"].dropna()
                    if not series.empty and float(series.iloc[-1]) > 0:
                        prices[t] = round(float(series.iloc[-1]), 4)
            else:
                for t in clean_tickers:
                    try:
                        if t in df.columns.get_level_values(0):
                            series = df[t]["Close"].dropna()
                            if not series.empty and float(series.iloc[-1]) > 0:
                                prices[t] = round(float(series.iloc[-1]), 4)
                    except Exception:
                        continue
    except Exception:
        pass

    missing = [t for t, val in prices.items() if val is None]
    if missing:
        session = requests.Session()
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "application/json",
        })
        for idx, t in enumerate(missing):
            if idx > 0:
                time.sleep(0.35)
            prices[t] = _fetch_single_chart_price(t, session=session)

    return prices
