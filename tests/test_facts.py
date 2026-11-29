from src.facts import extract_company_facts
from src.financial_analysis import analyze_financials

def test_missing_facts_do_not_fabricate_runway():
    facts = extract_company_facts({})
    assert facts.cash_and_equivalents is None
    fin = analyze_financials(facts, [])
    assert fin.cash_runway_months is None

def test_cash_runway_calculation():
    sample_facts = {
        "facts": {
            "us-gaap": {
                "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-10", "form": "10-Q", "val": 90_000_000}]}},
                "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-10", "form": "10-Q", "val": -45_000_000}]}},
            },
            "dei": {
                "EntityCommonStockSharesOutstanding": {"units": {"shares": [
                    {"end": "2026-09-30", "filed": "2026-11-10", "form": "10-Q", "val": 120_000_000},
                    {"end": "2025-09-30", "filed": "2025-11-10", "form": "10-Q", "val": 100_000_000},
                ]}}
            },
        }
    }
    facts = extract_company_facts(sample_facts)
    fin = analyze_financials(facts, [])
    assert fin.monthly_cash_burn == 15_000_000.0
    assert fin.cash_runway_months == 6.0
    assert fin.share_growth_yoy_pct == 20.0
