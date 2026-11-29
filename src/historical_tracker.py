"""Append-only historical signal log and 5/20/60 trading-day outcome tracker."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.filings_parser import DetectedSignal


def add_trading_days(start_date_str: str, trading_days: int) -> str:
    dt = datetime.strptime(start_date_str[:10], "%Y-%m-%d").date()
    added = 0
    step = 1 if trading_days >= 0 else -1
    target = abs(trading_days)
    while added < target:
        dt += timedelta(days=step)
        if dt.weekday() < 5:
            added += 1
    return dt.isoformat()


def append_signals_to_history(
    history_jsonl_path: Path,
    ticker: str,
    cik: str,
    signals: List[DetectedSignal],
    score_at_detection: int,
    shares_at_detection: Optional[float],
    recorded_at_utc: str,
) -> int:
    history_jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    existing_ids = set()
    if history_jsonl_path.exists():
        with history_jsonl_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    if rec.get("event_id"):
                        existing_ids.add(rec["event_id"])
                except json.JSONDecodeError:
                    continue

    appended = 0
    with history_jsonl_path.open("a", encoding="utf-8") as f:
        for sig in signals:
            event_id = f"{ticker}:{sig.accession_number}:{sig.signal_type}"
            if event_id in existing_ids:
                continue
            fdate = sig.filing_date or recorded_at_utc[:10]
            record = {
                "event_id": event_id,
                "ticker": ticker,
                "cik": cik,
                "signal_type": sig.signal_type,
                "signal_label": sig.signal_label,
                "status": sig.status,
                "is_actionable_signal": sig.is_actionable_signal,
                "form": sig.form,
                "filing_date": fdate,
                "recorded_at_utc": recorded_at_utc,
                "source_url": sig.source_url,
                "score_at_detection": score_at_detection,
                "shares_at_detection": shares_at_detection,
                "horizons": {
                    "5d": {"target_date": add_trading_days(fdate, 5), "evaluated": False, "share_count_change_pct": None, "announced_offering": None, "completed_offering": None, "price_return_pct": None},
                    "20d": {"target_date": add_trading_days(fdate, 20), "evaluated": False, "share_count_change_pct": None, "announced_offering": None, "completed_offering": None, "price_return_pct": None},
                    "60d": {"target_date": add_trading_days(fdate, 60), "evaluated": False, "share_count_change_pct": None, "announced_offering": None, "completed_offering": None, "price_return_pct": None},
                },
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            existing_ids.add(event_id)
            appended += 1

    return appended


def evaluate_matured_horizons(
    history_jsonl_path: Path,
    as_of_date_str: str,
    latest_shares_by_ticker: Dict[str, Optional[float]],
    latest_signals_by_ticker: Dict[str, List[DetectedSignal]],
) -> int:
    if not history_jsonl_path.exists():
        return 0

    lines = history_jsonl_path.read_text(encoding="utf-8").splitlines()
    updated_count = 0
    out_lines: List[str] = []

    for line in lines:
        if not line.strip():
            continue
        rec: Dict[str, Any] = json.loads(line)
        ticker = rec.get("ticker", "")
        base_shares = rec.get("shares_at_detection")
        curr_shares = latest_shares_by_ticker.get(ticker)
        ticker_sigs = latest_signals_by_ticker.get(ticker, [])

        announced = any(s.status in ("announced", "active") and s.signal_type != "shelf_registration" for s in ticker_sigs)
        completed = any(s.status == "completed" for s in ticker_sigs)

        horizons = rec.get("horizons", {})
        for h_key in ("5d", "20d", "60d"):
            h_obj = horizons.get(h_key)
            if not isinstance(h_obj, dict) or h_obj.get("evaluated"):
                continue
            target_dt = str(h_obj.get("target_date") or "")
            if target_dt and target_dt <= as_of_date_str[:10]:
                h_obj["evaluated"] = True
                h_obj["announced_offering"] = announced
                h_obj["completed_offering"] = completed
                h_obj["price_return_pct"] = None
                if base_shares and curr_shares and base_shares > 0:
                    h_obj["share_count_change_pct"] = round(((curr_shares - base_shares) / base_shares) * 100.0, 2)
                else:
                    h_obj["share_count_change_pct"] = None
                updated_count += 1

        out_lines.append(json.dumps(rec, ensure_ascii=False))

    history_jsonl_path.write_text("\n".join(out_lines) + ("\n" if out_lines else ""), encoding="utf-8")
    return updated_count
