"""SEC EDGAR HTTP client with rate limiting, retries, and validation."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Optional
import requests

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik10}.json"
SEC_COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json"
SEC_ARCHIVES_BASE = "https://www.sec.gov/Archives/edgar/data"


@dataclass
class SecFetchResult:
    ok: bool
    status_code: Optional[int]
    data: Any
    error: Optional[str] = None
    source_url: Optional[str] = None


class SecEdgarClient:
    """Respectful SEC EDGAR client requiring a descriptive User-Agent email."""

    def __init__(
        self,
        user_agent: str,
        min_interval_sec: float = 0.15,
        max_retries: int = 3,
        backoff_base_sec: float = 1.0,
        timeout_sec: int = 20,
        session: Optional[requests.Session] = None,
    ) -> None:
        if not user_agent or "@" not in user_agent:
            raise ValueError(
                "SEC EDGAR requires a descriptive User-Agent containing a contact email, "
                "e.g. 'DilutionDangerIndex/1.0 (contact@example.com)'."
            )
        self.user_agent = user_agent
        self.min_interval_sec = max(0.11, min_interval_sec)
        self.max_retries = max(1, max_retries)
        self.backoff_base_sec = backoff_base_sec
        self.timeout_sec = timeout_sec
        self._last_request_ts = 0.0
        self.session = session or requests.Session()
        self.session.headers.update({
            "User-Agent": self.user_agent,
            "Accept-Encoding": "gzip, deflate",
        })

    @staticmethod
    def normalize_cik(cik: str | int) -> str:
        digits = "".join(ch for ch in str(cik) if ch.isdigit())
        if not digits:
            raise ValueError(f"Invalid CIK: {cik!r}")
        return digits.zfill(10)

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.min_interval_sec:
            time.sleep(self.min_interval_sec - elapsed)
        self._last_request_ts = time.monotonic()

    def get_json(self, url: str) -> SecFetchResult:
        last_error = None
        last_status = None

        for attempt in range(1, self.max_retries + 1):
            self._throttle()
            try:
                resp = self.session.get(url, timeout=self.timeout_sec)
                last_status = resp.status_code

                if resp.status_code == 200:
                    try:
                        payload = resp.json()
                        return SecFetchResult(ok=True, status_code=200, data=payload, source_url=url)
                    except (json.JSONDecodeError, ValueError) as exc:
                        last_error = f"Malformed JSON from {url}: {exc}"
                        break

                if resp.status_code == 429:
                    retry_after = resp.headers.get("Retry-After")
                    sleep_for = float(retry_after) if retry_after and retry_after.isdigit() else self.backoff_base_sec * (2 ** attempt)
                    last_error = f"HTTP 429 rate limit on {url} (attempt {attempt}/{self.max_retries})"
                    time.sleep(min(sleep_for, 10.0))
                    continue

                if 500 <= resp.status_code < 600:
                    last_error = f"HTTP {resp.status_code} transient server error on {url} (attempt {attempt}/{self.max_retries})"
                    time.sleep(self.backoff_base_sec * (2 ** (attempt - 1)))
                    continue

                last_error = f"HTTP {resp.status_code} non-retriable error on {url}"
                break

            except requests.RequestException as exc:
                last_error = f"Network error on {url} (attempt {attempt}/{self.max_retries}): {exc}"
                time.sleep(self.backoff_base_sec * (2 ** (attempt - 1)))

        return SecFetchResult(ok=False, status_code=last_status, data=None, error=last_error or f"Failed to fetch {url}", source_url=url)

    def get_text(self, url: str) -> SecFetchResult:
        last_error = None
        last_status = None

        for attempt in range(1, self.max_retries + 1):
            self._throttle()
            try:
                resp = self.session.get(url, timeout=self.timeout_sec)
                last_status = resp.status_code

                if resp.status_code == 200:
                    return SecFetchResult(ok=True, status_code=200, data=resp.text, source_url=url)

                if resp.status_code == 429 or (500 <= resp.status_code < 600):
                    last_error = f"HTTP {resp.status_code} on {url} (attempt {attempt}/{self.max_retries})"
                    time.sleep(self.backoff_base_sec * (2 ** (attempt - 1)))
                    continue

                last_error = f"HTTP {resp.status_code} on {url}"
                break
            except requests.RequestException as exc:
                last_error = f"Network error on {url}: {exc}"
                time.sleep(self.backoff_base_sec * (2 ** (attempt - 1)))

        return SecFetchResult(ok=False, status_code=last_status, data=None, error=last_error or f"Failed to fetch {url}", source_url=url)

    def fetch_company_tickers(self) -> SecFetchResult:
        return self.get_json(SEC_TICKERS_URL)

    def fetch_submissions(self, cik: str | int) -> SecFetchResult:
        return self.get_json(SEC_SUBMISSIONS_URL.format(cik10=self.normalize_cik(cik)))

    def fetch_company_facts(self, cik: str | int) -> SecFetchResult:
        return self.get_json(SEC_COMPANYFACTS_URL.format(cik10=self.normalize_cik(cik)))

    @staticmethod
    def build_filing_url(cik: str | int, accession_number: str, primary_document: str) -> str:
        cik_int = str(int("".join(ch for ch in str(cik) if ch.isdigit())))
        acc_no_hyphens = accession_number.replace("-", "")
        doc = primary_document.lstrip("/")
        return f"{SEC_ARCHIVES_BASE}/{cik_int}/{acc_no_hyphens}/{doc}"
