"""Filing extraction and context-aware dilution signal classifier."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

MONITORED_FORMS = {"S-3", "F-3", "S-1", "424B5", "8-K", "10-Q", "10-K", "EFFECT"}

SIGNAL_TYPE_LABELS = {
    "shelf_registration": "Shelf Registration (S-3 / F-3)",
    "prospectus_supplement_424b5": "Prospectus Supplement (424B5)",
    "atm_program": "ATM Offering / Equity Distribution",
    "securities_purchase_agreement": "Securities Purchase / PIPE / Direct Offering",
    "equity_line_of_credit": "Equity Line of Credit (ELOC)",
    "convertible_securities": "Convertible Notes / Preferred Stock",
    "going_concern": "Going Concern Disclosure",
    "share_issuance_notice": "Share Issuance / Dilution Notice",
}


@dataclass
class DetectedSignal:
    signal_id: str
    signal_type: str
    signal_label: str
    status: str  # active | proposed | announced | completed | terminated | historical | unclear
    is_actionable_signal: bool
    confidence: float
    form: str
    filing_date: str
    accession_number: str
    source_url: str
    matched_terms: List[str] = field(default_factory=list)
    context_excerpt: str = ""
    rationale: str = ""

    def to_dict(self) -> dict:
        return {
            "signal_id": self.signal_id,
            "signal_type": self.signal_type,
            "signal_label": self.signal_label,
            "status": self.status,
            "is_actionable_signal": self.is_actionable_signal,
            "confidence": round(self.confidence, 2),
            "form": self.form,
            "filing_date": self.filing_date,
            "accession_number": self.accession_number,
            "source_url": self.source_url,
            "matched_terms": self.matched_terms,
            "context_excerpt": self.context_excerpt,
            "rationale": self.rationale,
        }


def extract_recent_filings_from_submissions(
    submissions_json: dict,
    cik: str,
    ticker: str,
    forms: Optional[set[str]] = None,
    max_filings: int = 25,
) -> List[dict]:
    allowed = forms or MONITORED_FORMS
    recent = (submissions_json or {}).get("filings", {}).get("recent", {})
    accession_list = recent.get("accessionNumber", [])
    filing_date_list = recent.get("filingDate", [])
    form_list = recent.get("form", [])
    primary_doc_list = recent.get("primaryDocument", [])
    primary_desc_list = recent.get("primaryDocDescription", [])
    items_list = recent.get("items", [])

    extracted: List[dict] = []
    count = min(len(accession_list), len(filing_date_list), len(form_list))

    for i in range(count):
        form = str(form_list[i] or "").strip().upper()
        if form not in allowed:
            continue
        acc = str(accession_list[i] or "").strip()
        fdate = str(filing_date_list[i] or "").strip()
        pdoc = str(primary_doc_list[i] or "").strip()
        pdesc = str(primary_desc_list[i] or "").strip() if i < len(primary_desc_list) else ""
        items_val = items_list[i] if i < len(items_list) else ""
        items_str = ", ".join(str(x) for x in items_val) if isinstance(items_val, list) else str(items_val or "")

        acc_no_hyphens = acc.replace("-", "")
        cik_int = str(int("".join(ch for ch in str(cik) if ch.isdigit())))
        url = (
            f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_no_hyphens}/{pdoc}"
            if acc and pdoc
            else f"https://www.sec.gov/edgar/browse/?CIK={cik_int}"
        )

        extracted.append({
            "ticker": ticker,
            "cik": cik,
            "accession_number": acc,
            "filing_date": fdate,
            "form": form,
            "primary_document": pdoc,
            "primary_doc_description": pdesc,
            "items": items_str,
            "source_url": url,
        })
        if len(extracted) >= max_filings:
            break

    return extracted


def _clean_text(raw: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", no_tags).strip()


def _extract_excerpt(text: str, match_span: tuple[int, int], radius: int = 140) -> str:
    start = max(0, match_span[0] - radius)
    end = min(len(text), match_span[1] + radius)
    snippet = text[start:end].strip()
    if start > 0:
        snippet = "..." + snippet
    if end < len(text):
        snippet = snippet + "..."
    return snippet


def _classify_status(window_lower: str, form: str) -> tuple[str, bool, float, str]:
    terminated_patterns = [
        r"terminat(ed|ion of)",
        r"no longer (active|in effect)",
        r"suspend(ed|ion of)",
        r"withdr(awn|awal)",
        r"cancelled|canceled",
    ]
    completed_patterns = [
        r"complet(ed|ion of) (the )?(offering|issuance|sale)",
        r"closed (the )?(offering|private placement|registered direct)",
        r"sold all .{0,40} shares",
        r"full amount .{0,40} issued",
    ]
    historical_patterns = [
        r"previously (entered|sold|issued|completed|terminated)",
        r"in (2019|2020|2021|2022|2023|2024)",
        r"historically",
        r"prior period",
    ]
    proposed_patterns = [
        r"(propose|proposed|may from time to time|intend to|subject to market conditions|shelf registration)",
        r"register(ing|ed) .{0,40} from time to time",
    ]
    announced_or_active_patterns = [
        r"entered into .{0,60}(sales agreement|equity distribution agreement|at-the-market|securities purchase agreement)",
        r"pursuant to .{0,60}(prospectus supplement|at-the-market|atm)",
        r"up to \$[0-9,.]+\s*(million|m)",
        r"committed to purchase",
    ]

    for pat in terminated_patterns:
        if re.search(pat, window_lower):
            return ("terminated", False, 0.85, "Context indicates agreement/program was terminated or suspended.")

    for pat in completed_patterns:
        if re.search(pat, window_lower):
            return ("completed", False, 0.85, "Context indicates offering/issuance has already completed/closed.")

    for pat in announced_or_active_patterns:
        if re.search(pat, window_lower):
            return ("active" if form == "424B5" else "announced", True, 0.90, "Context indicates an active or newly entered financing/offering agreement.")

    for pat in proposed_patterns:
        if re.search(pat, window_lower):
            return ("proposed", True, 0.72, "Context indicates shelf capacity or proposed/potential offering (not yet an executed sale).")

    for pat in historical_patterns:
        if re.search(pat, window_lower):
            return ("historical", False, 0.65, "Context appears historical rather than a current offering commitment.")

    return ("unclear", True, 0.55, "Financing keyword detected; context is ambiguous and requires manual filing review.")


def classify_filing_text(
    text: str,
    form: str,
    filing_date: str,
    accession_number: str,
    source_url: str,
    ticker: str = "",
) -> List[DetectedSignal]:
    clean = _clean_text(text)
    if not clean:
        return []

    form_upper = form.upper()
    signals: List[DetectedSignal] = []

    rule_specs = [
        ("atm_program", [r"at-the-market", r"atm", r"equity distribution agreement", r"sales agreement"]),
        ("securities_purchase_agreement", [r"securities purchase agreement", r"registered direct offering", r"private placement"]),
        ("equity_line_of_credit", [r"equity line of credit", r"standby equity purchase"]),
        ("convertible_securities", [r"convertible notes?", r"convertible preferred stock", r"pre-funded warrants?"]),
        ("going_concern", [r"going concern", r"substantial doubt about .{0,50} ability to continue as a going concern"]),
        ("share_issuance_notice", [r"issuance of .{0,40} shares", r"additional shares of common stock", r"dilutive"]),
    ]

    if form_upper in {"S-3", "F-3"}:
        m = re.search(r"(shelf|form s-3|form f-3|from time to time)", clean, flags=re.IGNORECASE)
        span = m.span() if m else (0, min(80, len(clean)))
        matched = [m.group(0)] if m else [f"Form {form_upper}"]
        status, actionable, conf, reason = _classify_status(clean.lower(), form_upper)
        if status in ("historical", "terminated", "completed"):
            actionable = False
        else:
            status = "proposed"
            actionable = True
            conf = max(conf, 0.78)
            reason = f"{form_upper} shelf registration establishes capacity to issue securities; does not confirm an immediate sale."

        signals.append(
            DetectedSignal(
                signal_id=f"{ticker or 'UNK'}:{accession_number}:shelf_registration",
                signal_type="shelf_registration",
                signal_label=SIGNAL_TYPE_LABELS["shelf_registration"],
                status=status,
                is_actionable_signal=actionable,
                confidence=conf,
                form=form_upper,
                filing_date=filing_date,
                accession_number=accession_number,
                source_url=source_url,
                matched_terms=matched,
                context_excerpt=_extract_excerpt(clean, span),
                rationale=reason,
            )
        )

    if form_upper == "424B5":
        signals.append(
            DetectedSignal(
                signal_id=f"{ticker or 'UNK'}:{accession_number}:prospectus_supplement_424b5",
                signal_type="prospectus_supplement_424b5",
                signal_label=SIGNAL_TYPE_LABELS["prospectus_supplement_424b5"],
                status="active",
                is_actionable_signal=True,
                confidence=0.90,
                form=form_upper,
                filing_date=filing_date,
                accession_number=accession_number,
                source_url=source_url,
                matched_terms=["424B5 Prospectus Supplement"],
                context_excerpt=_extract_excerpt(clean, (0, min(120, len(clean)))),
                rationale="424B5 filing indicates a prospectus supplement tied to a specific offering or ATM takedown.",
            )
        )

    for sig_type, patterns in rule_specs:
        matched_terms: List[str] = []
        first_span: Optional[tuple[int, int]] = None
        for pat in patterns:
            match = re.search(pat, clean, flags=re.IGNORECASE)
            if match:
                matched_terms.append(match.group(0))
                if first_span is None:
                    first_span = match.span()

        if matched_terms and first_span is not None:
            excerpt = _extract_excerpt(clean, first_span, radius=160)
            status, actionable, conf, reason = _classify_status(excerpt.lower(), form_upper)
            signals.append(
                DetectedSignal(
                    signal_id=f"{ticker or 'UNK'}:{accession_number}:{sig_type}",
                    signal_type=sig_type,
                    signal_label=SIGNAL_TYPE_LABELS[sig_type],
                    status=status,
                    is_actionable_signal=actionable,
                    confidence=conf,
                    form=form_upper,
                    filing_date=filing_date,
                    accession_number=accession_number,
                    source_url=source_url,
                    matched_terms=matched_terms,
                    context_excerpt=excerpt,
                    rationale=reason,
                )
            )

    return signals

def extract_offering_amount_usd(text: str) -> Optional[float]:
    """Extract the largest stated USD offering/shelf/ATM dollar amount from filing text."""
    if not text:
        return None
    clean = re.sub(r"<[^>]+>", " ", text)
    clean = re.sub(r"&[#a-zA-Z0-9]+;", " ", clean)
    clean = re.sub(r"\s+", " ", clean)

    pattern = re.compile(
        r"(?:up\s+to\s+|aggregate\s+(?:offering\s+)?price\s+of\s+(?:up\s+to\s+)?|maximum\s+aggregate\s+offering\s+price\s+of\s+)?"
        r"\$\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?)\s*(billion|million|thousand)?",
        re.IGNORECASE,
    )
    multipliers = {
        "billion": 1_000_000_000.0,
        "million": 1_000_000.0,
        "thousand": 1_000.0,
    }
    candidates = []
    for match in pattern.finditer(clean):
        raw_num = match.group(1).replace(",", "")
        unit = (match.group(2) or "").lower()
        try:
            val = float(raw_num) * multipliers.get(unit, 1.0)
        except ValueError:
            continue
        if 250_000.0 <= val <= 50_000_000_000.0:
            candidates.append(val)

    return max(candidates) if candidates else None
