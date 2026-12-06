"""Download SEC EDGAR XBRL company facts for a sample of US filers.

Follows the SEC fair-access policy: a declared User-Agent with contact
(read from ../../.sec_contact, never hard-coded) and at most 8 requests
per second. Files are cached under data/raw/ and never re-downloaded.

Usage: python code/fetch_sec.py --n 1000
"""
from __future__ import annotations

import argparse
import json
import pathlib
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
CONTACT_FILE = ROOT.parent / ".sec_contact"
MIN_INTERVAL = 1 / 8  # seconds between requests (SEC limit is 10/s)


def user_agent() -> str:
    line = CONTACT_FILE.read_text().strip()
    key, _, value = line.partition("=")
    if key != "SEC_USER_AGENT" or "@" not in value:
        raise SystemExit("Missing or malformed .sec_contact (SEC_USER_AGENT=Name email)")
    return value.strip()


_last = 0.0


def get(url: str, ua: str) -> bytes:
    global _last
    wait = MIN_INTERVAL - (time.monotonic() - _last)
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                _last = time.monotonic()
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            time.sleep(2 ** attempt)
        except urllib.error.URLError:
            time.sleep(2 ** attempt)
    raise RuntimeError(f"failed after retries: {url}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1000, help="number of filers (in SEC ticker-file order)")
    args = ap.parse_args()
    ua = user_agent()
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / "companyfacts").mkdir(exist_ok=True)

    tickers_path = RAW / "company_tickers.json"
    if not tickers_path.exists():
        tickers_path.write_bytes(get("https://www.sec.gov/files/company_tickers.json", ua))
    tickers = json.loads(tickers_path.read_text())
    seen, ciks = set(), []
    for _, row in sorted(tickers.items(), key=lambda kv: int(kv[0])):
        cik = int(row["cik_str"])
        if cik not in seen:
            seen.add(cik)
            ciks.append(cik)
        if len(ciks) >= args.n:
            break

    ok = missing = 0
    for cik in ciks:
        out = RAW / "companyfacts" / f"CIK{cik:010d}.json"
        if out.exists():
            ok += 1
            continue
        try:
            out.write_bytes(get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", ua))
            ok += 1
        except urllib.error.HTTPError:
            missing += 1
    (RAW / "fetch_manifest.json").write_text(json.dumps(
        {"requested": len(ciks), "downloaded_or_cached": ok, "not_found": missing,
         "source": "https://data.sec.gov/api/xbrl/companyfacts/",
         "ticker_list": "https://www.sec.gov/files/company_tickers.json",
         "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=1))
    print(f"filers ok={ok} not_found={missing}")


if __name__ == "__main__":
    main()
