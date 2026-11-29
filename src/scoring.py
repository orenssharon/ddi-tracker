"""Transparent, explainable, versioned Dilution Risk Scoring Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional

from src.filings_parser import DetectedSignal
from src.financial_analysis import FinancialAnalysisResult

SCORING_VERSION = "1.0.0"

BASE_MAX_POINTS: Dict[str, float] = {
    "shelf_registration": 18.0,
    "prospectus_supplement_424b5": 28.0,
    "atm_program": 25.0,
    "securities_purchase_agreement": 15.0,
    "equity_line_of_credit": 16.0,
    "convertible_securities": 14.0,
    "going_concern": 15.0,
    "share_issuance_notice": 10.0,
    "cash_runway_lt_6m": 15.0,
    "cash_runway_lt_12m": 8.0,
    "share_growth_gt_5pct": 12.0,
}

CATEGORY_CAP_GROUPS: Dict[str, tuple[List[str], float]] = {
    "offering_and_shelf_group": (
        ["shelf_registration", "prospectus_supplement_424b5", "atm_program", "securities_purchase_agreement", "equity_line_of_credit"],
        45.0,
    ),
    "runway_group": (
        ["cash_runway_lt_6m", "cash_runway_lt_12m"],
        15.0,
    ),
}

MAX_TOTAL_SCORE = 100.0


@dataclass
class ScoreContribution:
    factor_key: str
    label: str
    raw_points: float
    recency_weight: float
    weighted_points: float
    filing_date: Optional[str]
    age_days: Optional[int]
    source_url: Optional[str]
    explanation: str

    def to_dict(self) -> dict:
        return {
            "factor_key": self.factor_key,
            "label": self.label,
            "raw_points": round(self.raw_points, 2),
            "recency_weight": self.recency_weight,
            "weighted_points": round(self.weighted_points, 2),
            "filing_date": self.filing_date,
            "age_days": self.age_days,
            "source_url": self.source_url,
            "explanation": self.explanation,
        }


@dataclass
class ScoringResult:
    score: int
    risk_category: str
    scoring_version: str
    contributions: List[ScoreContribution] = field(default_factory=list)
    suppressed_or_capped_notes: List[str] = field(default_factory=list)
    summary_explanation: str = ""

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "risk_category": self.risk_category,
            "scoring_version": self.scoring_version,
            "contributions": [c.to_dict() for c in self.contributions],
            "suppressed_or_capped_notes": self.suppressed_or_capped_notes,
            "summary_explanation": self.summary_explanation,
        }


def recency_weight_for_age_days(age_days: Optional[int]) -> float:
    if age_days is None:
        return 0.75
    if age_days <= 7:
        return 1.00
    if age_days <= 30:
        return 0.75
    if age_days <= 90:
        return 0.40
    if age_days <= 180:
        return 0.20
    return 0.00


def compute_age_days(filing_date_str: Optional[str], as_of_date: date) -> Optional[int]:
    if not filing_date_str:
        return None
    try:
        f_dt = datetime.strptime(filing_date_str[:10], "%Y-%m-%d").date()
        return max(0, (as_of_date - f_dt).days)
    except ValueError:
        return None


def categorize_score(score: int) -> str:
    if score >= 75:
        return "High"
    if score >= 50:
        return "Elevated"
    if score >= 25:
        return "Watch"
    return "Low"


def score_company(
    signals: List[DetectedSignal],
    financials: FinancialAnalysisResult,
    as_of_date: date,
) -> ScoringResult:
    contributions: List[ScoreContribution] = []
    notes: List[str] = []

    deduped_by_key: Dict[tuple[str, str], DetectedSignal] = {}
    for sig in signals:
        if not sig.is_actionable_signal:
            notes.append(f"Excluded non-actionable {sig.signal_label} ({sig.status}) from {sig.filing_date}: {sig.rationale}")
            continue
        key = (sig.signal_type, sig.accession_number or sig.filing_date)
        existing = deduped_by_key.get(key)
        if existing is None or sig.confidence > existing.confidence:
            deduped_by_key[key] = sig

    for sig in deduped_by_key.values():
        base_pts = BASE_MAX_POINTS.get(sig.signal_type)
        if base_pts is None:
            continue
        age_days = compute_age_days(sig.filing_date, as_of_date)
        r_weight = recency_weight_for_age_days(age_days)
        if r_weight <= 0.0:
            notes.append(f"Signal {sig.signal_label} from {sig.filing_date} exceeded 180-day window (0% weight).")
            continue

        ev_multiplier = max(0.65, min(1.0, sig.confidence))
        weighted = base_pts * r_weight * ev_multiplier
        contributions.append(
            ScoreContribution(
                factor_key=sig.signal_type,
                label=f"{sig.signal_label} [{sig.status}]",
                raw_points=base_pts,
                recency_weight=r_weight,
                weighted_points=weighted,
                filing_date=sig.filing_date,
                age_days=age_days,
                source_url=sig.source_url,
                explanation=(
                    f"{sig.rationale} Base={base_pts:.0f} pts, age={age_days}d (weight {int(r_weight*100)}%), "
                    f"confidence={sig.confidence:.2f} -> +{weighted:.1f} pts."
                ),
            )
        )

    runway = financials.cash_runway_months
    runway_as_of = financials.metrics_as_of_date
    runway_age = compute_age_days(runway_as_of, as_of_date)
    runway_weight = recency_weight_for_age_days(runway_age) if runway_age is not None else 0.75
    if runway_weight <= 0.0:
        runway_weight = 0.20

    if runway is not None and runway < 6.0:
        pts = BASE_MAX_POINTS["cash_runway_lt_6m"] * runway_weight
        contributions.append(
            ScoreContribution(
                factor_key="cash_runway_lt_6m",
                label="Cash Runway < 6 Months",
                raw_points=BASE_MAX_POINTS["cash_runway_lt_6m"],
                recency_weight=runway_weight,
                weighted_points=pts,
                filing_date=runway_as_of,
                age_days=runway_age,
                source_url=None,
                explanation=f"Estimated cash runway is {runway:.1f} months (<6m threshold), weighted at {int(runway_weight*100)}% -> +{pts:.1f} pts.",
            )
        )
    elif runway is not None and runway < 12.0:
        pts = BASE_MAX_POINTS["cash_runway_lt_12m"] * runway_weight
        contributions.append(
            ScoreContribution(
                factor_key="cash_runway_lt_12m",
                label="Cash Runway < 12 Months",
                raw_points=BASE_MAX_POINTS["cash_runway_lt_12m"],
                recency_weight=runway_weight,
                weighted_points=pts,
                filing_date=runway_as_of,
                age_days=runway_age,
                source_url=None,
                explanation=f"Estimated cash runway is {runway:.1f} months (<12m threshold), weighted at {int(runway_weight*100)}% -> +{pts:.1f} pts.",
            )
        )

    yoy = financials.share_growth_yoy_pct
    if yoy is not None and yoy > 5.0:
        pts = BASE_MAX_POINTS["share_growth_gt_5pct"] * runway_weight
        contributions.append(
            ScoreContribution(
                factor_key="share_growth_gt_5pct",
                label="YoY Share Count Growth > 5%",
                raw_points=BASE_MAX_POINTS["share_growth_gt_5pct"],
                recency_weight=runway_weight,
                weighted_points=pts,
                filing_date=runway_as_of,
                age_days=runway_age,
                source_url=None,
                explanation=f"Reported share count rose {yoy:.1f}% YoY (>5% threshold); weighted at {int(runway_weight*100)}% -> +{pts:.1f} pts.",
            )
        )

    for group_name, (keys, cap) in CATEGORY_CAP_GROUPS.items():
        group_items = [c for c in contributions if c.factor_key in keys]
        group_sum = sum(c.weighted_points for c in group_items)
        if group_sum > cap:
            scale = cap / group_sum
            for c in group_items:
                c.weighted_points *= scale
            notes.append(f"Capped {group_name} from {group_sum:.1f} to {cap:.1f} pts to prevent overlap inflation.")

    total = sum(c.weighted_points for c in contributions)
    if total > MAX_TOTAL_SCORE:
        notes.append(f"Capped total score from {total:.1f} to {MAX_TOTAL_SCORE:.0f}.")
        total = MAX_TOTAL_SCORE

    final_score = int(round(total))
    category = categorize_score(final_score)

    contributions.sort(key=lambda c: c.weighted_points, reverse=True)
    if contributions:
        top_labels = ", ".join(f"{c.label} (+{c.weighted_points:.1f})" for c in contributions[:3])
        summary = f"Score {final_score}/100 ({category}) driven primarily by: {top_labels}."
    else:
        summary = f"Score {final_score}/100 ({category}): no recent actionable dilution signals or liquidity thresholds triggered."

    return ScoringResult(
        score=final_score,
        risk_category=category,
        scoring_version=SCORING_VERSION,
        contributions=contributions,
        suppressed_or_capped_notes=notes,
        summary_explanation=summary,
    )
