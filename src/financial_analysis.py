"""Financial analysis engine for cash runway, share count growth, and financing pressure."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from src.facts import CompanyFinancialFacts
from src.filings_parser import DetectedSignal


@dataclass
class FinancialAnalysisResult:
    cash_available: Optional[float]
    quarterly_operating_cash_flow: Optional[float]
    monthly_cash_burn: Optional[float]
    cash_runway_months: Optional[float]
    shares_current: Optional[float]
    shares_prior: Optional[float]
    share_growth_yoy_pct: Optional[float]
    financing_pressure_level: str
    limitations: List[str] = field(default_factory=list)
    metrics_as_of_date: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "cash_available": self.cash_available,
            "quarterly_operating_cash_flow": self.quarterly_operating_cash_flow,
            "monthly_cash_burn": round(self.monthly_cash_burn, 2) if self.monthly_cash_burn is not None else None,
            "cash_runway_months": round(self.cash_runway_months, 1) if self.cash_runway_months is not None else None,
            "shares_current": self.shares_current,
            "shares_prior": self.shares_prior,
            "share_growth_yoy_pct": round(self.share_growth_yoy_pct, 2) if self.share_growth_yoy_pct is not None else None,
            "financing_pressure_level": self.financing_pressure_level,
            "limitations": self.limitations,
            "metrics_as_of_date": self.metrics_as_of_date,
        }


STANDARD_LIMITATIONS = [
    "Cash runway uses quarterly operating cash flow / 3 as an initial proxy; seasonal cash flows may distort burn.",
    "Restricted cash, debt maturities, asset sales, and new credit facilities are not fully modeled in base XBRL ratios.",
    "Missing or issuer-specific XBRL tags may leave metrics unavailable rather than estimated.",
    "Share count YoY changes do not automatically separate stock splits, reverse splits, buybacks, M&A, or warrant/note conversions.",
]


def analyze_financials(
    facts: CompanyFinancialFacts,
    signals: List[DetectedSignal],
    split_or_corporate_action_flag: bool = False,
) -> FinancialAnalysisResult:
    limitations = list(STANDARD_LIMITATIONS)
    if facts.warnings:
        limitations.extend(facts.warnings)

    cash_val = facts.cash_and_equivalents.value if facts.cash_and_equivalents else None
    ocf_val = facts.operating_cash_flow_quarterly.value if facts.operating_cash_flow_quarterly else None

    as_of_candidates = [
        obs.end_date
        for obs in [facts.cash_and_equivalents, facts.operating_cash_flow_quarterly, facts.shares_outstanding_current]
        if obs is not None and obs.end_date
    ]
    metrics_as_of = max(as_of_candidates) if as_of_candidates else None

    monthly_burn: Optional[float] = None
    runway_months: Optional[float] = None

    if ocf_val is not None:
        if ocf_val < 0:
            monthly_burn = abs(ocf_val) / 3.0
            if cash_val is not None and cash_val >= 0 and monthly_burn > 0:
                runway_months = cash_val / monthly_burn
            else:
                limitations.append("Available cash missing; cash runway cannot be computed.")
        else:
            limitations.append("Latest operating cash flow is non-negative (zero or cash inflow); cash burn runway is not applicable.")
    else:
        limitations.append("Operating cash flow unavailable; monthly burn and cash runway are not estimated.")

    shares_curr = facts.shares_outstanding_current.value if facts.shares_outstanding_current else None
    shares_prior = facts.shares_outstanding_prior_yoy.value if facts.shares_outstanding_prior_yoy else None
    yoy_pct: Optional[float] = None

    if shares_curr is not None and shares_prior is not None and shares_prior > 0:
        yoy_pct = ((shares_curr - shares_prior) / shares_prior) * 100.0
        if split_or_corporate_action_flag or abs(yoy_pct) > 150.0:
            limitations.append("Large or flagged share count delta detected; verify potential stock split, reverse split, or M&A before treating as organic dilution.")
    else:
        limitations.append("Comparable prior-year share count unavailable for YoY share growth calculation.")

    actionable_signals = [s for s in signals if s.is_actionable_signal]
    has_going_concern = any(s.signal_type == "going_concern" and s.is_actionable_signal for s in signals)

    if has_going_concern or (runway_months is not None and runway_months < 6.0):
        pressure = "High"
    elif (runway_months is not None and runway_months < 12.0) or len(actionable_signals) >= 2:
        pressure = "Elevated"
    elif len(actionable_signals) == 1 or (yoy_pct is not None and yoy_pct > 5.0):
        pressure = "Moderate"
    elif cash_val is None and ocf_val is None and not actionable_signals:
        pressure = "Unavailable"
    else:
        pressure = "Low"

    return FinancialAnalysisResult(
        cash_available=cash_val,
        quarterly_operating_cash_flow=ocf_val,
        monthly_cash_burn=monthly_burn,
        cash_runway_months=runway_months,
        shares_current=shares_curr,
        shares_prior=shares_prior,
        share_growth_yoy_pct=yoy_pct,
        financing_pressure_level=pressure,
        limitations=limitations,
        metrics_as_of_date=metrics_as_of,
    )
