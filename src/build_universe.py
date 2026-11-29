"""Build and maintain a curated, non-random company universe with expansion support."""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from src.sec_client import SecEdgarClient


@dataclass
class UniverseEntry:
    ticker: str
    cik: str
    company_name: str
    sector: str
    cohort: str
    active: bool = True
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "ticker": self.ticker,
            "cik": self.cik,
            "company_name": self.company_name,
            "sector": self.sector,
            "cohort": self.cohort,
            "active": self.active,
            "notes": self.notes,
        }


def load_universe_csv(csv_path: Path, active_only: bool = True) -> List[UniverseEntry]:
    if not csv_path.exists():
        raise FileNotFoundError(f"Universe CSV not found: {csv_path}")

    entries: List[UniverseEntry] = []
    seen_ciks = set()

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ticker = (row.get("ticker") or "").strip().upper()
            raw_cik = (row.get("cik") or "").strip()
            if not ticker or not raw_cik:
                continue
            cik10 = SecEdgarClient.normalize_cik(raw_cik)
            if cik10 in seen_ciks:
                continue
            seen_ciks.add(cik10)

            active_str = (row.get("active") or "true").strip().lower()
            is_active = active_str in ("1", "true", "yes", "y")
            if active_only and not is_active:
                continue

            entries.append(
                UniverseEntry(
                    ticker=ticker,
                    cik=cik10,
                    company_name=(row.get("company_name") or ticker).strip(),
                    sector=(row.get("sector") or "Unspecified").strip(),
                    cohort=(row.get("cohort") or "curated").strip(),
                    active=is_active,
                    notes=(row.get("notes") or "").strip(),
                )
            )
    return entries


def save_universe_csv(entries: List[UniverseEntry], csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["ticker", "cik", "company_name", "sector", "cohort", "active", "notes"]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for entry in entries:
            writer.writerow({
                "ticker": entry.ticker,
                "cik": entry.cik,
                "company_name": entry.company_name,
                "sector": entry.sector,
                "cohort": entry.cohort,
                "active": "true" if entry.active else "false",
                "notes": entry.notes,
            })


def expand_universe_from_sec_tickers(
    existing: List[UniverseEntry],
    sec_tickers_payload: dict,
    target_size: int = 500,
    cohort_name: str = "sec_expanded_500",
    exclude_tickers: Optional[set[str]] = None,
) -> List[UniverseEntry]:
    """Expand a curated universe deterministically up to target_size using SEC company_tickers.json."""
    excluded = {t.upper() for t in (exclude_tickers or set())}
    result = list(existing)
    known_ciks = {e.cik for e in result}
    known_tickers = {e.ticker.upper() for e in result}

    candidates = []
    if isinstance(sec_tickers_payload, dict):
        for _, item in sec_tickers_payload.items():
            if not isinstance(item, dict):
                continue
            ticker = str(item.get("ticker", "")).strip().upper()
            title = str(item.get("title", "")).strip()
            cik_str = str(item.get("cik_str", "")).strip()
            if not ticker or not cik_str or ticker in excluded or ticker in known_tickers:
                continue
            try:
                cik10 = SecEdgarClient.normalize_cik(cik_str)
            except ValueError:
                continue
            if cik10 in known_ciks:
                continue
            candidates.append((cik10, ticker, title or ticker))

    candidates.sort(key=lambda x: x[0])

    for cik10, ticker, title in candidates:
        if len(result) >= target_size:
            break
        result.append(
            UniverseEntry(
                ticker=ticker,
                cik=cik10,
                company_name=title,
                sector="SEC Expanded",
                cohort=cohort_name,
                active=True,
                notes="Expanded deterministically from SEC company_tickers.json",
            )
        )
        known_ciks.add(cik10)
        known_tickers.add(ticker)

    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Expand DDI universe.csv deterministically to N companies.")
    parser.add_argument("--target-size", type=int, default=500, help="Target number of companies in universe.csv")
    parser.add_argument("--user-agent", type=str, default=os.environ.get("SEC_USER_AGENT", "DilutionDangerIndex/1.0 (research@smartchoicelinks.com)"))
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    csv_file = repo_root / "data" / "universe.csv"
    current = load_universe_csv(csv_file, active_only=False)
    client = SecEdgarClient(user_agent=args.user_agent)
    res = client.fetch_company_tickers()
    if not res.ok:
        raise SystemExit(f"Failed to fetch SEC tickers: {res.error}")
    expanded = expand_universe_from_sec_tickers(current, res.data, target_size=args.target_size)
    save_universe_csv(expanded, csv_file)
    print(f"Updated {csv_file} to {len(expanded)} companies.")
