"""Download the deprecation linkbases and core element schema of each FASB US-GAAP taxonomy release.

Source: https://xbrl.fasb.org/us-gaap/{year}/elts/ (public directory listing).
For each release year we fetch only the files needed for the audit:
  us-gaap-{suffix}.xsd             element declarations (datatype, period type)
  us-gaap-dep-def / dep-pre        deprecation linkbases (2011-2018 naming)
  us-gaap-depcon-def / depcon-pre  deprecation linkbases (2018+ naming)
Files are cached and never re-downloaded.  xbrl.fasb.org is not sec.gov, so no SEC
User-Agent is needed; we still send a generic one and pause between requests.

Usage: python code/fetch_fasb.py --first 2011 --last 2026
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "raw" / "fasb"
BASE = "https://xbrl.fasb.org/us-gaap/{year}/elts/"
UA = "academic-research-script (taxonomy deprecation audit)"
WANT = re.compile(r"^us-gaap-(\d{4}(-\d\d-\d\d)?\.xsd|dep(con)?-(def|pre)-.*\.xml)$")


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except Exception:  # noqa: BLE001 - retry any network error
            time.sleep(2 ** attempt)
    raise RuntimeError(f"failed: {url}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--first", type=int, default=2011)
    ap.add_argument("--last", type=int, default=2026)
    a = ap.parse_args()
    manifest = {}
    for year in range(a.first, a.last + 1):
        d = OUT / str(year)
        d.mkdir(parents=True, exist_ok=True)
        listing = get(BASE.format(year=year)).decode("utf-8", "replace")
        names = sorted({n for n in re.findall(r'href="([^"?/]+)"', listing) if WANT.match(n)})
        manifest[year] = names
        for n in names:
            dest = d / n
            if not dest.exists():
                dest.write_bytes(get(BASE.format(year=year) + n))
                time.sleep(0.3)
        print(year, names, flush=True)
    (OUT / "manifest.json").write_text(json.dumps(
        {"source": BASE, "files": manifest,
         "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=1))


if __name__ == "__main__":
    main()
