"""Data quality validation, staleness detection, and snapshot diffing."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional


def validate_payload_schema(payload: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    for k in ["generated_at_utc", "data_as_of_date", "pipeline_status", "companies", "kpis", "what_changed_today"]:
        if k not in payload:
            errors.append(f"Missing top-level field: {k}")

    companies = payload.get("companies")
    if not isinstance(companies, list):
        errors.append("'companies' must be a list.")
        return errors

    seen_tickers = set()
    for idx, c in enumerate(companies):
        t = str(c.get("ticker") or "").strip().upper()
        if not t:
            errors.append(f"Company at index {idx} missing ticker.")
            continue
        if t in seen_tickers:
            errors.append(f"Duplicate company ticker in output: {t}")
        seen_tickers.add(t)

        score = c.get("dilution_risk_score")
        if not isinstance(score, int) or not (0 <= score <= 100):
            errors.append(f"Company {t} has invalid dilution_risk_score: {score}")

    return errors


def check_staleness(last_successful_update_utc: Optional[str], reference_date: date, max_stale_days: int = 2) -> tuple[bool, Optional[int], str]:
    if not last_successful_update_utc:
        return True, None, "No prior successful update timestamp recorded."
    try:
        dt = datetime.fromisoformat(last_successful_update_utc.replace("Z", "+00:00")).date()
        age_days = max(0, (reference_date - dt).days)
        is_stale = age_days > max_stale_days
        msg = (
            f"Dataset is {age_days} day(s) old (threshold: {max_stale_days} days); treat as stale until refreshed."
            if is_stale
            else f"Dataset refreshed {age_days} day(s) ago."
        )
        return is_stale, age_days, msg
    except ValueError:
        return True, None, f"Unparseable update timestamp: {last_successful_update_utc}"


def compute_what_changed(current_companies: List[Dict[str, Any]], previous_payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    prev_map: Dict[str, Dict[str, Any]] = {}
    if isinstance(previous_payload, dict):
        for item in previous_payload.get("companies", []):
            t = str(item.get("ticker") or "").upper()
            if t:
                prev_map[t] = item

    new_filings: List[Dict[str, Any]] = []
    increased_scores: List[Dict[str, Any]] = []
    reduced_scores: List[Dict[str, Any]] = []
    newly_detected_signals: List[Dict[str, Any]] = []
    removed_or_expired_signals: List[Dict[str, Any]] = []

    for curr in current_companies:
        t = curr["ticker"]
        curr_score = curr["dilution_risk_score"]
        curr_filing_acc = (curr.get("latest_sec_filing") or {}).get("accession_number")
        curr_sig_ids = {s.get("signal_id") for s in curr.get("signals", []) if s.get("is_actionable_signal")}

        prev = prev_map.get(t)
        if not prev:
            if curr_filing_acc:
                new_filings.append({
                    "ticker": t,
                    "company_name": curr.get("company_name"),
                    "form": (curr.get("latest_sec_filing") or {}).get("form"),
                    "filing_date": (curr.get("latest_sec_filing") or {}).get("filing_date"),
                    "source_url": (curr.get("latest_sec_filing") or {}).get("source_url"),
                })
            for s in curr.get("signals", []):
                if s.get("is_actionable_signal"):
                    newly_detected_signals.append({
                        "ticker": t,
                        "signal_label": s.get("signal_label"),
                        "status": s.get("status"),
                        "filing_date": s.get("filing_date"),
                        "source_url": s.get("source_url"),
                    })
            continue

        prev_score = prev.get("dilution_risk_score", 0)
        if curr_score > prev_score:
            increased_scores.append({"ticker": t, "company_name": curr.get("company_name"), "previous_score": prev_score, "current_score": curr_score, "delta": curr_score - prev_score})
        elif curr_score < prev_score:
            reduced_scores.append({"ticker": t, "company_name": curr.get("company_name"), "previous_score": prev_score, "current_score": curr_score, "delta": curr_score - prev_score})

        prev_filing_acc = (prev.get("latest_sec_filing") or {}).get("accession_number")
        if curr_filing_acc and curr_filing_acc != prev_filing_acc:
            new_filings.append({
                "ticker": t,
                "company_name": curr.get("company_name"),
                "form": (curr.get("latest_sec_filing") or {}).get("form"),
                "filing_date": (curr.get("latest_sec_filing") or {}).get("filing_date"),
                "source_url": (curr.get("latest_sec_filing") or {}).get("source_url"),
            })

        prev_sigs_by_id = {s.get("signal_id"): s for s in prev.get("signals", []) if s.get("is_actionable_signal") and s.get("signal_id")}
        prev_sig_ids = set(prev_sigs_by_id.keys())

        for s in curr.get("signals", []):
            sid = s.get("signal_id")
            if s.get("is_actionable_signal") and sid and sid not in prev_sig_ids:
                newly_detected_signals.append({
                    "ticker": t,
                    "signal_label": s.get("signal_label"),
                    "status": s.get("status"),
                    "filing_date": s.get("filing_date"),
                    "source_url": s.get("source_url"),
                })

        for sid in (prev_sig_ids - curr_sig_ids):
            old_s = prev_sigs_by_id[sid]
            removed_or_expired_signals.append({
                "ticker": t,
                "signal_label": old_s.get("signal_label"),
                "filing_date": old_s.get("filing_date"),
                "reason": "No longer active in current scored set (expired or superseded)",
            })

    return {
        "has_previous_snapshot": previous_payload is not None,
        "new_filings": new_filings,
        "increased_scores": increased_scores,
        "reduced_scores": reduced_scores,
        "newly_detected_signals": newly_detected_signals,
        "removed_or_expired_signals": removed_or_expired_signals,
    }
