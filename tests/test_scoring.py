from datetime import date
from src.filings_parser import DetectedSignal
from src.financial_analysis import FinancialAnalysisResult
from src.scoring import recency_weight_for_age_days, score_company

def test_recency_weights():
    assert recency_weight_for_age_days(0) == 1.00
    assert recency_weight_for_age_days(7) == 1.00
    assert recency_weight_for_age_days(15) == 0.75
    assert recency_weight_for_age_days(45) == 0.40
    assert recency_weight_for_age_days(120) == 0.20
    assert recency_weight_for_age_days(200) == 0.00

def test_score_explanation_and_shelf_vs_offering():
    as_of = date(2026, 11, 29)
    shelf_only = [
        DetectedSignal(
            signal_id="TEST:1:shelf_registration",
            signal_type="shelf_registration",
            signal_label="Shelf Registration (S-3 / F-3)",
            status="proposed",
            is_actionable_signal=True,
            confidence=0.80,
            form="S-3",
            filing_date="2026-11-25",
            accession_number="1",
            source_url="https://www.sec.gov/test",
            rationale="Shelf registration establishes capacity.",
        )
    ]
    fin = FinancialAnalysisResult(
        cash_available=50_000_000.0,
        quarterly_operating_cash_flow=-15_000_000.0,
        monthly_cash_burn=5_000_000.0,
        cash_runway_months=10.0,
        shares_current=110_000_000.0,
        shares_prior=100_000_000.0,
        share_growth_yoy_pct=10.0,
        financing_pressure_level="Elevated",
    )
    res = score_company(shelf_only, fin, as_of)
    assert 0 <= res.score <= 100
    assert len(res.contributions) >= 2
    assert res.summary_explanation != ""
