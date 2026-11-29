"""Extract financial facts and share counts from SEC XBRL companyfacts JSON."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional

STANDARD_FORMS = {"10-Q", "10-K", "20-F", "6-K"}


@dataclass
class FactObservation:
    value: float
    end_date: str
    filed_date: str
    form: str
    unit: str
    tag: str
    start_date: Optional[str] = None
    period_days: Optional[int] = None


@dataclass
class CompanyFinancialFacts:
    cash_and_equivalents: Optional[FactObservation] = None
    operating_cash_flow_quarterly: Optional[FactObservation] = None
    shares_outstanding_current: Optional[FactObservation] = None
    shares_outstanding_prior_yoy: Optional[FactObservation] = None
    current_liabilities: Optional[FactObservation] = None
    long_term_debt: Optional[FactObservation] = None
    warnings: List[str] = None

    def __post_init__(self) -> None:
        if self.warnings is None:
            self.warnings = []


def _parse_iso_date(raw_dt: Optional[str]) -> Optional[date]:
    if not raw_dt:
        return None
    cleaned = str(raw_dt).strip()[:10]
    if len(cleaned) != 10:
        return None
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        return None


def _compute_period_days(start_dt: Optional[str], end_dt: Optional[str]) -> Optional[int]:
    d_start = _parse_iso_date(start_dt)
    d_end = _parse_iso_date(end_dt)
    if d_start and d_end and d_end >= d_start:
        return (d_end - d_start).days
    return None


def _extract_observations(
    companyfacts: dict,
    taxonomy: str,
    tags: List[str],
    preferred_units: List[str],
    forms_allowlist: Optional[set[str]] = None,
) -> List[FactObservation]:
    taxonomy_facts = (companyfacts or {}).get("facts", {}).get(taxonomy, {})
    obs_list: List[FactObservation] = []

    for tag in tags:
        tag_obj = taxonomy_facts.get(tag)
        if not isinstance(tag_obj, dict):
            continue
        units_map = tag_obj.get("units", {})
        for unit in preferred_units:
            records = units_map.get(unit)
            if not isinstance(records, list):
                continue
            for rec in records:
                if not isinstance(rec, dict):
                    continue
                val = rec.get("val")
                start_dt = str(rec.get("start") or "").strip() or None
                end_dt = str(rec.get("end") or "").strip()
                filed_dt = str(rec.get("filed") or "").strip()
                form = str(rec.get("form") or "").strip().upper()
                if val is None or not end_dt:
                    continue
                if forms_allowlist and form not in forms_allowlist:
                    continue
                try:
                    fval = float(val)
                except (TypeError, ValueError):
                    continue
                obs_list.append(
                    FactObservation(
                        value=fval,
                        end_date=end_dt,
                        filed_date=filed_dt,
                        form=form,
                        unit=unit,
                        tag=f"{taxonomy}:{tag}",
                        start_date=start_dt,
                        period_days=_compute_period_days(start_dt, end_dt),
                    )
                )
        if obs_list:
            break

    obs_list.sort(key=lambda o: (o.end_date, o.filed_date), reverse=True)
    return obs_list


def _select_best_ocf(
    ocf_obs: List[FactObservation],
    warnings: List[str],
) -> Optional[FactObservation]:
    if not ocf_obs:
        warnings.append("Operating cash flow not found in standard us-gaap XBRL tags.")
        return None

    # Prefer standalone quarterly flow periods (~60 to 105 days) over YTD/annual cumulative spans.
    quarterly_obs = [
        o for o in ocf_obs
        if o.period_days is not None and 60 <= o.period_days <= 105
    ]
    if quarterly_obs:
        return quarterly_obs[0]

    fallback = ocf_obs[0]
    if fallback.period_days is not None:
        warnings.append(
            f"Standalone quarterly OCF (~90d) not found; using {fallback.period_days}-day period ({fallback.start_date} to {fallback.end_date}) as fallback."
        )
    else:
        warnings.append(
            f"OCF period duration unavailable for {fallback.end_date}; verify whether value is quarterly or cumulative."
        )
    return fallback


def extract_company_facts(companyfacts: Optional[dict]) -> CompanyFinancialFacts:
    warnings: List[str] = []
    if not isinstance(companyfacts, dict) or not companyfacts.get("facts"):
        return CompanyFinancialFacts(
            warnings=["XBRL companyfacts unavailable or empty; financial metrics marked as unavailable."]
        )

    cash_tags = [
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        "CashAndCashEquivalentsAtCarryingValueIncludingDisposedGroup",
    ]
    cash_obs = _extract_observations(companyfacts, "us-gaap", cash_tags, ["USD"], STANDARD_FORMS)
    cash_latest = cash_obs[0] if cash_obs else None
    if not cash_latest:
        warnings.append("Cash and cash equivalents not found in standard us-gaap XBRL tags.")

    ocf_obs = _extract_observations(
        companyfacts,
        "us-gaap",
        ["NetCashProvidedByUsedInOperatingActivities"],
        ["USD"],
        STANDARD_FORMS,
    )
    ocf_selected = _select_best_ocf(ocf_obs, warnings)

    liab_obs = _extract_observations(
        companyfacts, "us-gaap", ["LiabilitiesCurrent"], ["USD"], STANDARD_FORMS
    )
    debt_obs = _extract_observations(
        companyfacts,
        "us-gaap",
        ["LongTermDebtNoncurrent", "LongTermDebt"],
        ["USD"],
        STANDARD_FORMS,
    )

    dei_shares = _extract_observations(
        companyfacts, "dei", ["EntityCommonStockSharesOutstanding"], ["shares"], STANDARD_FORMS
    )
    gaap_shares = _extract_observations(
        companyfacts, "us-gaap", ["CommonStockSharesOutstanding"], ["shares"], STANDARD_FORMS
    )
    share_obs = dei_shares or gaap_shares
    by_end_date: Dict[str, FactObservation] = {}
    for s in share_obs:
        if s.end_date not in by_end_date:
            by_end_date[s.end_date] = s
    unique_shares = sorted(by_end_date.values(), key=lambda o: o.end_date, reverse=True)

    shares_curr = unique_shares[0] if len(unique_shares) >= 1 else None
    shares_prior = None
    if shares_curr and len(unique_shares) >= 2:
        curr_year = (
            int(shares_curr.end_date[:4])
            if len(shares_curr.end_date) >= 4 and shares_curr.end_date[:4].isdigit()
            else None
        )
        for cand in unique_shares[1:]:
            cand_year = (
                int(cand.end_date[:4])
                if len(cand.end_date) >= 4 and cand.end_date[:4].isdigit()
                else None
            )
            if curr_year and cand_year and (curr_year - cand_year) >= 1:
                shares_prior = cand
                break
        if shares_prior is None:
            shares_prior = unique_shares[1]

    if not shares_curr:
        warnings.append("Common shares outstanding not found in XBRL facts.")

    return CompanyFinancialFacts(
        cash_and_equivalents=cash_latest,
        operating_cash_flow_quarterly=ocf_selected,
        shares_outstanding_current=shares_curr,
        shares_outstanding_prior_yoy=shares_prior,
        current_liabilities=liab_obs[0] if liab_obs else None,
        long_term_debt=debt_obs[0] if debt_obs else None,
        warnings=warnings,
    )
