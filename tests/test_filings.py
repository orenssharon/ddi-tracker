from src.filings_parser import classify_filing_text

def test_terminated_atm_not_treated_as_active():
    text = "On November 10, 2026, the company terminated its equity distribution agreement and no longer sells shares under the ATM program."
    sigs = classify_filing_text(text=text, form="8-K", filing_date="2026-11-12", accession_number="0000-26-0001", source_url="https://www.sec.gov/test-8k", ticker="NVAX")
    atm_sigs = [s for s in sigs if s.signal_type == "atm_program"]
    assert len(atm_sigs) == 1
    assert atm_sigs[0].status == "terminated"
    assert atm_sigs[0].is_actionable_signal is False
