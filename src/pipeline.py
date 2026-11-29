"""Daily Dilution Danger Index (DDI) pipeline orchestrator."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.build_universe import UniverseEntry, expand_universe_from_sec_tickers, load_universe_csv
from src.data_validator import check_staleness, compute_what_changed, validate_payload_schema
from src.facts import CompanyFinancialFacts, FactObservation, extract_company_facts
from src.filings_parser import (
    DetectedSignal,
    classify_filing_text,
    extract_offering_amount_usd,
    extract_recent_filings_from_submissions,
)
from src.financial_analysis import analyze_financials
from src.historical_tracker import append_signals_to_history, evaluate_matured_horizons
from src.market_data import fetch_latest_prices
from src.scoring import SCORING_VERSION, score_company
from src.sec_client import SecEdgarClient


def _build_demo_records(as_of_date_str: str) -> List[Dict[str, Any]]:
    samples = [
        {
            "entry": UniverseEntry("PLUG", "0001093691", "Plug Power Inc.", "Industrials / Clean Energy", "curated_dilution_watch", True, "Demo sample"),
            "facts": CompanyFinancialFacts(
                cash_and_equivalents=FactObservation(185_000_000.0, "2026-09-30", "2026-11-10", "10-Q", "USD", "us-gaap:CashAndCashEquivalentsAtCarryingValue"),
                operating_cash_flow_quarterly=FactObservation(-142_500_000.0, "2026-09-30", "2026-11-10", "10-Q", "USD", "us-gaap:NetCashProvidedByUsedInOperatingActivities"),
                shares_outstanding_current=FactObservation(945_000_000.0, "2026-09-30", "2026-11-10", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                shares_outstanding_prior_yoy=FactObservation(760_000_000.0, "2025-09-30", "2025-11-09", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                warnings=[],
            ),
            "filing_meta": {"form": "424B5", "filing_date": "2026-11-24", "accession_number": "0001093691-26-000112", "source_url": "https://www.sec.gov/edgar/browse/?CIK=0001093691"},
            "text": "Prospectus supplement pursuant to Rule 424(b)(5) under an existing shelf registration and at-the-market sales agreement up to $250 million.",
        },
        {
            "entry": UniverseEntry("SOUN", "0001821747", "SoundHound AI Inc.", "Technology / AI", "curated_dilution_watch", True, "Demo sample"),
            "facts": CompanyFinancialFacts(
                cash_and_equivalents=FactObservation(136_000_000.0, "2026-09-30", "2026-11-09", "10-Q", "USD", "us-gaap:CashAndCashEquivalentsAtCarryingValue"),
                operating_cash_flow_quarterly=FactObservation(-33_000_000.0, "2026-09-30", "2026-11-09", "10-Q", "USD", "us-gaap:NetCashProvidedByUsedInOperatingActivities"),
                shares_outstanding_current=FactObservation(392_000_000.0, "2026-09-30", "2026-11-09", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                shares_outstanding_prior_yoy=FactObservation(335_000_000.0, "2025-09-30", "2025-11-08", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                warnings=[],
            ),
            "filing_meta": {"form": "S-3", "filing_date": "2026-11-20", "accession_number": "0001821747-26-000084", "source_url": "https://www.sec.gov/edgar/browse/?CIK=0001821747"},
            "text": "Form S-3 shelf registration statement to offer and sell securities from time to time subject to market conditions.",
        },
        {
            "entry": UniverseEntry("NVAX", "0001000694", "Novavax Inc.", "Healthcare / Biotech", "curated_dilution_watch", True, "Demo sample"),
            "facts": CompanyFinancialFacts(
                cash_and_equivalents=FactObservation(410_000_000.0, "2026-09-30", "2026-11-12", "10-Q", "USD", "us-gaap:CashAndCashEquivalentsAtCarryingValue"),
                operating_cash_flow_quarterly=FactObservation(-54_000_000.0, "2026-09-30", "2026-11-12", "10-Q", "USD", "us-gaap:NetCashProvidedByUsedInOperatingActivities"),
                shares_outstanding_current=FactObservation(156_000_000.0, "2026-09-30", "2026-11-12", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                shares_outstanding_prior_yoy=FactObservation(141_000_000.0, "2025-09-30", "2025-11-11", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                warnings=[],
            ),
            "filing_meta": {"form": "8-K", "filing_date": "2026-11-18", "accession_number": "0001000694-26-000045", "source_url": "https://www.sec.gov/edgar/browse/?CIK=0001000694"},
            "text": "The company terminated its prior equity distribution agreement; no active ATM sales are currently occurring under that agreement.",
        },
        {
            "entry": UniverseEntry("IONQ", "0001814929", "IonQ Inc.", "Technology / Quantum", "curated_dilution_watch", True, "Demo sample"),
            "facts": CompanyFinancialFacts(
                cash_and_equivalents=FactObservation(320_000_000.0, "2026-09-30", "2026-11-11", "10-Q", "USD", "us-gaap:CashAndCashEquivalentsAtCarryingValue"),
                operating_cash_flow_quarterly=FactObservation(-45_000_000.0, "2026-09-30", "2026-11-11", "10-Q", "USD", "us-gaap:NetCashProvidedByUsedInOperatingActivities"),
                shares_outstanding_current=FactObservation(224_000_000.0, "2026-09-30", "2026-11-11", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                shares_outstanding_prior_yoy=FactObservation(208_000_000.0, "2025-09-30", "2025-11-10", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                warnings=[],
            ),
            "filing_meta": {"form": "8-K", "filing_date": "2026-11-15", "accession_number": "0001814929-26-000031", "source_url": "https://www.sec.gov/edgar/browse/?CIK=0001814929"},
            "text": "Entered into a securities purchase agreement with institutional investors for a private placement of common stock.",
        },
        {
            "entry": UniverseEntry("CRSP", "0001674416", "CRISPR Therapeutics AG", "Healthcare / Gene Editing", "curated_dilution_watch", True, "Demo sample"),
            "facts": CompanyFinancialFacts(
                cash_and_equivalents=FactObservation(1_850_000_000.0, "2026-09-30", "2026-11-05", "10-Q", "USD", "us-gaap:CashAndCashEquivalentsAtCarryingValue"),
                operating_cash_flow_quarterly=FactObservation(-75_000_000.0, "2026-09-30", "2026-11-05", "10-Q", "USD", "us-gaap:NetCashProvidedByUsedInOperatingActivities"),
                shares_outstanding_current=FactObservation(86_500_000.0, "2026-09-30", "2026-11-05", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                shares_outstanding_prior_yoy=FactObservation(84_000_000.0, "2025-09-30", "2025-11-04", "10-Q", "shares", "dei:EntityCommonStockSharesOutstanding"),
                warnings=[],
            ),
            "filing_meta": {"form": "10-Q", "filing_date": "2026-11-05", "accession_number": "0001674416-26-000022", "source_url": "https://www.sec.gov/edgar/browse/?CIK=0001674416"},
            "text": "Quarterly operating update; no new equity offering program announced in the current period.",
        },
    ]

    as_of_dt = datetime.strptime(as_of_date_str[:10], "%Y-%m-%d").date()
    built: List[Dict[str, Any]] = []
    for item in samples:
        entry: UniverseEntry = item["entry"]
        facts: CompanyFinancialFacts = item["facts"]
        fm = item["filing_meta"]
        sigs = classify_filing_text(
            text=item["text"],
            form=fm["form"],
            filing_date=fm["filing_date"],
            accession_number=fm["accession_number"],
            source_url=fm["source_url"],
            ticker=entry.ticker,
        )
        fin = analyze_financials(facts, sigs)
        sc = score_company(sigs, fin, as_of_dt)
        offering_usd = extract_offering_amount_usd(item["text"]) if sigs else None
        built.append({
            "ticker": entry.ticker,
            "cik": entry.cik,
            "company_name": entry.company_name,
            "sector": entry.sector,
            "cohort": entry.cohort,
            "current_share_price": None,
            "market_cap_usd": None,
            "offering_amount_usd": offering_usd,
            "offering_pct_of_market_cap": None,
            "dilution_risk_score": sc.score,
            "risk_category": sc.risk_category,
            "cash_runway_months": fin.cash_runway_months,
            "share_growth_yoy_pct": fin.share_growth_yoy_pct,
            "financing_pressure_level": fin.financing_pressure_level,
            "latest_sec_filing": fm,
            "source_filing_date": fm["filing_date"],
            "evidence_links": [fm["source_url"]],
            "signals": [s.to_dict() for s in sigs],
            "_signal_objs": sigs,
            "financials": fin.to_dict(),
            "scoring": sc.to_dict(),
            "data_freshness": "demo_fixture",
            "missing_data_warnings": fin.limitations + ["Real-time equity price feed not configured (null by design)."],
        })
    return built


def _resolve_cik_from_tickers(client: SecEdgarClient, ticker: str, fallback_cik: str) -> str:
    """Resolve CIK from SEC company_tickers.json if needed while falling back to configured CIK."""
    t_res = client.fetch_company_tickers()
    if t_res.ok and isinstance(t_res.data, dict):
        target = ticker.strip().upper()
        for _, item in t_res.data.items():
            if isinstance(item, dict) and str(item.get("ticker", "")).strip().upper() == target:
                raw_cik = item.get("cik_str")
                if raw_cik is not None:
                    return client.normalize_cik(raw_cik)
    return fallback_cik


def run_pipeline(
    repo_root: Path,
    demo: bool = False,
    limit: Optional[int] = None,
    expand_to: Optional[int] = None,
    user_agent: Optional[str] = None,
) -> Dict[str, Any]:
    now_utc = datetime.now(timezone.utc)
    generated_at_utc = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    today_date_str = now_utc.strftime("%Y-%m-%d")
    as_of_dt = now_utc.date()

    data_dir = repo_root / "data"
    universe_path = data_dir / "universe.csv"
    latest_path = data_dir / "latest.json"
    run_status_path = data_dir / "run_status.json"
    signal_history_path = data_dir / "signal_history.jsonl"
    history_dir = data_dir / "history"
    history_dir.mkdir(parents=True, exist_ok=True)

    previous_payload: Optional[Dict[str, Any]] = None
    if latest_path.exists():
        try:
            previous_payload = json.loads(latest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            previous_payload = None

    errors: List[str] = []
    warnings_log: List[str] = []
    missing_data_notes: List[str] = []
    companies_rows: List[Dict[str, Any]] = []
    processed_count = 0

    if demo:
        raw_rows = _build_demo_records(today_date_str)
        if limit:
            raw_rows = raw_rows[:limit]
        processed_count = len(raw_rows)
        companies_rows = raw_rows
        data_as_of_date = today_date_str
        pipeline_status = "partial"
        missing_data_notes.append("Executed in --demo mode; SEC live endpoints were not queried.")
    else:
        ua = user_agent or os.environ.get("SEC_USER_AGENT", "").strip()
        if not ua:
            ua = "DilutionDangerIndex/1.0 (research@smartchoicelinks.com)"
            missing_data_notes.append("SEC_USER_AGENT not set in env; using default contact identifier.")

        client = SecEdgarClient(user_agent=ua)
        universe = load_universe_csv(universe_path, active_only=True)

        if expand_to and expand_to > len(universe):
            t_res = client.fetch_company_tickers()
            if t_res.ok and isinstance(t_res.data, dict):
                universe = expand_universe_from_sec_tickers(universe, t_res.data, target_size=expand_to)
            else:
                warnings_log.append(f"Universe expansion skipped: {t_res.error}")

        if limit:
            universe = universe[:limit]

        prices_by_ticker = fetch_latest_prices([e.ticker for e in universe])

        for entry in universe:
            processed_count += 1
            cik_to_use = client.normalize_cik(entry.cik)
            sub_res = client.fetch_submissions(cik_to_use)

            if not sub_res.ok and sub_res.status_code == 404:
                resolved_cik = _resolve_cik_from_tickers(client, entry.ticker, cik_to_use)
                if resolved_cik != cik_to_use:
                    cik_to_use = resolved_cik
                    sub_res = client.fetch_submissions(cik_to_use)

            facts_res = client.fetch_company_facts(cik_to_use)

            recent_filings: List[dict] = []
            if sub_res.ok and isinstance(sub_res.data, dict):
                recent_filings = extract_recent_filings_from_submissions(
                    sub_res.data, cik_to_use, entry.ticker, max_filings=10
                )
            else:
                msg = f"{entry.ticker} ({cik_to_use}) submissions unavailable: {sub_res.error}"
                if sub_res.status_code == 404:
                    warnings_log.append(msg)
                else:
                    errors.append(msg)

            latest_filing = recent_filings[0] if recent_filings else None
            sigs: List[DetectedSignal] = []
            offering_amount_usd: Optional[float] = None

            if latest_filing and latest_filing.get("source_url"):
                doc_res = client.get_text(latest_filing["source_url"])
                snippet_text = (
                    doc_res.data[:120000]
                    if doc_res.ok and isinstance(doc_res.data, str)
                    else f"{latest_filing.get('form', '')} {latest_filing.get('primary_doc_description', '')} {latest_filing.get('items', '')}"
                )
                sigs = classify_filing_text(
                    text=snippet_text,
                    form=latest_filing["form"],
                    filing_date=latest_filing["filing_date"],
                    accession_number=latest_filing["accession_number"],
                    source_url=latest_filing["source_url"],
                    ticker=entry.ticker,
                )
                if sigs:
                    offering_amount_usd = extract_offering_amount_usd(snippet_text)

            if facts_res.ok and isinstance(facts_res.data, dict):
                facts_obj = extract_company_facts(facts_res.data)
            else:
                note = f"XBRL companyfacts unavailable ({facts_res.error or 'HTTP error'}); financial ratios marked N/A."
                facts_obj = CompanyFinancialFacts(warnings=[note])
                if facts_res.status_code == 404:
                    warnings_log.append(f"{entry.ticker} ({cik_to_use}): {note}")
                else:
                    errors.append(f"{entry.ticker} ({cik_to_use}): {note}")

            fin_res = analyze_financials(facts_obj, sigs)
            score_res = score_company(sigs, fin_res, as_of_dt)

            share_price = prices_by_ticker.get(entry.ticker.strip().upper())
            shares_curr = fin_res.shares_current
            market_cap_usd: Optional[float] = None
            if share_price is not None and share_price > 0 and shares_curr is not None and shares_curr > 0:
                market_cap_usd = round(share_price * shares_curr, 2)

            offering_pct_mcap: Optional[float] = None
            if offering_amount_usd is not None and market_cap_usd is not None and market_cap_usd > 0:
                offering_pct_mcap = round((offering_amount_usd / market_cap_usd) * 100.0, 2)

            row_warnings = list(fin_res.limitations)
            if share_price is None:
                row_warnings.append("Daily share price unavailable from equity market feed.")

            companies_rows.append({
                "ticker": entry.ticker,
                "cik": cik_to_use,
                "company_name": entry.company_name,
                "sector": entry.sector,
                "cohort": entry.cohort,
                "current_share_price": share_price,
                "market_cap_usd": market_cap_usd,
                "offering_amount_usd": offering_amount_usd,
                "offering_pct_of_market_cap": offering_pct_mcap,
                "dilution_risk_score": score_res.score,
                "risk_category": score_res.risk_category,
                "cash_runway_months": fin_res.cash_runway_months,
                "share_growth_yoy_pct": fin_res.share_growth_yoy_pct,
                "financing_pressure_level": fin_res.financing_pressure_level,
                "latest_sec_filing": latest_filing,
                "source_filing_date": latest_filing["filing_date"] if latest_filing else None,
                "evidence_links": [latest_filing["source_url"]] if latest_filing and latest_filing.get("source_url") else [],
                "signals": [s.to_dict() for s in sigs],
                "_signal_objs": sigs,
                "financials": fin_res.to_dict(),
                "scoring": sc_res.to_dict() if hasattr(sc_res, "to_dict") else score_res.to_dict(),
                "data_freshness": "sec_edgar_live",
                "missing_data_warnings": row_warnings,
            })

        data_as_of_date = today_date_str
        if not companies_rows and previous_payload:
            pipeline_status = "failed"
            errors.append("Live SEC run produced zero records; preserving previous valid dataset.")
            prev_status = {
                "status": pipeline_status,
                "last_update_utc": generated_at_utc,
                "last_successful_dataset_utc": previous_payload.get("generated_at_utc"),
                "companies_processed": processed_count,
                "errors": errors,
                "warnings": warnings_log,
                "missing_data": missing_data_notes,
            }
            run_status_path.write_text(json.dumps(prev_status, indent=2), encoding="utf-8")
            return previous_payload

        pipeline_status = "success" if not errors else "partial"

    companies_rows.sort(key=lambda r: (-r["dilution_risk_score"], r["ticker"]))
    for idx, row in enumerate(companies_rows, start=1):
        row["rank"] = idx

    shares_map: Dict[str, Optional[float]] = {}
    sigs_map: Dict[str, List[DetectedSignal]] = {}
    for row in companies_rows:
        t = row["ticker"]
        shares_map[t] = (row.get("financials") or {}).get("shares_current")
        sig_objs = row.pop("_signal_objs", [])
        sigs_map[t] = sig_objs
        append_signals_to_history(
            history_jsonl_path=signal_history_path,
            ticker=t,
            cik=row["cik"],
            signals=sig_objs,
            score_at_detection=row["dilution_risk_score"],
            shares_at_detection=shares_map[t],
            recorded_at_utc=generated_at_utc,
        )

    evaluate_matured_horizons(
        history_jsonl_path=signal_history_path,
        as_of_date_str=today_date_str,
        latest_shares_by_ticker=shares_map,
        latest_signals_by_ticker=sigs_map,
    )

    what_changed = compute_what_changed(companies_rows, previous_payload)
    high_risk_count = sum(1 for r in companies_rows if r["risk_category"] == "High")
    elevated_risk_count = sum(1 for r in companies_rows if r["risk_category"] == "Elevated")
    new_signals_count = len(what_changed.get("newly_detected_signals", []))

    prev_success_utc = generated_at_utc if companies_rows else (previous_payload.get("generated_at_utc") if previous_payload else None)
    is_stale, _, staleness_msg = check_staleness(prev_success_utc, as_of_dt, max_stale_days=2)

    payload: Dict[str, Any] = {
        "platform": "DILUTION DANGER INDEX (DDI)",
        "website": "https://www.smartchoicelinks.com/dilution-danger-index/",
        "scoring_version": SCORING_VERSION,
        "generated_at_utc": generated_at_utc,
        "data_as_of_date": data_as_of_date,
        "pipeline_status": pipeline_status,
        "is_stale": is_stale,
        "staleness_message": staleness_msg,
        "kpis": {
            "companies_monitored": len(companies_rows),
            "high_risk_companies": high_risk_count,
            "elevated_risk_companies": elevated_risk_count,
            "new_signals_today": new_signals_count,
            "last_successful_update_utc": prev_success_utc,
        },
        "what_changed_today": what_changed,
        "companies": companies_rows,
        "disclaimer": (
            "Dilution Danger Index provides informational research based on public filings and financial data. "
            "Risk scores are heuristic screening indicators, not probabilities of future dilution or investment "
            "recommendations. Users should independently verify source documents and consult qualified professionals "
            "before making investment decisions."
        ),
    }

    schema_errors = validate_payload_schema(payload)
    if schema_errors:
        errors.extend(schema_errors)
        payload["pipeline_status"] = "partial"

    latest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    (history_dir / f"{today_date_str}.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    run_status = {
        "status": payload["pipeline_status"],
        "last_update_utc": generated_at_utc,
        "last_successful_update_utc": prev_success_utc,
        "companies_processed": processed_count,
        "companies_published": len(companies_rows),
        "errors": errors,
        "warnings": warnings_log,
        "missing_data": missing_data_notes,
    }
    run_status_path.write_text(json.dumps(run_status, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run Dilution Danger Index (DDI) daily pipeline.")
    parser.add_argument("--demo", action="store_true", help="Run using deterministic offline demo fixtures.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of universe companies processed.")
    parser.add_argument("--expand-to", type=int, default=None, help="Expand universe deterministically to N companies via SEC tickers.")
    parser.add_argument("--user-agent", type=str, default=None, help="SEC User-Agent with contact email.")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    result = run_pipeline(repo_root=repo_root, demo=args.demo, limit=args.limit, expand_to=args.expand_to, user_agent=args.user_agent)
    print(f"DDI Pipeline finished: status={result.get('pipeline_status')} companies={len(result.get('companies', []))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
